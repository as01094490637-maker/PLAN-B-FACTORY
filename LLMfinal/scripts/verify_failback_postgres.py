"""Disposable real PostgreSQL + SQLite + primary HTTP contract test.

The starting FALLBACK_ACTIVE state is a synthetic fixture, NOT an eligible LIVE
candidate. This test never grants a real activation or changes a production DB.
Run only on a fresh named loopback disposable DB (for example the supplied CI).
"""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from apps.control_plane.fence import FenceController
from apps.gateway.app import create_app as create_gateway_app
from apps.gateway.failback import FailbackBlocked, FailbackCoordinator, PostgresReturnFence
from apps.gateway.fallback_store import ServingContext, commit_order
from apps.gateway.recovery_runtime import RecoveryRuntime, SyncRecovery, _events, snapshot_digest
from apps.gateway.settings import GatewaySettings
from apps.gateway.store import GatewayStore
from apps.gateway.transport import ForwardedResponse, PostgresFenceObserver
from apps.primary.app import create_app as create_primary_app
from apps.primary.recovery_import import RecoveryImporter
from apps.primary.settings import PrimarySettings
from packages.contracts.models import CanonicalOrderRequest
from packages.contracts.ordering import load_catalog_json
from scripts.init_phase2_db import initialize, local_fixture_dsn
from scripts.install_recovery_sync import main as install_sync

ROOT = Path(__file__).resolve().parents[1]



class FixtureTransport:
    """Bridge the actual gateway HTTP handler to the actual primary ASGI app.

    Both apps run in-process for this fixture; Docker network integration is a
    separate job. PostgreSQL is real, not mocked.
    """
    def __init__(self, client: TestClient, token: str) -> None:
        self.client = client
        self.headers = {"Authorization": "Bearer " + token}

    def catalog(self) -> ForwardedResponse:
        result = self.client.get("/api/catalog", headers=self.headers)
        return ForwardedResponse(result.status_code, result.content)

    def ready(self) -> bool:
        return self.client.get("/health/ready").status_code == 200

    def submit(self, request: CanonicalOrderRequest, key: UUID, epoch: int) -> ForwardedResponse:
        result = self.client.post("/api/orders", content=request.model_dump_json(), headers={
            **self.headers, "Content-Type": "application/json", "Idempotency-Key": str(key),
            "X-Write-Epoch": str(epoch),
        })
        return ForwardedResponse(result.status_code, result.content)

    def get(self, order_ref: UUID, key: UUID) -> ForwardedResponse:
        result = self.client.get(f"/api/orders/{order_ref}", headers={
            **self.headers, "Idempotency-Key": str(key),
        })
        return ForwardedResponse(result.status_code, result.content)

def main() -> None:
    if os.environ.get("PBF_TEST_ALLOW_RESET") != "phase2-synthetic-disposable":
        raise RuntimeError("Explicit disposable fixture marker required")
    if os.environ.get("PBF_RECOVERY_ENABLED") == "1":
        raise RuntimeError("Disable live recovery environment for this separate disposable fixture")
    admin = local_fixture_dsn(os.environ["PBF_TEST_ADMIN_DSN"])
    passwords = {name: secrets.token_hex(24) for name in ("PRIMARY", "FENCE", "OBSERVER", "SYNC")}
    os.environ.update({f"PBF_TEST_{key}_PASSWORD": value for key, value in passwords.items()})
    initialize()  # refuses a nonempty schema / existing roles
    install_sync()
    def dsn(user: str, key: str) -> str:
        return make_conninfo(host="127.0.0.1", port=5433, dbname="plan_b_factory",
                             user=user, password=passwords[key])
    controller = dsn("controller_fence", "FENCE")
    primary_dsn = dsn("primary_regular", "PRIMARY")
    observer = PostgresFenceObserver(dsn("gateway_fence_read", "OBSERVER"))
    FenceController(controller).close(0, 1)
    assert observer() == ("NONE", 1)
    catalog_path = ROOT / "evidence/dev_a/catalog.json"
    catalog = load_catalog_json(catalog_path.read_text(encoding="utf8"))
    run, incident = uuid4(), uuid4()
    token = secrets.token_hex(24)
    with TemporaryDirectory(prefix="pbf-failback-fixture-") as tmp:
        root = Path(tmp)
        store = GatewayStore(root / "gateway.sqlite")
        store.start()
        try:
            # Deliberate TEST-ONLY state seed. No model success is claimed.
            with store._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                binding = json.dumps({"candidate_sha256": "a" * 64,
                                      "verification_report_sha256": "b" * 64})
                con.execute("INSERT INTO recovery_runs(run_id,incident_id,state,state_revision,epoch,artifact_binding) "
                            "VALUES (?,?,'FALLBACK_ACTIVE',1,1,?)", (str(run), str(incident), binding))
                con.execute("UPDATE admission SET writer_mode='FALLBACK',active_run_id=?,epoch=1 WHERE singleton=1", (str(run),))
                store._audit(con, "stage", {"stage": "primary_readiness_stable"},
                             run_id=str(run), incident_id=str(incident), actor="control_plane")
                con.commit()
            runtime = RecoveryRuntime(store, observer, root / "registry", root / "unused-readiness.json",
                                      root / "docker-config", RecoveryImporter(dsn("recovery_sync", "SYNC")))
            context = ServingContext(run, incident, 1, "a" * 64)
            orders = []
            for index in range(5):
                order = CanonicalOrderRequest.model_validate({
                    "schema_version": "1.0", "catalog_version": catalog.catalog_version,
                    "items": [{"product_id": "rice", "quantity": 1}], "customer_alias": f"synthetic-{index}",
                    "fields": {"pickup_time": "12:30", "table_number": None, "allergy_memo": None},
                })
                saved, replayed = commit_order(store, context, order, uuid4(), catalog)
                assert not replayed
                orders.append(saved)
            app = create_primary_app(PrimarySettings(primary_dsn, token, catalog_path))
            with TestClient(app) as client:
                assert client.get("/health/ready").status_code == 200
                result = runtime.sync(SyncRecovery(run_id=run, expected_revision=1), True)
                assert result["orders"] == 5 and result["state"] == "AWAITING_FAILBACK_APPROVAL"
                state = store.get_run(run)
                assert state is not None
                revision = int(str(state["state_revision"]))
                coordinator = FailbackCoordinator(runtime, PostgresReturnFence(controller),
                    lambda: client.get("/health/ready").status_code == 200,
                    events_reader=_events, snapshot_digest=snapshot_digest)
                try:
                    coordinator.complete(run, uuid4(), revision)
                except FailbackBlocked:
                    pass
                else:
                    raise AssertionError("Unapproved return was accepted")
                assert observer() == ("NONE", 1) and store.snapshot().mode == "NONE"
                target = coordinator.prepare(run, revision)
                result = coordinator.complete(run, UUID(str(target["approval_id"])), int(str(target["expected_revision"])))
                assert result["state"] == "CLOSED"
                assert observer() == ("PRIMARY", 2) and store.snapshot().mode == "PRIMARY"
                # Exercise the normal public gateway HTTP API, not just the
                # repository method. The existing store is already started;
                # do not start a second lifespan that intentionally closes it.
                settings = GatewaySettings(root / "gateway.sqlite", "http://127.0.0.1:18001",
                    token, secrets.token_hex(24))
                gateway = create_gateway_app(settings, FixtureTransport(client, token), observer, store)
                public = TestClient(gateway, base_url="http://127.0.0.1:18000")
                try:
                    health = public.get("/health/ready")
                    assert health.status_code == 200 and health.json()["mode"] == "PRIMARY"
                    for saved in orders:
                        headers = {"Content-Type": "application/json", "Idempotency-Key": str(saved.idempotency_key)}
                        response = public.post("/api/orders", content=saved.normalized_request.model_dump_json(), headers=headers)
                        assert response.status_code == 200, response.text
                        assert response.json()["order_ref"] == str(saved.order_ref) and response.json()["replayed"] is True
                        fetched = public.get(f"/api/orders/{saved.order_ref}", headers=headers)
                        assert fetched.status_code == 200 and fetched.json()["total_amount_krw"] == saved.total_amount_krw
                    fresh_key = uuid4()
                    fresh = public.post("/api/orders", content=orders[0].normalized_request.model_dump_json(),
                        headers={"Content-Type": "application/json", "Idempotency-Key": str(fresh_key)})
                    assert fresh.status_code == 201, fresh.text
                    assert fresh.json()["replayed"] is False
                    changed = orders[0].normalized_request.model_copy(update={"customer_alias": "different-order"})
                    conflict = public.post("/api/orders", content=changed.model_dump_json(),
                        headers={"Content-Type": "application/json", "Idempotency-Key": str(orders[0].idempotency_key)})
                    assert conflict.status_code == 409, conflict.text
                finally:
                    public.close()
                with psycopg.connect(admin) as con:
                    assert con.execute("SELECT count(*) FROM public.orders WHERE source='fallback'").fetchone() == (5,)
                    assert con.execute("SELECT count(*) FROM public.orders WHERE source='primary'").fetchone() == (1,)
                    assert con.execute("SELECT count(*) FROM public.sync_receipts").fetchone() == (5,)
                print(json.dumps({"scope": "synthetic_start_real_postgresql_sqlite_gateway_and_primary_asgi_http",
                    "live_candidate": False, "fallback_imports": 5, "fallback_replays": 5,
                    "fresh_primary_orders": 1, "receipts": 5, "final_state": "CLOSED", "primary_epoch": 2}))
        finally:
            store.close()


if __name__ == "__main__":
    main()
