"""Opt-in real PostgreSQL tests against a separately provisioned disposable project.

These tests never launch Docker, accept arbitrary remote DBs, or initialize schema.
The parent verification runner must provide the isolated DB and least-privilege roles.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.types.json import Jsonb

from packages.contracts.models import CanonicalOrderRequest, CatalogSnapshot, OrderResponse
from packages.contracts.ordering import build_stored_order, load_catalog_json, request_digest

pytestmark = pytest.mark.phase2
ROOT = Path(__file__).resolve().parents[2]
GATEWAY_TOKEN = "phase2-test-gateway-" + "a" * 32
CONTROLLER_TOKEN = "phase2-test-controller-" + "b" * 32


@dataclass(frozen=True)
class Database:
    admin_dsn: str = field(repr=False)
    primary_dsn: str = field(repr=False)
    fence_dsn: str = field(repr=False)

    def set_fence(self, mode: str, epoch: int) -> None:
        with psycopg.connect(self.fence_dsn) as conn:
            conn.execute(
                "UPDATE service_write_fence SET mode=%s,epoch=%s,updated_at=CURRENT_TIMESTAMP WHERE singleton=1",
                (mode, epoch),
            )

    def snapshot(self) -> tuple[str, int]:
        with psycopg.connect(self.fence_dsn) as conn:
            row = conn.execute(
                "SELECT mode,epoch FROM service_write_fence WHERE singleton=1"
            ).fetchone()
            assert row is not None
            return str(row[0]), int(row[1])

    def count_orders(self) -> int:
        with psycopg.connect(self.admin_dsn) as conn:
            row = conn.execute("SELECT count(*) FROM orders").fetchone()
            assert row is not None
            return int(row[0])


@pytest.fixture
def database() -> Database:
    names = ("PBF_TEST_ADMIN_DSN", "PBF_TEST_PRIMARY_DSN", "PBF_TEST_FENCE_DSN")
    values = [os.environ.get(name) for name in names]
    if not all(values) or os.environ.get("PBF_TEST_ALLOW_RESET") != "phase2-synthetic-disposable":
        pytest.skip("requires explicitly provisioned synthetic disposable PostgreSQL fixture")
    dsns = [str(value) for value in values]
    for dsn in dsns:
        info = conninfo_to_dict(dsn)
        assert info.get("host") == "127.0.0.1", "refusing non-loopback integration DB"
        assert info.get("port") == "5433", "refusing unexpected integration DB port"
        assert info.get("dbname") == "plan_b_factory", "refusing unexpected database"
        assert info.get("hostaddr") in {None, "127.0.0.1"}, "refusing remote hostaddr override"
    dsns = [make_conninfo(dsn, hostaddr="127.0.0.1") for dsn in dsns]
    db = Database(*dsns)
    with psycopg.connect(db.admin_dsn) as conn:
        conn.execute("TRUNCATE sync_receipts, orders RESTART IDENTITY")
        conn.execute(
            "UPDATE service_write_fence SET mode='NONE',epoch=0,updated_at=CURRENT_TIMESTAMP WHERE singleton=1"
        )
    return db


@pytest.fixture
def catalog() -> CatalogSnapshot:
    return load_catalog_json((ROOT / "evidence/dev_a/catalog.json").read_text("utf-8"))


def order_request(alias: str = "synthetic guest") -> CanonicalOrderRequest:
    return CanonicalOrderRequest.model_validate_json(
        json.dumps(
            {
                "schema_version": "1.0",
                "catalog_version": "dev_a_v1",
                "items": [{"product_id": "rice", "quantity": 1}],
                "customer_alias": alias,
                "fields": {"pickup_time": "12:30", "table_number": None, "allergy_memo": None},
            }
        )
    )


def repository(database: Database, catalog: CatalogSnapshot):  # type: ignore[no-untyped-def]
    from apps.primary.service import PrimaryRepository

    return PrimaryRepository(database.primary_dsn, catalog, "dev_a")


def primary_settings(database: Database):  # type: ignore[no-untyped-def]
    from apps.primary.settings import PrimarySettings

    return PrimarySettings(
        database_url=database.primary_dsn,
        gateway_token=GATEWAY_TOKEN,
        catalog_path=ROOT / "evidence/dev_a/catalog.json",
        profile="dev_a",
    )


def test_real_postgres_twenty_parallel_same_key_requests_have_one_storage_effect(
    database: Database, catalog: CatalogSnapshot
) -> None:
    repo = repository(database, catalog)
    database.set_fence("PRIMARY", 1)
    key, req = uuid4(), order_request()
    start = threading.Barrier(20)

    def submit(_: int):  # type: ignore[no-untyped-def]
        start.wait(timeout=10)
        return repo.submit(req, key, 1)

    with ThreadPoolExecutor(max_workers=20) as workers:
        results = list(workers.map(submit, range(20)))
    assert database.count_orders() == 1
    assert len({order.order_ref for order, _ in results}) == 1
    assert sum(not replayed for _, replayed in results) == 1
    assert all(order.request_digest == request_digest(req) for order, _ in results)


def test_real_postgres_same_key_changed_payload_is_conflict(
    database: Database, catalog: CatalogSnapshot
) -> None:
    from apps.primary.service import PrimaryError

    repo = repository(database, catalog)
    database.set_fence("PRIMARY", 1)
    key = uuid4()
    repo.submit(order_request(), key, 1)
    with pytest.raises(PrimaryError) as error:
        repo.submit(order_request("different intent"), key, 1)
    assert error.value.code == "IDEMPOTENCY_CONFLICT"
    assert error.value.status_code == 409
    assert database.count_orders() == 1


@pytest.mark.parametrize(("mode", "epoch", "request_epoch"), [("NONE", 2, 2), ("PRIMARY", 2, 1)])
def test_real_fence_closed_or_stale_epoch_rejects_before_commit(
    database: Database, catalog: CatalogSnapshot, mode: str, epoch: int, request_epoch: int
) -> None:
    from apps.primary.service import PrimaryError

    repo = repository(database, catalog)
    database.set_fence(mode, epoch)
    with pytest.raises(PrimaryError) as error:
        repo.submit(order_request(), uuid4(), request_epoch)
    assert error.value.status_code == 503
    assert database.count_orders() == 0


def test_existing_key_cannot_bypass_closed_fence(
    database: Database, catalog: CatalogSnapshot
) -> None:
    from apps.primary.service import PrimaryError

    repo = repository(database, catalog)
    database.set_fence("PRIMARY", 1)
    key, req = uuid4(), order_request()
    first, _ = repo.submit(req, key, 1)
    database.set_fence("NONE", 2)
    with pytest.raises(PrimaryError):
        repo.submit(req, key, 1)
    assert database.count_orders() == 1
    assert repo.get(first.order_ref).order_ref == first.order_ref


def test_primary_role_cannot_write_order_or_change_fence_directly(database: Database) -> None:
    for statement in (
        "UPDATE service_write_fence SET mode='PRIMARY' WHERE singleton=1",
        "DELETE FROM orders",
        "INSERT INTO orders DEFAULT VALUES",
    ):
        with psycopg.connect(database.primary_dsn) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)


def test_controller_role_cannot_modify_orders(database: Database) -> None:
    with psycopg.connect(database.fence_dsn) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM orders")


def test_gateway_fence_observer_has_no_write_privilege(database: Database) -> None:
    observer_dsn = os.environ.get("PBF_TEST_OBSERVER_DSN")
    assert observer_dsn, "live fixture must provide the dedicated read-only observer role"
    info = conninfo_to_dict(observer_dsn)
    assert (info.get("host"), info.get("port"), info.get("dbname")) == (
        "127.0.0.1",
        "5433",
        "plan_b_factory",
    )
    with psycopg.connect(observer_dsn) as conn:
        assert conn.execute("SELECT mode,epoch FROM service_write_fence").fetchone() == ("NONE", 0)
    with psycopg.connect(observer_dsn) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE service_write_fence SET mode='PRIMARY' WHERE singleton=1")


def wait_for_lock(database: Database, role: str, backend_pid: int | None = None) -> bool:
    """Observe a real database lock waiter, rather than assume thread scheduling."""
    deadline = time.monotonic() + 1.5
    with psycopg.connect(database.admin_dsn, autocommit=True) as observer:
        while time.monotonic() < deadline:
            row = observer.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                "AND usename=%s AND wait_event_type='Lock' AND (%s::integer IS NULL OR pid=%s)",
                (role, backend_pid, backend_pid),
            ).fetchone()
            if row is not None and row[0] > 0:
                return True
            time.sleep(0.01)
    return False


def test_write_holds_fence_lock_until_commit_before_controller_can_close(
    database: Database, catalog: CatalogSnapshot
) -> None:
    database.set_fence("PRIMARY", 1)
    proposed = build_stored_order(order_request(), uuid4(), catalog)
    with psycopg.connect(database.primary_dsn) as writer:
        row = writer.execute(
            "SELECT * FROM submit_primary_order(%s,%s)",
            (1, Jsonb(proposed.model_dump(mode="json"))),
        ).fetchone()
        assert row is not None
        attempted, closed = threading.Event(), threading.Event()
        controller_pid: list[int] = []

        def close_fence() -> None:
            with psycopg.connect(database.fence_dsn) as connection:
                controller_pid.append(connection.info.backend_pid)
                attempted.set()
                connection.execute(
                    "UPDATE service_write_fence SET mode='NONE',epoch=2 WHERE singleton=1"
                )
            closed.set()

        with ThreadPoolExecutor(max_workers=1) as workers:
            closing = workers.submit(close_fence)
            assert attempted.wait(2)
            blocked = wait_for_lock(database, "controller_fence", controller_pid[0])
            before_commit = closed.is_set()
            writer.commit()
            closing.result(timeout=5)
            assert blocked, "controller did not actually wait on the write transaction's fence lock"
            assert not before_commit, "fence changed before the write transaction committed"
            assert closed.is_set()
    assert database.snapshot() == ("NONE", 2)
    assert database.count_orders() == 1


def test_controller_close_wins_against_a_waiting_old_epoch_writer(
    database: Database, catalog: CatalogSnapshot
) -> None:
    from apps.primary.service import PrimaryError

    database.set_fence("PRIMARY", 1)
    repo = repository(database, catalog)
    with psycopg.connect(database.fence_dsn) as controller:
        controller.execute("SELECT singleton FROM service_write_fence WHERE singleton=1 FOR UPDATE")
        with ThreadPoolExecutor(max_workers=1) as workers:
            submitted = threading.Event()

            def write():  # type: ignore[no-untyped-def]
                submitted.set()
                return repo.submit(order_request(), uuid4(), 1)

            future = workers.submit(write)
            assert submitted.wait(2)
            blocked = wait_for_lock(database, "primary_regular")
            controller.execute(
                "UPDATE service_write_fence SET mode='NONE',epoch=2 WHERE singleton=1"
            )
            controller.commit()
            assert blocked, "regular write did not actually wait behind the controller's fence lock"
            with pytest.raises(PrimaryError):
                future.result(timeout=5)
    assert database.count_orders() == 0


def test_real_primary_http_auth_replay_conflict_and_bound_order_lookup(
    database: Database, catalog: CatalogSnapshot
) -> None:
    from apps.primary.app import create_app

    database.set_fence("PRIMARY", 1)
    app = create_app(primary_settings(database), repository(database, catalog))
    req, key = order_request(), uuid4()

    async def check_http() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as client:
            body = req.model_dump(mode="json")
            headers = {
                "Authorization": "Bearer " + GATEWAY_TOKEN,
                "Idempotency-Key": str(key),
                "X-Write-Epoch": "1",
            }
            assert (await client.post("/api/orders", json=body)).status_code == 401
            assert database.count_orders() == 0
            assert (await client.get("/api/catalog")).status_code == 401
            assert (await client.get("/health/ready")).status_code == 200
            created = await client.post("/api/orders", headers=headers, json=body)
            assert created.status_code == 201, created.text
            parsed = OrderResponse.model_validate_json(created.content)
            replay = await client.post("/api/orders", headers=headers, json=body)
            assert replay.status_code == 200 and replay.json()["order_ref"] == str(parsed.order_ref)
            assert replay.json()["replayed"] is True
            conflict = await client.post(
                "/api/orders",
                headers=headers,
                json=order_request("changed").model_dump(mode="json"),
            )
            assert conflict.status_code == 409
            ref = "/api/orders/" + str(parsed.order_ref)
            assert (await client.get(ref, headers=headers)).status_code == 200
            assert (
                await client.get(ref, headers={"Authorization": "Bearer " + GATEWAY_TOKEN})
            ).status_code == 422
            wrong_key = dict(headers, **{"Idempotency-Key": str(uuid4())})
            assert (await client.get(ref, headers=wrong_key)).status_code == 404
            malformed = dict(headers, **{"Idempotency-Key": "invalid-uuid"})
            assert (
                await client.post("/api/orders", headers=malformed, json=body)
            ).status_code == 422
            with_client_price = dict(body, total_amount_krw=1)
            assert (
                await client.post(
                    "/api/orders",
                    headers=dict(headers, **{"Idempotency-Key": str(uuid4())}),
                    json=with_client_price,
                )
            ).status_code == 422

    asyncio.run(check_http())
    assert database.count_orders() == 1


def test_real_primary_readiness_fails_when_database_unreachable(database: Database) -> None:
    from apps.primary.app import create_app
    from apps.primary.settings import PrimarySettings

    values = conninfo_to_dict(database.primary_dsn)
    values["port"] = "1"
    values["connect_timeout"] = "1"
    settings = PrimarySettings(
        database_url=psycopg.conninfo.make_conninfo(**values),
        gateway_token=GATEWAY_TOKEN,
        catalog_path=ROOT / "evidence/dev_a/catalog.json",
        profile="dev_a",
    )
    app = create_app(settings)

    async def check_http() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as client:
            assert (await client.get("/health/live")).status_code == 200
            response = await client.get("/health/ready")
            assert response.status_code == 503
            assert "password" not in response.text.lower()

    asyncio.run(check_http())


class RepositoryTransport:
    """Trusted test adapter executes real primary DB writes and can lose one ACK."""

    def __init__(self, repo: object, snapshot: CatalogSnapshot, lose_first_ack: bool = False):
        self.repo = repo
        self.snapshot = snapshot
        self.lose_first_ack = lose_first_ack

    def catalog(self):  # type: ignore[no-untyped-def]
        from apps.gateway.transport import ForwardedResponse

        return ForwardedResponse(200, self.snapshot.model_dump_json().encode())

    def ready(self) -> bool:
        return self.repo.ready()  # type: ignore[attr-defined,no-any-return]

    def submit(self, request: CanonicalOrderRequest, key: UUID, epoch: int):  # type: ignore[no-untyped-def]
        from apps.gateway.transport import ForwardedResponse

        order, replayed = self.repo.submit(request, key, epoch)  # type: ignore[attr-defined]
        if self.lose_first_ack:
            self.lose_first_ack = False
            raise httpx.ReadTimeout("synthetic ACK lost after durable primary commit")
        response = OrderResponse(
            order_ref=order.order_ref,
            idempotency_key=order.idempotency_key,
            request_digest=order.request_digest,
            total_amount_krw=order.total_amount_krw,
            status="accepted",
            replayed=replayed,
        )
        return ForwardedResponse(200 if replayed else 201, response.model_dump_json().encode())

    def get(self, ref: UUID, key: UUID):  # type: ignore[no-untyped-def]
        from apps.gateway.transport import ForwardedResponse

        order = self.repo.get(ref)  # type: ignore[attr-defined]
        if order is None or order.idempotency_key != key:
            return ForwardedResponse(
                404,
                b'{"code":"ORDER_NOT_FOUND","message":"not found","request_id":"00000000-0000-4000-8000-000000000000","retryable":false}',
            )
        response = OrderResponse(
            order_ref=order.order_ref,
            idempotency_key=key,
            request_digest=order.request_digest,
            total_amount_krw=order.total_amount_krw,
            status="accepted",
            replayed=True,
        )
        return ForwardedResponse(200, response.model_dump_json().encode())


def test_gateway_ack_loss_preserves_unknown_and_replay_has_one_real_order(
    database: Database, catalog: CatalogSnapshot, tmp_path: Path
) -> None:
    from apps.gateway.app import create_app
    from apps.gateway.settings import GatewaySettings
    from apps.gateway.store import GatewayStore

    database.set_fence("PRIMARY", 1)
    path = tmp_path / "gateway.db"
    store = GatewayStore(path)
    settings = GatewaySettings(
        database_path=path,
        primary_base_url="http://127.0.0.1:18001",
        gateway_token=GATEWAY_TOKEN,
        controller_token=CONTROLLER_TOKEN,
        fence_dsn=database.fence_dsn,
    )
    transport = RepositoryTransport(repository(database, catalog), catalog, lose_first_ack=True)
    app = create_app(
        settings=settings, transport=transport, fence_observer=database.snapshot, store=store
    )
    key, req = uuid4(), order_request()

    async def check_http() -> None:
        async with app.router.lifespan_context(app):
            snap = store.snapshot()
            store.set_admission(snap.revision, 1, "PRIMARY", database.snapshot)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as client:
                headers = {"Idempotency-Key": str(key)}
                lost = await client.post(
                    "/api/orders", headers=headers, json=req.model_dump(mode="json")
                )
                assert lost.status_code == 503
                assert database.count_orders() == 1
                assert any(row["outcome"] == "UNKNOWN_COMMIT" for row in store.journal())
                retry = await client.post(
                    "/api/orders", headers=headers, json=req.model_dump(mode="json")
                )
                assert retry.status_code == 200 and retry.json()["replayed"] is True
                assert database.count_orders() == 1
                assert not any(
                    row["outcome"] in {"PENDING", "UNKNOWN_COMMIT"} for row in store.journal()
                )
                ref = retry.json()["order_ref"]
                assert (await client.get("/api/orders/" + ref, headers=headers)).status_code == 200
                assert (
                    await client.get(
                        "/api/orders/" + ref, headers={"Idempotency-Key": str(uuid4())}
                    )
                ).status_code == 404

    asyncio.run(check_http())


def test_primary_payload_corruption_with_old_hash_is_not_returned_as_success(
    database: Database, catalog: CatalogSnapshot
) -> None:
    from apps.primary.service import PrimaryError

    database.set_fence("PRIMARY", 1)
    repo = repository(database, catalog)
    original, _ = repo.submit(order_request(), uuid4(), 1)
    with psycopg.connect(database.admin_dsn) as conn:
        conn.execute(
            "UPDATE orders SET payload_json=jsonb_set(payload_json,'{normalized_request,customer_alias}','\"tampered\"'::jsonb) WHERE order_ref=%s",
            (original.order_ref,),
        )
    with pytest.raises(PrimaryError):
        repo.get(original.order_ref)
