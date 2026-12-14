"""Read-only frozen source preparation and receipt matching for reconciliation.

The PostgreSQL importer and operator failback are separate required components.
No caller can use this module to mark a run exact or reopen admission.
"""

from __future__ import annotations

from uuid import UUID

from apps.gateway.store import GatewayError, GatewayStore
from packages.contracts.models import StoredOrder, SyncEvent, SyncReceipt
from packages.contracts.ordering import verify_stored_order


def frozen_events(store: GatewayStore, run_id: UUID) -> list[SyncEvent]:
    """Return only persisted events under a closed writer and frozen HWM."""
    with store._condition:
        store._require_started()
        with store._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            state = con.execute(
                "SELECT a.writer_mode,a.active_run_id,r.state,r.frozen_hwm "
                "FROM admission a JOIN recovery_runs r ON r.run_id=? WHERE a.singleton=1",
                (str(run_id),),
            ).fetchone()
            if state is None or state[0] != "NONE" or state[1] != str(run_id) or state[2] not in {
                "SYNCING", "SYNC_FAILED", "RECONCILED", "AWAITING_FAILBACK_APPROVAL"
            } or state[3] is None:
                raise GatewayError("SYNC_NOT_FROZEN", 409, "Fallback source is not frozen")
            rows = con.execute(
                "SELECT o.event_id,o.source_local_seq,o.aggregate_ref,o.idempotency_key,"
                "o.request_digest,o.order_digest,o.payload_json,f.payload_json "
                "FROM outbox o JOIN fallback_orders f ON f.local_seq=o.source_local_seq "
                "WHERE f.run_id=? AND o.source_local_seq<=? ORDER BY o.source_local_seq",
                (str(run_id), int(state[3])),
            ).fetchall()
            events: list[SyncEvent] = []
            for row in rows:
                if row[6] != row[7]:
                    raise GatewayError("SYNC_SOURCE_CORRUPT", 503, "Source and outbox differ")
                order = StoredOrder.model_validate_json(row[6])
                verify_stored_order(order)
                events.append(SyncEvent(
                    event_id=UUID(row[0]), source_local_seq=row[1],
                    fallback_order_ref=UUID(row[2]), idempotency_key=UUID(row[3]),
                    request_digest=row[4], order_digest=row[5], stored_order=order,
                ))
            if con.execute(
                "SELECT 1 FROM fallback_orders f LEFT JOIN outbox o "
                "ON o.source_local_seq=f.local_seq WHERE f.run_id=? "
                "AND f.local_seq<=? AND o.event_id IS NULL LIMIT 1",
                (str(run_id), int(state[3])),
            ).fetchone():
                raise GatewayError("SYNC_SOURCE_CORRUPT", 503, "Fallback order lacks outbox")
            return events


def record_receipt(store: GatewayStore, run_id: UUID, receipt: SyncReceipt) -> None:
    """Persist an authentic importer receipt after matching every source identity.

    The caller must authenticate the primary sync endpoint and verify its response.
    """
    with store._condition:
        store._require_started()
        with store._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            state = con.execute(
                "SELECT a.writer_mode,a.active_run_id,r.state,r.frozen_hwm FROM admission a "
                "JOIN recovery_runs r ON r.run_id=? WHERE a.singleton=1", (str(run_id),)
            ).fetchone()
            if state is None or state[0] != "NONE" or state[1] != str(run_id) or state[2] not in {
                "SYNCING", "SYNC_FAILED"
            } or state[3] is None:
                raise GatewayError("SYNC_NOT_FROZEN", 409, "Sync is not active")
            row = con.execute(
                "SELECT o.source_local_seq,o.idempotency_key,o.request_digest,o.order_digest,"
                "o.synced_at,o.receipt_id,o.primary_order_ref FROM outbox o "
                "JOIN fallback_orders f ON f.local_seq=o.source_local_seq "
                "WHERE o.event_id=? AND f.run_id=?",
                (str(receipt.event_id), str(run_id)),
            ).fetchone()
            if row is None or row[0] > state[3] or (
                str(receipt.idempotency_key), receipt.request_digest, receipt.order_digest
            ) != (row[1], row[2], row[3]):
                raise GatewayError("SYNC_RECEIPT_CONFLICT", 409, "Receipt differs from source")
            if row[4] is not None:
                if (str(receipt.receipt_id), str(receipt.primary_order_ref)) == (row[5], row[6]):
                    return
                raise GatewayError("SYNC_RECEIPT_CONFLICT", 409, "Receipt changed")
            con.execute(
                "UPDATE outbox SET synced_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),"
                "receipt_id=?,primary_order_ref=? WHERE event_id=? AND synced_at IS NULL",
                (str(receipt.receipt_id), str(receipt.primary_order_ref), str(receipt.event_id)),
            )
            store._audit(con, "sync_receipt_recorded", {"event_id": str(receipt.event_id),
                "receipt_id": str(receipt.receipt_id), "primary_order_ref": str(receipt.primary_order_ref)},
                run_id=str(run_id))
            con.commit()
