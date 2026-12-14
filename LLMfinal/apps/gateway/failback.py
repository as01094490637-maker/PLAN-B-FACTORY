"""Explicit final return for the local synthetic recovery extension.

No generated worker receives a fence credential. A consumed intent is durable
before PostgreSQL opens; if an effect is uncertain, gateway stays closed.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

if TYPE_CHECKING:
    from apps.gateway.recovery_runtime import RecoveryRuntime


class FailbackBlocked(ValueError):
    """Final return cannot safely proceed."""


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat()


class PostgresReturnFence:
    """Use the existing dedicated controller_fence role, not the sync role."""

    def __init__(self, dsn: str) -> None:
        from psycopg.conninfo import conninfo_to_dict, make_conninfo

        parsed = conninfo_to_dict(dsn)
        if (parsed.get("host"), parsed.get("port"), parsed.get("dbname"), parsed.get("user")) != (
            "127.0.0.1", "5433", "plan_b_factory", "controller_fence"
        ) or parsed.get("hostaddr") not in {None, "127.0.0.1"}:
            raise ValueError("Only the local controller_fence DSN may reopen the primary")
        self._dsn = make_conninfo(dsn, hostaddr="127.0.0.1")

    def __call__(self, epoch: int) -> None:
        import psycopg

        if type(epoch) is not int or not 0 <= epoch < 2**63 - 1:
            raise FailbackBlocked("Invalid return epoch")
        with psycopg.connect(self._dsn, connect_timeout=2,
                             options="-c statement_timeout=2500 -c lock_timeout=2000") as con:
            row = con.execute("SELECT mode,epoch FROM public.service_write_fence WHERE singleton=1 FOR UPDATE").fetchone()
            if row != ("NONE", epoch):
                raise FailbackBlocked("PostgreSQL fence is not the expected closed epoch")
            changed = con.execute(
                "UPDATE public.service_write_fence SET mode='PRIMARY',epoch=%s,updated_at=CURRENT_TIMESTAMP "
                "WHERE singleton=1 AND mode='NONE' AND epoch=%s RETURNING mode,epoch", (epoch + 1, epoch)
            ).fetchone()
            if changed != ("PRIMARY", epoch + 1):
                raise FailbackBlocked("PostgreSQL compare-and-swap failed")


class FailbackCoordinator:
    def __init__(self, runtime: RecoveryRuntime, reopen: Callable[[int], None],
                 ready: Callable[[], bool], *, events_reader: Callable[..., Any],
                 snapshot_digest: Callable[..., str]) -> None:
        self.runtime = runtime
        self.reopen = reopen
        self.ready = ready
        self.events_reader = events_reader
        self.snapshot_digest = snapshot_digest

    def _local(self, con: Any, run_id: UUID, revision: int) -> tuple[Any, list[Any], dict[UUID, tuple[UUID, UUID]], str]:
        r = self.runtime
        row = r._run(con, run_id, revision)
        admission = r.store._require_closed_drained(con, r.store._active)
        active = r._admission(con)
        if (row["state"] != "AWAITING_FAILBACK_APPROVAL" or active["active_run_id"] != str(run_id)
                or admission["epoch"] != row["epoch"]):
            raise FailbackBlocked("Run is not awaiting final return at the current closed epoch")
        if con.execute("SELECT 1 FROM inflight_primary WHERE outcome IN ('PENDING','UNKNOWN_COMMIT') LIMIT 1").fetchone():
            raise FailbackBlocked("Primary intents remain unresolved")
        events = self.events_reader(con, run_id)
        if (row["frozen_hwm"] != max((e.source_local_seq for e in events), default=0)
                or row["frozen_digest"] != self.snapshot_digest(events)):
            raise FailbackBlocked("Frozen source changed")
        rows = con.execute(
            "SELECT o.event_id,o.receipt_id,o.primary_order_ref,o.synced_at FROM outbox o "
            "JOIN fallback_orders f ON f.local_seq=o.source_local_seq WHERE f.run_id=?", (str(run_id),)
        ).fetchall()
        if len(rows) != len(events) or any(not all(x) for x in rows):
            raise FailbackBlocked("Missing durable receipt")
        receipts = {UUID(x[0]): (UUID(x[1]), UUID(x[2])) for x in rows}
        if set(receipts) != {e.event_id for e in events}:
            raise FailbackBlocked("Receipt set differs")
        proof = _digest({"run_id": str(run_id), "incident_id": row["incident_id"], "epoch": row["epoch"],
                         "hwm": row["frozen_hwm"], "source": row["frozen_digest"],
                         "receipts": sorted((str(k), str(v[0]), str(v[1])) for k, v in receipts.items())})
        return row, events, receipts, proof

    def _exact(self, con: Any, run_id: UUID, revision: int) -> tuple[Any, str]:
        r = self.runtime
        if r.importer is None or not self.ready():
            raise FailbackBlocked("Recovered primary or importer unavailable")
        row, events, receipts, proof = self._local(con, run_id, revision)
        r._fenced(row["epoch"])
        if r.importer.verify_exact(run_id, UUID(row["incident_id"]), row["epoch"], events) != receipts:
            raise FailbackBlocked("PostgreSQL receipt or business payload differs")
        r._fenced(row["epoch"])
        return row, proof

    def prepare(self, run_id: UUID, revision: int) -> dict[str, object]:
        r = self.runtime
        with r.operation_lock, r.store._transition_lock, r.store._condition, r.store._connect() as con:
            r.store._require_started()
            con.execute("BEGIN IMMEDIATE")
            row, proof = self._exact(con, run_id, revision)
            binding = json.loads(row["artifact_binding"])
            verification = binding.get("verification_report_sha256")
            if not isinstance(verification, str) or len(verification) != 64 or any(c not in "0123456789abcdef" for c in verification):
                raise FailbackBlocked("Original verification binding missing")
            existing = con.execute("SELECT * FROM approvals WHERE run_id=? AND action='FALLBACK_RETURN' ORDER BY expected_revision DESC LIMIT 1", (str(run_id),)).fetchone()
            if existing is not None:
                if existing["consumed_at"] is not None:
                    raise FailbackBlocked("Previous return intent consumed; manual inspection required")
                if datetime.fromisoformat(existing["expires_at"]) > datetime.now(UTC):
                    if (existing["expected_revision"] != revision or existing["binding"] != row["artifact_binding"]
                            or existing["epoch"] != row["epoch"] or existing["reconciliation_report_sha256"] != proof):
                        raise FailbackBlocked("Existing return approval differs")
                    return {"run_id": str(run_id), "approval_id": existing["approval_id"],
                            "expected_revision": revision, "expires_at": existing["expires_at"]}
                con.execute("UPDATE recovery_runs SET state_revision=state_revision+1 WHERE run_id=?", (str(run_id),))
                revision += 1
            approval = uuid4()
            expiry = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
            con.execute("INSERT INTO approvals(approval_id,run_id,action,binding,epoch,expected_revision,operator_id,"
                        "verification_report_sha256,reconciliation_report_sha256,frozen_hwm,expires_at) "
                        "VALUES (?,?,'FALLBACK_RETURN',?,?,?,?,?,?,?,?)",
                        (str(approval), str(run_id), row["artifact_binding"], row["epoch"], revision,
                         "local-operator", verification, proof, row["frozen_hwm"], expiry))
            r.store._audit(con, "failback_target_issued", {"approval_id": str(approval), "reconciliation_sha256": proof}, run_id=str(run_id))
            con.commit()
            return {"run_id": str(run_id), "approval_id": str(approval), "expected_revision": revision, "expires_at": expiry}

    def complete(self, run_id: UUID, approval_id: UUID, revision: int) -> dict[str, object]:
        r = self.runtime
        with r.operation_lock, r.store._transition_lock, r.store._condition:
            r.store._require_started()
            with r.store._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                row, proof = self._exact(con, run_id, revision)
                approval = con.execute("SELECT * FROM approvals WHERE approval_id=? AND run_id=? AND action='FALLBACK_RETURN'",
                                       (str(approval_id), str(run_id))).fetchone()
                if (approval is None or approval["consumed_at"] is not None or approval["expected_revision"] != revision
                        or approval["epoch"] != row["epoch"] or approval["binding"] != row["artifact_binding"]
                        or approval["frozen_hwm"] != row["frozen_hwm"] or approval["reconciliation_report_sha256"] != proof
                        or approval["verification_report_sha256"] != json.loads(row["artifact_binding"]).get("verification_report_sha256")
                        or datetime.fromisoformat(approval["expires_at"]) <= datetime.now(UTC)):
                    raise FailbackBlocked("Return approval is absent, stale, consumed, expired or mismatched")
                epoch = row["epoch"]
                # Commit the intent BEFORE the external write. Never reopen on an
                # uncertain result, even if the local gateway is restarted.
                con.execute("UPDATE approvals SET consumed_at=? WHERE approval_id=?", (_now(), str(approval_id)))
                r.store._audit(con, "failback_intent", {"approval_id": str(approval_id), "from_epoch": epoch,
                    "to_epoch": epoch + 1, "reconciliation_sha256": proof}, run_id=str(run_id))
                con.commit()
            self.reopen(epoch)
            if r.fence() != ("PRIMARY", epoch + 1) or not self.ready():
                raise FailbackBlocked("Primary effect unconfirmed; gateway remains closed")
            with r.store._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                row, _, _, current_proof = self._local(con, run_id, revision)
                if current_proof != proof or r.fence() != ("PRIMARY", epoch + 1):
                    raise FailbackBlocked("Return observations changed; gateway remains closed")
                r._step(con, row, "CLOSED", failback_approved=True, bindings_match=True, sync_exact=True,
                        unknown_intents_resolved=True, primary_open_observed=True)
                changed = con.execute("UPDATE admission SET writer_mode='PRIMARY',epoch=?,active_run_id=NULL,"
                    "revision=revision+1,updated_at=? WHERE singleton=1 AND writer_mode='NONE' AND epoch=? AND active_run_id=?",
                    (epoch + 1, _now(), epoch, str(run_id))).rowcount
                if changed != 1:
                    raise FailbackBlocked("Gateway compare-and-swap failed")
                r.store._audit(con, "failback_completed", {"approval_id": str(approval_id), "epoch": epoch + 1,
                    "reconciliation_sha256": proof}, run_id=str(run_id))
                con.commit()
            return {"state": "CLOSED", "writer_mode": "PRIMARY", "epoch": epoch + 1, "run_id": str(run_id)}
