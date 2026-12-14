"""Durability and fail-closed checks for the private fallback writer."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest

from apps.control_plane.sync_service import frozen_events, record_receipt
from apps.gateway.fallback_store import ServingContext, commit_order
from apps.gateway.store import GatewayError, GatewayStore
from packages.contracts.models import CanonicalOrderRequest, SyncReceipt
from packages.contracts.ordering import load_catalog_json

ROOT = Path(__file__).resolve().parents[2]


def test_fallback_order_and_outbox_are_atomic_and_idempotent(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite")
    store.start()
    run_id, incident_id, key = uuid4(), uuid4(), uuid4()
    context = ServingContext(run_id, incident_id, 2, "a" * 64)
    catalog = load_catalog_json((ROOT / "evidence/dev_a/catalog.json").read_text("utf8"))
    request = CanonicalOrderRequest.model_validate({
        "schema_version": "1.0", "catalog_version": catalog.catalog_version,
        "items": [{"product_id": "rice", "quantity": 1}],
        "customer_alias": "sample", "fields": {
            "pickup_time": "12:30", "table_number": None, "allergy_memo": None,
        },
    })
    try:
        with pytest.raises(GatewayError, match="Fallback admission is closed"):
            commit_order(store, context, request, key, catalog)
        with store._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                "INSERT INTO recovery_runs(run_id,incident_id,state,state_revision,epoch,artifact_binding) "
                "VALUES (?,?, 'FALLBACK_ACTIVE', 1, 2, ?)",
                (str(run_id), str(incident_id), json.dumps({"candidate_sha256": "a" * 64})),
            )
            con.execute(
                "UPDATE admission SET writer_mode='FALLBACK',active_run_id=?,epoch=2 WHERE singleton=1",
                (str(run_id),),
            )
            con.commit()
        first, replay = commit_order(store, context, request, key, catalog)
        assert not replay and first.source == "fallback" and first.source_local_seq == 1
        again, replay = commit_order(store, context, request, key, catalog)
        assert replay and again == first
        with store._connect() as con:
            assert con.execute("SELECT count(*) FROM fallback_orders").fetchone()[0] == 1
            assert con.execute("SELECT count(*) FROM outbox").fetchone()[0] == 1
        with pytest.raises(GatewayError, match="source is not frozen"):
            frozen_events(store, run_id)
        with store._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute("UPDATE admission SET writer_mode='NONE' WHERE singleton=1")
            con.execute(
                "UPDATE recovery_runs SET state='SYNCING',frozen_hwm=1,frozen_digest=? WHERE run_id=?",
                ("b" * 64, str(run_id)),
            )
            con.commit()
        with pytest.raises(GatewayError, match="Fallback admission is closed"):
            commit_order(store, context, request, uuid4(), catalog)
        events = frozen_events(store, run_id)
        assert len(events) == 1 and events[0].stored_order == first
        receipt = SyncReceipt(
            event_id=events[0].event_id, receipt_id=uuid4(), primary_order_ref=uuid4(),
            idempotency_key=key, request_digest=first.request_digest,
            order_digest=first.order_digest, outcome="created",
        )
        record_receipt(store, run_id, receipt)
        record_receipt(store, run_id, receipt)
        with store._connect() as con:
            saved = con.execute("SELECT receipt_id,primary_order_ref FROM outbox").fetchone()
            assert tuple(saved) == (str(receipt.receipt_id), str(receipt.primary_order_ref))
        with pytest.raises(GatewayError, match="Receipt changed"):
            record_receipt(store, run_id, receipt.model_copy(update={"receipt_id": uuid4()}))
    finally:
        store.close()
