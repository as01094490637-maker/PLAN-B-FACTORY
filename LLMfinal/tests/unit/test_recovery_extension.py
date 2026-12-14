"""Regression tests for the proposed recovery extension, not LIVE experiment evidence."""
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from apps.gateway.fallback_store import ServingContext, commit_order
from apps.gateway.recovery_runtime import snapshot_digest
from apps.gateway.store import GatewayError, GatewayStore
from packages.contracts.models import CanonicalOrderRequest, SyncEvent
from packages.contracts.ordering import build_stored_order, load_catalog_json

ROOT = Path(__file__).resolve().parents[2]


def sample_event() -> SyncEvent:
    catalog = load_catalog_json((ROOT / "evidence/dev_a/catalog.json").read_text("utf8"))
    request = CanonicalOrderRequest.model_validate({"schema_version":"1.0","catalog_version":catalog.catalog_version,
        "items":[{"product_id":"rice","quantity":1}],"customer_alias":"sample",
        "fields":{"pickup_time":"12:30","table_number":None,"allergy_memo":None}})
    stored=build_stored_order(request,uuid4(),catalog).model_copy(update={"source":"fallback","incident_id":uuid4(),"source_local_seq":1})
    return SyncEvent(event_id=uuid4(),source_local_seq=1,fallback_order_ref=stored.order_ref,
        idempotency_key=stored.idempotency_key,request_digest=stored.request_digest,order_digest=stored.order_digest,stored_order=stored)


def test_frozen_digest_is_deterministic_and_binds_payload() -> None:
    event=sample_event()
    assert snapshot_digest([event]) == snapshot_digest([event.model_copy()])
    assert snapshot_digest([]) != snapshot_digest([event])
    assert snapshot_digest([event]) != snapshot_digest([event.model_copy(update={"event_id":uuid4()})])


def test_frozen_digest_rejects_duplicate_event() -> None:
    event=sample_event()
    with pytest.raises(GatewayError,match="Duplicate event"):
        snapshot_digest([event,event])


def test_frozen_digest_rejects_duplicate_order_key() -> None:
    event=sample_event()
    with pytest.raises(GatewayError,match="Duplicate order key"):
        snapshot_digest([event,event.model_copy(update={"event_id":uuid4()})])


def test_expired_context_cannot_write(tmp_path: Path) -> None:
    event=sample_event()
    store=GatewayStore(tmp_path/"gateway.sqlite")
    store.start()
    try:
        catalog=load_catalog_json((ROOT/"evidence/dev_a/catalog.json").read_text("utf8"))
        context=ServingContext(uuid4(),uuid4(),0,"a"*64,datetime.now(UTC)-timedelta(seconds=1))
        with store._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute("INSERT INTO recovery_runs(run_id,incident_id,state,state_revision,epoch,artifact_binding) VALUES (?,?,'FALLBACK_ACTIVE',1,0,?)",(str(context.run_id),str(context.incident_id),json.dumps({"candidate_sha256":"a"*64,"serving_expires_at":context.expires_at.isoformat()})))
            con.execute("UPDATE admission SET writer_mode='FALLBACK',active_run_id=? WHERE singleton=1",(str(context.run_id),))
            con.commit()
        with pytest.raises(GatewayError,match="Serving lease expired"):
            commit_order(store,context,event.stored_order.normalized_request,event.idempotency_key,catalog)
        with store._connect() as con:
            assert con.execute("SELECT count(*) FROM fallback_orders").fetchone()[0]==0
    finally:
        store.close()
