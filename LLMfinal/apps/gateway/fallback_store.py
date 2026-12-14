"""Atomic fallback order/outbox write, callable only by a trusted serving controller.

This module grants no activation capability. The caller must obtain the model's
accepted decision from the bound, isolated worker before calling commit_order.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from apps.gateway.store import GatewayError, GatewayStore, _utcnow
from packages.contracts.models import CanonicalOrderRequest, CatalogSnapshot, StoredOrder
from packages.contracts.ordering import build_stored_order, request_digest, verify_stored_order


@dataclass(frozen=True)
class ServingContext:
    run_id: UUID
    incident_id: UUID
    epoch: int
    candidate_sha256: str
    expires_at: datetime | None = None


def commit_order(
    store: GatewayStore,
    context: ServingContext,
    request: CanonicalOrderRequest,
    key: UUID,
    catalog: CatalogSnapshot,
) -> tuple[StoredOrder, bool]:
    """Persist one already-validated fallback order and its outbox event together.

    The serving controller must call the generated validator first. This function
    checks the trusted catalog and admission again under the SQLite writer lock.
    """
    digest = request_digest(request)
    with store._condition:
        store._require_started()
        with store._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            if context.expires_at is not None and context.expires_at <= datetime.now(UTC):
                raise GatewayError("SERVING_LEASE_EXPIRED", 503, "Serving lease expired", True)
            admission = con.execute(
                "SELECT writer_mode,epoch,active_run_id FROM admission WHERE singleton=1"
            ).fetchone()
            run = con.execute(
                "SELECT incident_id,state,epoch,artifact_binding FROM recovery_runs WHERE run_id=?",
                (str(context.run_id),),
            ).fetchone()
            if (
                admission is None or run is None
                or admission[0] != "FALLBACK" or admission[1] != context.epoch
                or admission[2] != str(context.run_id)
                or run[0] != str(context.incident_id) or run[1] != "FALLBACK_ACTIVE"
                or run[2] != context.epoch
                or json.loads(run[3]).get("candidate_sha256") != context.candidate_sha256
            ):
                raise GatewayError("ADMISSION_CLOSED", 503, "Fallback admission is closed", True)
            binding = json.loads(run[3])
            if "serving_expires_at" in binding and (
                context.expires_at is None or context.expires_at.isoformat() != binding["serving_expires_at"]
            ):
                raise GatewayError("SERVING_LEASE_CHANGED", 503, "Serving lease changed", True)
            old = con.execute(
                "SELECT payload_json,request_digest FROM fallback_orders WHERE idempotency_key=?",
                (str(key),),
            ).fetchone()
            if old is not None:
                order = StoredOrder.model_validate_json(old[0])
                verify_stored_order(order)
                if old[1] != digest:
                    raise GatewayError("IDEMPOTENCY_CONFLICT", 409, "Key identifies another order")
                return order, True
            if con.execute(
                "SELECT 1 FROM inflight_primary WHERE idempotency_key=? LIMIT 1", (str(key),)
            ).fetchone():
                raise GatewayError("IDEMPOTENCY_CONFLICT", 409, "Key has a primary intent")
            previous = con.execute(
                "SELECT seq FROM sqlite_sequence WHERE name='fallback_orders'"
            ).fetchone()
            local_seq = int(previous[0]) + 1 if previous else 1
            order = build_stored_order(request, key, catalog).model_copy(
                update={"source": "fallback", "incident_id": context.incident_id,
                        "source_local_seq": local_seq}
            )
            order = StoredOrder.model_validate_json(order.model_dump_json())
            verify_stored_order(order)
            payload = order.model_dump_json()
            columns = (
                local_seq, str(order.order_ref), str(key), order.request_digest,
                order.order_digest, payload, str(context.incident_id),
                str(context.run_id), context.epoch, order.created_at.isoformat(),
            )
            con.execute(
                "INSERT INTO fallback_orders(local_seq,order_ref,idempotency_key,request_digest,"
                "order_digest,payload_json,incident_id,run_id,accepted_epoch,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)", columns,
            )
            con.execute(
                "INSERT INTO outbox(event_id,aggregate_ref,idempotency_key,request_digest,"
                "order_digest,payload_json,source_local_seq) VALUES (?,?,?,?,?,?,?)",
                (str(uuid4()), str(order.order_ref), str(key), order.request_digest,
                 order.order_digest, payload, local_seq),
            )
            store._audit(
                con, "fallback_order_committed",
                {"order_ref": str(order.order_ref), "local_seq": local_seq,
                 "idempotency_key": str(key), "order_digest": order.order_digest,
                 "candidate_sha256": context.candidate_sha256, "at": _utcnow()},
                run_id=str(context.run_id), incident_id=str(context.incident_id),
            )
            if context.expires_at is not None and context.expires_at <= datetime.now(UTC):
                raise GatewayError("SERVING_LEASE_EXPIRED", 503, "Serving lease expired", True)
            con.commit()
            return order, False
