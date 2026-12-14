"""Restricted local PostgreSQL importer. Each event and receipt commit together."""
from __future__ import annotations

import hashlib
import json
from uuid import UUID

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from packages.contracts.models import StoredOrder, SyncEvent, SyncReceipt
from packages.contracts.ordering import verify_stored_order


class RecoveryImporter:
    def __init__(self, dsn: str) -> None:
        info = conninfo_to_dict(dsn)
        if (info.get("host"), info.get("port"), info.get("dbname"), info.get("user")) != (
            "127.0.0.1", "5433", "plan_b_factory", "recovery_sync"
        ) or info.get("hostaddr") not in {None, "127.0.0.1"}:
            raise ValueError("Use only the local recovery_sync role")
        self.dsn = make_conninfo(dsn, hostaddr="127.0.0.1")

    def register(self, run_id: UUID, incident: UUID, epoch: int, hwm: int, digest: str,
                 events: list[SyncEvent]) -> None:
        for event in events:
            verify_stored_order(event.stored_order)
            if event.stored_order.incident_id != incident or event.source_local_seq > hwm:
                raise ValueError("Frozen scope mismatch")
        if len(events) != len({e.event_id for e in events}) or len(events) != len({e.idempotency_key for e in events}) or len(events) != len({e.source_local_seq for e in events}):
            raise ValueError("Duplicate frozen identities")
        if hwm != max((e.source_local_seq for e in events), default=0):
            raise ValueError("Frozen high-water mark differs")
        payload = [event.model_dump(mode="json") for event in sorted(events, key=lambda e: e.source_local_seq)]
        actual_digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        if actual_digest != digest:
            raise ValueError("Frozen source digest differs")
        with psycopg.connect(self.dsn, connect_timeout=2, options="-c statement_timeout=5000 -c lock_timeout=2000") as con:
            con.execute("SELECT public.register_recovery_sync(%s,%s,%s,%s,%s,%s)",
                        (run_id, incident, epoch, hwm, digest, Jsonb(payload)))

    def import_event(self, run_id: UUID, incident: UUID, epoch: int, event: SyncEvent) -> SyncReceipt:
        verify_stored_order(event.stored_order)
        with psycopg.connect(self.dsn, connect_timeout=2, options="-c statement_timeout=5000 -c lock_timeout=2000") as con:
            row = con.execute("SELECT public.import_recovery_event(%s,%s,%s,%s)",
                              (run_id, incident, epoch, Jsonb(event.model_dump(mode="json")))).fetchone()
            if row is None:
                raise ValueError("No importer receipt")
            receipt = SyncReceipt.model_validate_json(json.dumps(row[0]))
            if (receipt.event_id, receipt.idempotency_key, receipt.request_digest, receipt.order_digest) != (
                event.event_id, event.idempotency_key, event.request_digest, event.order_digest
            ):
                raise ValueError("Receipt identity mismatch")
        return receipt

    def verify_exact(self, run_id: UUID, incident: UUID, epoch: int, events: list[SyncEvent]) -> dict[UUID, tuple[UUID, UUID]]:
        """Compare the actual persisted payload and receipt identities, not only counts."""
        with psycopg.connect(self.dsn, row_factory=dict_row, connect_timeout=2,
                             options="-c statement_timeout=5000 -c lock_timeout=2000") as con:
            rows = con.execute("SELECT * FROM public.read_recovery_receipts(%s,%s,%s)", (run_id, incident, epoch)).fetchall()
        expected = {event.event_id: event for event in events}
        if len(rows) != len(expected) or {row["source_event_id"] for row in rows} != set(expected):
            raise ValueError("Target receipt set differs")
        receipts: dict[UUID, tuple[UUID, UUID]] = {}
        for row in rows:
            event = expected[row["source_event_id"]]
            order = StoredOrder.model_validate_json(json.dumps(row["payload_json"]))
            verify_stored_order(order)
            if (row["idempotency_key"], row["request_digest"], row["order_digest"], order.idempotency_key,
                order.request_digest, order.order_digest) != (event.idempotency_key,event.request_digest,event.order_digest,
                event.idempotency_key,event.request_digest,event.order_digest):
                raise ValueError("Receipt or imported payload differs")
            if (order.normalized_request,order.priced_items,order.total_amount_krw) != (
                event.stored_order.normalized_request,event.stored_order.priced_items,event.stored_order.total_amount_krw):
                raise ValueError("Imported business payload differs")
            if order.order_ref != row["primary_order_ref"]:
                raise ValueError("Imported order reference differs")
            receipts[event.event_id] = (row["receipt_id"], row["primary_order_ref"])
        return receipts
