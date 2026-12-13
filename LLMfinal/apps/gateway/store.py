"""Sole SQLite admission/journal writer with process ownership and fail-closed boot."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO, Literal, cast
from uuid import UUID, uuid4

from packages.contracts.common import contract_digest
from packages.contracts.ddl import sqlite_ddl
from packages.contracts.models import (
    AppendEventPayload,
    CreateRunPayload,
    IncidentEventPayload,
    StageEventPayload,
    TransitionPayload,
    WorkflowCommand,
)
from packages.contracts.state import (
    RecoveryState,
    TransitionContext,
    TransitionError,
    validate_transition,
)

Outcome = Literal["COMMITTED", "FAILED", "UNKNOWN_COMMIT"]
FenceObserver = Callable[[], tuple[str, int]]
EvidenceVerifier = Callable[[UUID, str], bool]
TERMINAL_STATES = ("CLOSED", "ABORTED")
PHASE3_STAGES = frozenset(
    {
        "outage_injected",
        "incident_confirmed",
        "primary_fence_closed",
        "evidence_ready",
        "primary_readiness_stable",
    }
)


class GatewayError(Exception):
    def __init__(self, code: str, status: int, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        self.retryable = retryable


@dataclass(frozen=True)
class AdmissionSnapshot:
    mode: str
    epoch: int
    revision: int
    drained: bool = True

    def to_dict(self) -> dict[str, str | int | bool]:
        return asdict(self)


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


class GatewayStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path).resolve()
        self._condition = threading.Condition(threading.RLock())
        self._transition_lock = threading.Lock()
        self._file: BinaryIO | None = None
        self._active: set[str] = set()
        self._boot_id = str(uuid4())
        self._started = False

    def _acquire_owner(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.with_suffix(self.path.suffix + ".writer.lock").open("a+b")
        try:
            handle.seek(0, 2)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            raise GatewayError(
                "WRITER_ALREADY_RUNNING", 503, "Gateway writer is already owned"
            ) from exc
        self._file = handle

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        try:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA busy_timeout=5000")
            con.execute("PRAGMA synchronous=FULL")
            if con.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
                raise RuntimeError("foreign keys not enabled")
            if con.execute("PRAGMA synchronous").fetchone()[0] != 2:
                raise RuntimeError("full synchronous durability not enabled")
            if con.execute("PRAGMA busy_timeout").fetchone()[0] != 5000:
                raise RuntimeError("bounded busy timeout not enabled")
            yield con
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise
        finally:
            con.close()

    def _audit(
        self,
        con: sqlite3.Connection,
        kind: str,
        payload: dict[str, object],
        *,
        run_id: str | None = None,
        incident_id: str | None = None,
        actor: str = "gateway",
    ) -> dict[str, object]:
        last = con.execute(
            "SELECT seq,event_hash FROM audit_events ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        seq, prev = (int(last[0]) + 1, str(last[1])) if last else (1, "0" * 64)
        event_id, timestamp = str(uuid4()), _utcnow()
        monotonic_ns = time.monotonic_ns()
        serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        envelope = {
            "event_id": event_id,
            "seq": seq,
            "type": kind,
            "actor": actor,
            "timestamp": timestamp,
            "boot_id": self._boot_id,
            "monotonic_ns": monotonic_ns,
            "payload": payload,
            "prev_hash": prev,
        }
        if run_id is not None or incident_id is not None:
            envelope["run_id"] = run_id
            envelope["incident_id"] = incident_id
        digest = hashlib.sha256(
            json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
        con.execute(
            "INSERT INTO audit_events(event_id,run_id,incident_id,seq,type,actor,timestamp,boot_id,monotonic_ns,payload_json,prev_hash,event_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                event_id,
                run_id,
                incident_id,
                seq,
                kind,
                actor,
                timestamp,
                self._boot_id,
                monotonic_ns,
                serialized,
                prev,
                digest,
            ),
        )
        return {**envelope, "event_hash": digest, "run_id": run_id, "incident_id": incident_id}

    def start(self) -> None:
        with self._condition:
            if self._started:
                raise RuntimeError("gateway store already started")
            self._acquire_owner()
            try:
                with self._connect() as con:
                    if con.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                        raise RuntimeError("WAL mode not available")
                    existing = con.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                    if not existing:
                        con.executescript(sqlite_ddl())
                        con.execute("PRAGMA user_version=1")
                    required = {
                        "admission",
                        "inflight_primary",
                        "audit_events",
                        "recovery_runs",
                        "fallback_orders",
                        "outbox",
                        "approvals",
                        "workflow_commands",
                    }
                    tables = {
                        str(r[0])
                        for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
                    }
                    if (
                        not required <= tables
                        or con.execute("PRAGMA user_version").fetchone()[0] != 1
                    ):
                        raise RuntimeError("gateway schema requires an explicit migration")
                    con.execute("BEGIN IMMEDIATE")
                    con.execute(
                        "UPDATE admission SET writer_mode='NONE',revision=revision+1,updated_at=? WHERE singleton=1",
                        (_utcnow(),),
                    )
                    abandoned = con.execute(
                        "UPDATE inflight_primary SET outcome='UNKNOWN_COMMIT',completed_at=? WHERE outcome='PENDING'",
                        (_utcnow(),),
                    ).rowcount
                    self._audit(con, "gateway_boot_closed", {"abandoned_pending": abandoned})
                    for run in con.execute(
                        "SELECT run_id,incident_id,state,state_revision FROM recovery_runs WHERE state NOT IN ('CLOSED','ABORTED','RECOVERY_REQUIRED')"
                    ).fetchall():
                        con.execute(
                            "UPDATE recovery_runs SET state='RECOVERY_REQUIRED',state_revision=state_revision+1 WHERE run_id=? AND state_revision=?",
                            (run["run_id"], run["state_revision"]),
                        )
                        self._audit(
                            con,
                            "state_transition",
                            {
                                "kind": "state_transition",
                                "previous": run["state"],
                                "next": "RECOVERY_REQUIRED",
                                "reason": "gateway_restart_requires_manual_recovery",
                                "artifact_sha256": None,
                            },
                            run_id=str(run["run_id"]),
                            incident_id=str(run["incident_id"]),
                        )
                    con.commit()
                self._started = True
            except Exception:
                self._release_owner()
                raise

    def _release_owner(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    def close(self) -> None:
        with self._condition:
            if self._active:
                raise RuntimeError("cannot release ownership while requests are active")
            self._started = False
            self._release_owner()

    def _require_started(self) -> None:
        if not self._started:
            raise GatewayError("GATEWAY_NOT_STARTED", 503, "Gateway writer is not available", True)

    def snapshot(self) -> AdmissionSnapshot:
        with self._condition:
            self._require_started()
            with self._connect() as con:
                row = con.execute(
                    "SELECT writer_mode,epoch,revision FROM admission WHERE singleton=1"
                ).fetchone()
                if row is None:
                    raise RuntimeError("singleton admission missing")
                return AdmissionSnapshot(str(row[0]), int(row[1]), int(row[2]), not self._active)

    def set_admission(
        self,
        expected_revision: int,
        epoch: int,
        mode: str,
        fence_observer: FenceObserver,
        timeout: float = 5,
    ) -> AdmissionSnapshot:
        # Admission commands remain serialized while a close waits for drain.
        # Request completion uses only _condition and can still release the drain.
        with self._transition_lock:
            return self._set_admission(expected_revision, epoch, mode, fence_observer, timeout)

    def _set_admission(
        self,
        expected_revision: int,
        epoch: int,
        mode: str,
        fence_observer: FenceObserver,
        timeout: float,
    ) -> AdmissionSnapshot:
        with self._condition:
            self._require_started()
            if mode not in {"PRIMARY", "NONE"}:
                raise GatewayError("MODE_NOT_SUPPORTED", 422, "Phase 2 supports PRIMARY or NONE")
            current = self.snapshot()
            if current.revision != expected_revision or epoch < current.epoch:
                raise GatewayError(
                    "ADMISSION_CONFLICT", 409, "Admission revision or epoch is stale"
                )
            with self._connect() as con:
                if mode == "PRIMARY":
                    if con.execute(
                        "SELECT 1 FROM recovery_runs WHERE state NOT IN ('CLOSED','ABORTED') LIMIT 1"
                    ).fetchone():
                        raise GatewayError(
                            "RECOVERY_RUN_ACTIVE",
                            503,
                            "An unfinished recovery run prevents reopening",
                        )
                    if (
                        self._active
                        or con.execute(
                            "SELECT 1 FROM inflight_primary WHERE outcome IN ('PENDING','UNKNOWN_COMMIT') LIMIT 1"
                        ).fetchone()
                    ):
                        raise GatewayError(
                            "UNRESOLVED_PRIMARY_INTENTS",
                            503,
                            "Unresolved primary intents prevent reopening",
                        )
                    try:
                        observed_mode, observed_epoch = fence_observer()
                    except Exception as exc:
                        raise GatewayError(
                            "FENCE_UNAVAILABLE", 503, "Primary fence cannot be confirmed", True
                        ) from exc
                    if (observed_mode, observed_epoch) != ("PRIMARY", epoch):
                        raise GatewayError(
                            "FENCE_MISMATCH",
                            503,
                            "Primary fence does not permit the requested epoch",
                        )
                con.execute("BEGIN IMMEDIATE")
                changed = con.execute(
                    "UPDATE admission SET writer_mode=?,epoch=?,revision=revision+1,updated_at=? WHERE singleton=1 AND revision=?",
                    (mode, epoch, _utcnow(), expected_revision),
                ).rowcount
                if changed != 1:
                    con.rollback()
                    raise GatewayError("ADMISSION_CONFLICT", 409, "Admission revision is stale")
                self._audit(
                    con,
                    "admission_changed",
                    {"mode": mode, "epoch": epoch, "previous_revision": expected_revision},
                )
                con.commit()
            if mode == "NONE":
                deadline = time.monotonic() + timeout
                while self._active:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise GatewayError(
                            "DRAIN_TIMEOUT",
                            503,
                            "Admission is closed; in-flight requests remain",
                            True,
                        )
                    self._condition.wait(remaining)
            return self.snapshot()

    def begin_request(self, key: UUID, digest: str) -> tuple[UUID, int]:
        with self._condition:
            self._require_started()
            request_id = uuid4()
            with self._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                row = con.execute(
                    "SELECT writer_mode,epoch FROM admission WHERE singleton=1"
                ).fetchone()
                if row is None or row[0] != "PRIMARY":
                    con.rollback()
                    raise GatewayError("ADMISSION_CLOSED", 503, "Order admission is closed", True)
                different = con.execute(
                    "SELECT 1 FROM inflight_primary WHERE idempotency_key=? AND request_digest<>? LIMIT 1",
                    (str(key), digest),
                ).fetchone()
                if different:
                    con.rollback()
                    raise GatewayError(
                        "IDEMPOTENCY_CONFLICT", 409, "Idempotency key identifies another request"
                    )
                epoch = int(row[1])
                con.execute(
                    "INSERT INTO inflight_primary(request_id,idempotency_key,request_digest,epoch,outcome,started_at) VALUES (?,?,?,?,'PENDING',?)",
                    (str(request_id), str(key), digest, epoch, _utcnow()),
                )
                self._audit(
                    con,
                    "primary_request_started",
                    {
                        "request_id": str(request_id),
                        "idempotency_key": str(key),
                        "request_digest": digest,
                        "epoch": epoch,
                    },
                )
                con.commit()
            self._active.add(str(request_id))
            return request_id, epoch

    def finish_request(self, request_id: UUID, outcome: Outcome) -> None:
        with self._condition:
            self._require_started()
            try:
                with self._connect() as con:
                    con.execute("BEGIN IMMEDIATE")
                    row = con.execute(
                        "SELECT idempotency_key,request_digest,outcome FROM inflight_primary WHERE request_id=?",
                        (str(request_id),),
                    ).fetchone()
                    if row is None or row[2] != "PENDING":
                        raise RuntimeError("request journal identity is not pending")
                    con.execute(
                        "UPDATE inflight_primary SET outcome=?,completed_at=? WHERE request_id=?",
                        (outcome, _utcnow(), str(request_id)),
                    )
                    if outcome == "COMMITTED":
                        con.execute(
                            "UPDATE inflight_primary SET outcome='COMMITTED',completed_at=? WHERE idempotency_key=? AND request_digest=? AND outcome='UNKNOWN_COMMIT'",
                            (_utcnow(), row[0], row[1]),
                        )
                    self._audit(
                        con,
                        "primary_request_completed",
                        {"request_id": str(request_id), "outcome": outcome},
                    )
                    con.commit()
            finally:
                self._active.discard(str(request_id))
                self._condition.notify_all()

    def journal(self) -> list[dict[str, object]]:
        with self._condition:
            self._require_started()
            with self._connect() as con:
                return [
                    dict(r)
                    for r in con.execute(
                        "SELECT * FROM inflight_primary ORDER BY started_at,request_id"
                    )
                ]

    @staticmethod
    def _run_dict(row: sqlite3.Row) -> dict[str, object]:
        return {
            "run_id": str(row["run_id"]),
            "incident_id": str(row["incident_id"]),
            "state": str(row["state"]),
            "state_revision": int(row["state_revision"]),
            "epoch": int(row["epoch"]),
            "artifact_binding": json.loads(row["artifact_binding"]),
            "frozen_hwm": row["frozen_hwm"],
            "frozen_digest": row["frozen_digest"],
        }

    def active_run(self) -> dict[str, object] | None:
        with self._condition:
            self._require_started()
            with self._connect() as con:
                rows = con.execute(
                    "SELECT * FROM recovery_runs WHERE state NOT IN ('CLOSED','ABORTED') ORDER BY rowid LIMIT 2"
                ).fetchall()
                if len(rows) > 1:
                    raise GatewayError(
                        "RECOVERY_STATE_CONFLICT",
                        503,
                        "More than one unfinished recovery run exists",
                    )
                return self._run_dict(rows[0]) if rows else None

    def get_run(self, run_id: UUID) -> dict[str, object] | None:
        with self._condition:
            self._require_started()
            with self._connect() as con:
                row = con.execute(
                    "SELECT * FROM recovery_runs WHERE run_id=?", (str(run_id),)
                ).fetchone()
                return self._run_dict(row) if row else None

    def events(self, run_id: UUID) -> list[dict[str, object]]:
        with self._condition:
            self._require_started()
            with self._connect() as con:
                rows = con.execute(
                    "SELECT * FROM audit_events WHERE run_id=? ORDER BY seq LIMIT 100",
                    (str(run_id),),
                ).fetchall()
                return [{**dict(row), "payload": json.loads(row["payload_json"])} for row in rows]

    @staticmethod
    def _require_closed_drained(con: sqlite3.Connection, active: set[str]) -> sqlite3.Row:
        admission = con.execute(
            "SELECT writer_mode,epoch FROM admission WHERE singleton=1"
        ).fetchone()
        if admission is None or admission["writer_mode"] != "NONE":
            raise GatewayError(
                "ADMISSION_NOT_CLOSED", 409, "Recovery workflow requires closed admission"
            )
        if (
            active
            or con.execute(
                "SELECT 1 FROM inflight_primary WHERE outcome='PENDING' LIMIT 1"
            ).fetchone()
        ):
            raise GatewayError("DRAIN_INCOMPLETE", 409, "Primary requests have not drained")
        return cast(sqlite3.Row, admission)

    def apply_command(
        self,
        command: WorkflowCommand,
        fence_observer: FenceObserver,
        evidence_verifier: EvidenceVerifier,
    ) -> dict[str, object]:
        # Serialize workflow authority with admission commands. Request completion
        # does not need _transition_lock and remains able to finish its journal.
        with self._transition_lock, self._condition:
            self._require_started()
            digest = contract_digest(command)
            with self._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                previous = con.execute(
                    "SELECT request_digest,result_json FROM workflow_commands WHERE command_id=?",
                    (str(command.command_id),),
                ).fetchone()
                if previous:
                    if previous["request_digest"] != digest:
                        raise GatewayError(
                            "COMMAND_ID_CONFLICT", 409, "Command ID identifies another request"
                        )
                    result: dict[str, object] = json.loads(previous["result_json"])
                    con.rollback()
                    return result
                if isinstance(command.payload, CreateRunPayload):
                    result = self._create_run(con, command, command.payload)
                elif isinstance(command.payload, TransitionPayload):
                    result = self._transition_run(
                        con, command, command.payload, fence_observer, evidence_verifier
                    )
                elif isinstance(command.payload, AppendEventPayload):
                    result = self._append_run_event(con, command, command.payload)
                else:
                    raise GatewayError(
                        "COMMAND_NOT_IMPLEMENTED",
                        501,
                        "This workflow command is unavailable in Phase 3",
                    )
                con.execute(
                    "INSERT INTO workflow_commands(command_id,command_type,request_digest,result_json,completed_at) VALUES (?,?,?,?,?)",
                    (
                        str(command.command_id),
                        command.kind,
                        digest,
                        json.dumps(result, sort_keys=True, separators=(",", ":")),
                        _utcnow(),
                    ),
                )
                con.commit()
                return result

    def _create_run(
        self, con: sqlite3.Connection, command: WorkflowCommand, payload: CreateRunPayload
    ) -> dict[str, object]:
        existing = con.execute(
            "SELECT * FROM recovery_runs WHERE incident_id=?", (str(payload.incident.incident_id),)
        ).fetchone()
        if existing:
            return self._run_dict(existing)
        admission = self._require_closed_drained(con, self._active)
        if command.expected_revision != 0 or payload.epoch != admission["epoch"]:
            raise GatewayError("STATE_CONFLICT", 409, "Initial run revision or epoch is stale")
        if con.execute(
            "SELECT 1 FROM recovery_runs WHERE state NOT IN ('CLOSED','ABORTED') LIMIT 1"
        ).fetchone():
            raise GatewayError(
                "RECOVERY_RUN_ACTIVE", 409, "An unfinished recovery run already exists"
            )
        run_id, incident_id = str(uuid4()), str(payload.incident.incident_id)
        con.execute(
            "INSERT INTO recovery_runs(run_id,incident_id,state,state_revision,epoch) VALUES (?,?,'INCIDENT_CONFIRMED',0,?)",
            (run_id, incident_id, payload.epoch),
        )
        self._audit(
            con,
            "incident",
            {"kind": "incident", "signal": payload.incident.model_dump(mode="json")},
            run_id=run_id,
            incident_id=incident_id,
            actor="detector",
        )
        row = con.execute("SELECT * FROM recovery_runs WHERE run_id=?", (run_id,)).fetchone()
        assert row is not None
        return self._run_dict(row)

    @staticmethod
    def _command_run(con: sqlite3.Connection, command: WorkflowCommand) -> sqlite3.Row:
        row = con.execute(
            "SELECT * FROM recovery_runs WHERE run_id=?", (str(command.run_id),)
        ).fetchone()
        if row is None:
            raise GatewayError("RUN_NOT_FOUND", 404, "Recovery run was not found")
        if command.expected_revision != row["state_revision"]:
            raise GatewayError("STATE_CONFLICT", 409, "Run revision is stale")
        if row["state"] in TERMINAL_STATES:
            raise GatewayError("RUN_CLOSED", 409, "Recovery run is immutable")
        return cast(sqlite3.Row, row)

    def _transition_run(
        self,
        con: sqlite3.Connection,
        command: WorkflowCommand,
        payload: TransitionPayload,
        fence_observer: FenceObserver,
        evidence_verifier: EvidenceVerifier,
    ) -> dict[str, object]:
        row = self._command_run(con, command)
        current = RecoveryState(row["state"])
        allowed_context = (
            current == RecoveryState.INCIDENT_CONFIRMED
            and payload.target == RecoveryState.CONTEXT_READY
        )
        if not allowed_context and payload.target != RecoveryState.RECOVERY_REQUIRED:
            raise GatewayError("TRANSITION_NOT_IMPLEMENTED", 501, "Transition is outside Phase 3")
        if payload.current != current:
            raise GatewayError("STATE_CONFLICT", 409, "Observed current state is stale")
        admission = self._require_closed_drained(con, self._active)
        primary_fenced = False
        evidence_valid = False
        if allowed_context:
            try:
                primary_fenced = fence_observer() == ("NONE", row["epoch"])
            except Exception as exc:
                raise GatewayError(
                    "FENCE_UNAVAILABLE", 503, "Primary fence cannot be confirmed", True
                ) from exc
            if primary_fenced:
                try:
                    evidence_valid = (
                        evidence_verifier(UUID(str(row["run_id"])), payload.observed_effect_sha256)
                        is True
                    )
                except Exception:
                    evidence_valid = False
        context_values: dict[str, object] = {name: False for name in TransitionContext.model_fields}
        context_values.update(
            expected_revision=command.expected_revision,
            actual_revision=int(row["state_revision"]),
            expected_epoch=int(row["epoch"]),
            actual_epoch=int(admission["epoch"]),
            gateway_closed=True,
            drained=True,
            primary_fenced=primary_fenced,
            evidence_valid=evidence_valid,
        )
        context = TransitionContext.model_validate(context_values)
        try:
            validate_transition(current, payload.target, context)
        except TransitionError as exc:
            raise GatewayError(
                "TRANSITION_GUARD_FAILED", 409, "Transition lacks verified observations"
            ) from exc
        binding = json.loads(row["artifact_binding"])
        if allowed_context:
            binding["evidence_bundle_sha256"] = payload.observed_effect_sha256
        changed = con.execute(
            "UPDATE recovery_runs SET state=?,state_revision=state_revision+1,artifact_binding=? WHERE run_id=? AND state_revision=?",
            (
                payload.target.value,
                json.dumps(binding, sort_keys=True),
                row["run_id"],
                command.expected_revision,
            ),
        ).rowcount
        if changed != 1:
            raise GatewayError("STATE_CONFLICT", 409, "Run revision is stale")
        self._audit(
            con,
            "state_transition",
            {
                "kind": "state_transition",
                "previous": current.value,
                "next": payload.target.value,
                "reason": payload.reason,
                "artifact_sha256": payload.observed_effect_sha256,
            },
            run_id=str(row["run_id"]),
            incident_id=str(row["incident_id"]),
            actor="control_plane",
        )
        updated = con.execute(
            "SELECT * FROM recovery_runs WHERE run_id=?", (row["run_id"],)
        ).fetchone()
        assert updated is not None
        return self._run_dict(updated)

    def _append_run_event(
        self, con: sqlite3.Connection, command: WorkflowCommand, payload: AppendEventPayload
    ) -> dict[str, object]:
        row = self._command_run(con, command)
        event = payload.event
        if str(event.incident_id) != row["incident_id"]:
            raise GatewayError(
                "INCIDENT_CONFLICT", 409, "Event incident differs from the recovery run"
            )
        if event.event_type not in {"incident", "stage", "failure"}:
            raise GatewayError("EVENT_NOT_IMPLEMENTED", 501, "Event kind is outside Phase 3")
        if (
            isinstance(event.payload, StageEventPayload)
            and event.payload.stage not in PHASE3_STAGES
        ):
            raise GatewayError("EVENT_NOT_IMPLEMENTED", 501, "Stage is outside Phase 3")
        actor = "detector" if isinstance(event.payload, IncidentEventPayload) else "control_plane"
        stored = self._audit(
            con,
            event.event_type,
            event.payload.model_dump(mode="json"),
            run_id=str(row["run_id"]),
            incident_id=str(row["incident_id"]),
            actor=actor,
        )
        return {**self._run_dict(row), "event": stored}
