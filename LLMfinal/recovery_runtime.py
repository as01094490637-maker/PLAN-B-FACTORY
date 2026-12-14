"""Opt-in local recovery integration. Generated code is never executed on the host."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast
from uuid import UUID, uuid4

from apps.control_plane.generation.storage import _read_file
from apps.control_plane.sync_service import frozen_events, record_receipt
from apps.gateway.fallback_store import ServingContext, commit_order
from apps.gateway.store import FenceObserver, GatewayError, GatewayStore, _utcnow
from apps.primary.recovery_import import RecoveryImporter
from apps.runner.broker import DockerBroker
from apps.runner.contracts import RunnerError, ServeRequest, VerifyRequest
from apps.runner.docker_cli import DockerCLI
from apps.runner.readiness import load_readiness
from apps.runner.registry import CandidateRegistry, RegisteredCandidate
from apps.runner.verification import VerificationOutcome, VerificationService
from packages.contracts.common import Hash, NonNegative, StrictModel
from packages.contracts.models import (
    CanonicalOrderRequest,
    CatalogSnapshot,
    OrderResponse,
    StoredOrder,
    SyncEvent,
    WorkerRequest,
)
from packages.contracts.ordering import OrderValidationError, verify_stored_order
from packages.contracts.state import RecoveryState, TransitionContext, validate_transition


def denied(message: str) -> GatewayError:
    return GatewayError("RECOVERY_BLOCKED", 409, message)


class PrepareRecovery(StrictModel):
    run_id: UUID
    job_id: UUID
    candidate_id: UUID
    candidate_sha256: Hash
    verification_directory: UUID
    expected_revision: NonNegative


class ApproveRecovery(StrictModel):
    run_id: UUID
    approval_id: UUID
    expected_revision: NonNegative


class SyncRecovery(StrictModel):
    run_id: UUID
    expected_revision: NonNegative


def snapshot_digest(events: list[SyncEvent]) -> str:
    if len({e.event_id for e in events}) != len(events):
        raise denied("Duplicate event in frozen snapshot")
    if len({e.idempotency_key for e in events}) != len(events):
        raise denied("Duplicate order key in frozen snapshot")
    if len({e.source_local_seq for e in events}) != len(events):
        raise denied("Duplicate source sequence")
    payload = [event.model_dump(mode="json") for event in sorted(events, key=lambda e: e.source_local_seq)]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _events(con: sqlite3.Connection, run_id: UUID) -> list[SyncEvent]:
    rows = con.execute(
        "SELECT f.payload_json,o.payload_json,o.event_id,o.source_local_seq,o.aggregate_ref,"
        "o.idempotency_key,o.request_digest,o.order_digest FROM fallback_orders f LEFT JOIN outbox o "
        "ON f.local_seq=o.source_local_seq WHERE f.run_id=? ORDER BY f.local_seq", (str(run_id),)
    ).fetchall()
    result = []
    for row in rows:
        if row[1] is None or row[0] != row[1]:
            raise denied("Missing or inconsistent outbox")
        order = StoredOrder.model_validate_json(row[0])
        verify_stored_order(order)
        result.append(SyncEvent(event_id=UUID(row[2]), source_local_seq=row[3],
            fallback_order_ref=UUID(row[4]), idempotency_key=UUID(row[5]), request_digest=row[6],
            order_digest=row[7], stored_order=order))
    return result


class RecoveryRuntime:
    """Trusted, local-only extension; controller endpoints require separate operator token.

    Activation is possible only after a fresh, same-incident LIVE report passes the
    existing verifier. The operating lease is short and restart remains fail-closed.
    No automatic approval, fixture promotion, or direct execution of generated Python.
    """
    def __init__(self, store: GatewayStore, fence: FenceObserver, registry_root: Path,
                 readiness_path: Path, docker_config: Path, importer: RecoveryImporter | None) -> None:
        self.store, self.fence, self.importer = store, fence, importer
        self.registry = CandidateRegistry(registry_root)
        self.cli = DockerCLI(docker_config)
        self.readiness_path = readiness_path
        self.verifier = VerificationService(self.cli, self.registry, readiness_path)
        self.operation_lock = threading.RLock()

    @classmethod
    def from_env(cls, store: GatewayStore, fence: FenceObserver) -> RecoveryRuntime:
        root = Path(__file__).resolve().parents[2]
        allowed = (root / "tmp").resolve()
        registry = Path(os.environ["PBF_RECOVERY_REGISTRY_ROOT"]).resolve(strict=True)
        readiness = Path(os.environ["PBF_RECOVERY_READINESS_PATH"]).resolve(strict=True)
        if not registry.is_dir() or not readiness.is_file() or not registry.is_relative_to(allowed) or not readiness.is_relative_to(allowed):
            raise ValueError("Recovery registry/readiness must be under LLMfinal/tmp")
        dsn = os.environ.get("PBF_RECOVERY_SYNC_DSN")
        return cls(store, fence, registry, readiness, allowed / "phase5-docker-config", RecoveryImporter(dsn) if dsn else None)

    def _run(self, con: sqlite3.Connection, run_id: UUID, revision: int | None = None) -> sqlite3.Row:
        row = con.execute("SELECT * FROM recovery_runs WHERE run_id=?", (str(run_id),)).fetchone()
        if row is None or (revision is not None and row["state_revision"] != revision):
            raise denied("Unknown run or stale revision")
        return cast(sqlite3.Row, row)

    def _admission(self, con: sqlite3.Connection) -> sqlite3.Row:
        row = con.execute("SELECT * FROM admission WHERE singleton=1").fetchone()
        if row is None:
            raise denied("Admission missing")
        return cast(sqlite3.Row, row)

    def _fenced(self, epoch: int) -> None:
        if self.fence() != ("NONE", epoch):
            raise denied("Primary fence is not closed at the incident epoch")

    def _step(self, con: sqlite3.Connection, row: sqlite3.Row, target: str, **guards: bool) -> sqlite3.Row:
        admission = self._admission(con)
        values: dict[str, object] = {name: False for name in TransitionContext.model_fields}
        values.update(expected_revision=row["state_revision"], actual_revision=row["state_revision"],
            expected_epoch=row["epoch"], actual_epoch=admission["epoch"])
        values.update(guards)
        validate_transition(RecoveryState(row["state"]), RecoveryState(target), TransitionContext.model_validate(values))
        if con.execute("UPDATE recovery_runs SET state=?,state_revision=state_revision+1 WHERE run_id=? AND state_revision=?",
            (target, row["run_id"], row["state_revision"])).rowcount != 1:
            raise denied("Run revision changed")
        self.store._audit(con, "state_transition", {"kind":"state_transition", "previous":row["state"],
            "next":target, "reason":"verified recovery extension", "artifact_sha256":None},
            run_id=row["run_id"], incident_id=row["incident_id"], actor="recovery_runtime")
        return self._run(con, UUID(row["run_id"]))

    def _outcome(self, selection: VerifyRequest, directory: UUID) -> VerificationOutcome:
        path = self.registry.root / str(selection.candidate_id) / "verifications" / str(directory) / "report.json"
        outcome = self.verifier.load_report(selection, path, require_eligible=True)
        if not outcome.report.eligible or outcome.candidate.record.diagnostic_only or outcome.candidate.security.fatal_count:
            raise denied("Candidate is not eligible for serving")
        return outcome

    def prepare(self, payload: PrepareRecovery) -> dict[str, object]:
        """Bind real verifier evidence, and issue an unconsumed five-minute approval target."""
        selection = VerifyRequest(run_id=payload.run_id, job_id=payload.job_id, candidate_id=payload.candidate_id,
            candidate_sha256=payload.candidate_sha256, purpose="VERIFY")
        with self.operation_lock:
            outcome = self._outcome(selection, payload.verification_directory)
            proof_hash = hashlib.sha256(_read_file(outcome.report_path, 65536)).hexdigest()
            with self.store._transition_lock, self.store._condition, self.store._connect() as con:
                self.store._require_started()
                con.execute("BEGIN IMMEDIATE")
                row = self._run(con, payload.run_id, payload.expected_revision)
                self.store._require_closed_drained(con, self.store._active)
                self._fenced(row["epoch"])
                if row["state"] not in {"CONTEXT_READY", "AWAITING_APPROVAL"}:
                    raise denied("Run is not eligible to prepare activation")
                old = json.loads(row["artifact_binding"])
                if old.get("evidence_bundle_sha256") != outcome.candidate.evidence_bundle.bundle_sha256:
                    raise denied("Candidate evidence does not belong to this incident")
                if str(outcome.candidate.evidence_bundle.incident_id) != row["incident_id"]:
                    raise denied("Incident identity differs")
                binding = outcome.report.artifact_binding.model_dump(mode="json")
                binding.update(evidence_bundle_sha256=old["evidence_bundle_sha256"],
                    verification_report_sha256=proof_hash, verification_directory=str(payload.verification_directory),
                    selection=selection.model_dump(mode="json"))
                if row["state"] == "AWAITING_APPROVAL":
                    # An expired target may be reissued only for exactly the same verified artifacts.
                    if old != binding:
                        raise denied("Approval renewal requires the same verified binding")
                    previous = con.execute(
                        "SELECT expires_at,consumed_at FROM approvals WHERE run_id=? AND action='ACTIVATE' AND expected_revision=?",
                        (row["run_id"], row["state_revision"]),
                    ).fetchone()
                    if previous is None or previous[1] is not None or datetime.fromisoformat(previous[0]) > datetime.now(UTC):
                        raise denied("An approval target is already active or consumed")
                    con.execute("UPDATE recovery_runs SET state_revision=state_revision+1 WHERE run_id=?", (row["run_id"],))
                    row = self._run(con, payload.run_id)
                else:
                    con.execute("UPDATE recovery_runs SET artifact_binding=? WHERE run_id=?", (json.dumps(binding, sort_keys=True), row["run_id"]))
                    for target, guards in (("SPEC_READY", {"spec_valid":True}), ("TESTS_READY", {"test_plan_valid":True}),
                        ("GENERATED", {"manifest_valid":True}), ("VERIFYING", {"manifest_valid":True}),
                        ("VERIFIED", {"verification_passed":True,"bindings_match":True}),
                        ("AWAITING_APPROVAL", {"verification_passed":True})):
                        row = self._step(con, row, target, **guards)
                approval_id = uuid4()
                expires = datetime.now(UTC) + timedelta(minutes=5)
                con.execute("INSERT INTO approvals(approval_id,run_id,action,binding,epoch,expected_revision,operator_id,verification_report_sha256,expires_at) VALUES (?,?, 'ACTIVATE',?,?,?,?,?,?)",
                    (str(approval_id), row["run_id"], json.dumps(binding,sort_keys=True), row["epoch"], row["state_revision"],
                     "local-operator", proof_hash, expires.isoformat()))
                self.store._audit(con, "activation_target_issued", {"approval_id":str(approval_id),"report_sha256":proof_hash}, run_id=row["run_id"])
                con.commit()
                return {"run_id":row["run_id"],"approval_id":str(approval_id),"expected_revision":row["state_revision"],"expires_at":expires.isoformat()}

    def _verify_binding(self, binding: dict[str, object]) -> VerificationOutcome:
        selection = VerifyRequest.model_validate_json(json.dumps(binding["selection"]))
        outcome = self._outcome(selection, UUID(str(binding["verification_directory"])))
        if hashlib.sha256(_read_file(outcome.report_path,65536)).hexdigest() != binding["verification_report_sha256"]:
            raise denied("Verification report changed")
        if any(binding.get(k) != v for k,v in outcome.report.artifact_binding.model_dump(mode="json").items()):
            raise denied("Verification binding changed")
        return outcome

    def activate(self, payload: ApproveRecovery) -> dict[str, object]:
        """Authenticated operator consumes a specific target and atomically opens fallback."""
        with self.operation_lock, self.store._transition_lock, self.store._condition, self.store._connect() as con:
            self.store._require_started()
            con.execute("BEGIN IMMEDIATE")
            row = self._run(con, payload.run_id, payload.expected_revision)
            self.store._require_closed_drained(con, self.store._active)
            self._fenced(row["epoch"])
            approval = con.execute("SELECT * FROM approvals WHERE approval_id=? AND run_id=? AND action='ACTIVATE'", (str(payload.approval_id),row["run_id"])).fetchone()
            now = datetime.now(UTC)
            if (approval is None or approval["consumed_at"] is not None or approval["epoch"] != row["epoch"]
                or approval["expected_revision"] != row["state_revision"] or datetime.fromisoformat(approval["expires_at"]) <= now
                or approval["binding"] != row["artifact_binding"]):
                raise denied("Approval is stale, consumed, expired or mismatched")
            binding = json.loads(row["artifact_binding"])
            self._verify_binding(binding)
            if (datetime.fromisoformat(approval["expires_at"]) <= datetime.now(UTC)
                or approval["verification_report_sha256"] != binding["verification_report_sha256"]):
                raise denied("Approval expired during verification or report binding changed")
            self._fenced(row["epoch"])
            lease_end = datetime.now(UTC)+timedelta(minutes=15)
            binding.update(activation_approval_id=str(payload.approval_id), serving_expires_at=lease_end.isoformat())
            con.execute("UPDATE approvals SET consumed_at=? WHERE approval_id=?", (_utcnow(),str(payload.approval_id)))
            row = self._step(con, row,"FALLBACK_ACTIVE",gateway_closed=True,primary_fenced=True,drained=True,
                activation_approved=True,bindings_match=True,verification_passed=True,probe_passed=True)
            con.execute("UPDATE recovery_runs SET artifact_binding=? WHERE run_id=?", (json.dumps(binding,sort_keys=True),row["run_id"]))
            con.execute("UPDATE admission SET writer_mode='FALLBACK',active_run_id=?,revision=revision+1,updated_at=? WHERE singleton=1",(row["run_id"],_utcnow()))
            self.store._audit(con,"fallback_activated",{"approval_id":str(payload.approval_id),"expires_at":lease_end.isoformat()},run_id=row["run_id"])
            con.commit()
            return {"state":"FALLBACK_ACTIVE","run_id":row["run_id"],"serving_expires_at":lease_end.isoformat()}

    def _active(self) -> tuple[ServingContext, dict[str, object]]:
        with self.store._condition, self.store._connect() as con:
            self.store._require_started()
            a = self._admission(con)
            if a["writer_mode"] != "FALLBACK" or a["active_run_id"] is None:
                raise denied("Fallback is not active")
            row = self._run(con, UUID(a["active_run_id"]))
            binding = json.loads(row["artifact_binding"])
            if row["state"] != "FALLBACK_ACTIVE" or row["epoch"] != a["epoch"] or datetime.fromisoformat(str(binding["serving_expires_at"])) <= datetime.now(UTC):
                raise denied("Fallback lease is not active")
            approval = con.execute("SELECT consumed_at FROM approvals WHERE approval_id=? AND run_id=? AND action='ACTIVATE'",(binding["activation_approval_id"],row["run_id"])).fetchone()
            if not approval or approval[0] is None:
                raise denied("Activation approval missing")
            return ServingContext(UUID(row["run_id"]),UUID(row["incident_id"]),row["epoch"],str(binding["candidate_sha256"]),datetime.fromisoformat(str(binding["serving_expires_at"]))),binding

    def catalog(self) -> CatalogSnapshot:
        with self.operation_lock:
            context, binding = self._active()
            self._fenced(context.epoch)
            return self._verify_binding(binding).candidate.catalog

    def submit(self, order: CanonicalOrderRequest, key: UUID) -> tuple[StoredOrder, bool]:
        with self.operation_lock:
            context, binding = self._active()
            self._fenced(context.epoch)
            outcome = self._verify_binding(binding)
            selection = VerifyRequest.model_validate_json(json.dumps(binding["selection"]))
            expiry = datetime.fromisoformat(str(binding["serving_expires_at"]))
            serving = ServeRequest(run_id=selection.run_id, job_id=selection.job_id,candidate_id=selection.candidate_id,
                candidate_sha256=selection.candidate_sha256, approval_id=UUID(str(binding["activation_approval_id"])),
                expires_at=expiry,purpose="SERVE")
            runtime = load_readiness(self.readiness_path,self.cli)
            def load() -> RegisteredCandidate:
                if self._active() != (context,binding):
                    raise RunnerError("SERVING_LEASE_CHANGED")
                self._fenced(context.epoch)
                return self.registry.lookup(selection,now=outcome.report.started_at)
            if order.catalog_version != outcome.candidate.catalog.catalog_version:
                raise GatewayError("CATALOG_VERSION_CONFLICT", 409, "Order uses a different catalog")
            worker = WorkerRequest(schema_version="1.0",request_id=uuid4(),candidate_id=selection.candidate_id,
                operation="validate_order",method="POST",page_id=None,order=order,catalog=outcome.candidate.catalog,
                spec_sha256=outcome.report.artifact_binding.spec_sha256)
            broker = DockerBroker(self.cli,self.registry,runtime.image)
            executed = broker.execute_serving(serving,worker,load)
            response = executed.response
            if executed.error_code or not executed.cleanup_complete or response is None:
                raise GatewayError("FALLBACK_VALIDATOR_FAILED",503,"Isolated validator failed",True)
            if response.outcome != "ok" or response.accepted is not True:
                raise GatewayError("BUSINESS_RULE_VIOLATION",422,"Generated validator rejected the order")
            if self._active() != (context,binding):
                raise denied("Serving lease changed before commit")
            self._fenced(context.epoch)
            try:
                return commit_order(self.store,context,order,key,outcome.candidate.catalog)
            except OrderValidationError as exc:
                raise GatewayError(exc.code,exc.status_code,exc.message) from exc

    def lookup(self, order_ref: UUID, key: UUID) -> StoredOrder | None:
        with self.store._condition,self.store._connect() as con:
            self.store._require_started()
            row = con.execute("SELECT payload_json FROM fallback_orders WHERE order_ref=? AND idempotency_key=?",(str(order_ref),str(key))).fetchone()
            if row is None:
                return None
            result = StoredOrder.model_validate_json(row[0])
            verify_stored_order(result)
            if (result.order_ref,result.idempotency_key)!=(order_ref,key):
                raise denied("Stored order identity differs")
            return result

    def sync(self,payload: SyncRecovery,primary_ready: bool) -> dict[str,object]:
        """Close fallback, freeze all events, import via restricted local PostgreSQL role.

        Original writer remains closed pending a separate failback decision.
        """
        if self.importer is None or not primary_ready:
            raise denied("Sync importer or recovered primary is unavailable")
        with self.operation_lock:
            with self.store._transition_lock,self.store._condition,self.store._connect() as con:
                self.store._require_started()
                con.execute("BEGIN IMMEDIATE")
                row=self._run(con,payload.run_id,payload.expected_revision)
                self._fenced(row["epoch"])
                a=self._admission(con)
                if a["active_run_id"] != row["run_id"]:
                    raise denied("Active run differs")
                if row["state"] == "FALLBACK_ACTIVE":
                    if not con.execute("SELECT 1 FROM audit_events WHERE run_id=? AND type='stage' AND actor='control_plane' AND json_extract(payload_json,'$.stage')='primary_readiness_stable' LIMIT 1", (row["run_id"],)).fetchone():
                        raise denied("Primary recovery has not been confirmed by the monitor")
                    row=self._step(con,row,"PRIMARY_RECOVERED",primary_stable=True,primary_fenced=True)
                    con.execute("UPDATE admission SET writer_mode='NONE',revision=revision+1,updated_at=? WHERE singleton=1",(_utcnow(),))
                    row=self._step(con,row,"DRAINING",prepare_requested=True,gateway_closed=True)
                    self.store._require_closed_drained(con,self.store._active)
                    events=_events(con,payload.run_id)
                    hwm=max((e.source_local_seq for e in events),default=0)
                    digest=snapshot_digest(events)
                    con.execute("UPDATE recovery_runs SET frozen_hwm=?,frozen_digest=? WHERE run_id=?",(hwm,digest,row["run_id"]))
                    row=self._step(con,row,"SYNCING",gateway_closed=True,primary_fenced=True,drained=True,snapshot_frozen=True)
                elif row["state"] in {"SYNCING","SYNC_FAILED"}:
                    self.store._require_closed_drained(con,self.store._active)
                    events=_events(con,payload.run_id)
                    hwm=row["frozen_hwm"]
                    digest=row["frozen_digest"]
                    if hwm != max((e.source_local_seq for e in events),default=0) or digest!=snapshot_digest(events):
                        raise denied("Frozen snapshot changed")
                    if row["state"]=="SYNC_FAILED":
                        row=self._step(con,row,"SYNCING",gateway_closed=True,primary_fenced=True,snapshot_frozen=True,retry_requested=True,same_frozen_artifacts=True)
                else:
                    raise denied("Run is not eligible for sync")
                epoch=row["epoch"]
                incident=UUID(row["incident_id"])
                con.commit()
            try:
                events=frozen_events(self.store,payload.run_id)
                if snapshot_digest(events)!=digest:
                    raise denied("Frozen outbox does not match its digest")
                deadline = time.monotonic() + 60
                self.importer.register(payload.run_id,incident,epoch,hwm,digest,events)
                for event in events:
                    if time.monotonic() >= deadline:
                        raise denied("Sync deadline reached; retry the same frozen events")
                    self._fenced(epoch)
                    receipt=self.importer.import_event(payload.run_id,incident,epoch,event)
                    record_receipt(self.store,payload.run_id,receipt)
                target_receipts = self.importer.verify_exact(payload.run_id,incident,epoch,events)
                with self.store._transition_lock,self.store._condition,self.store._connect() as con:
                    con.execute("BEGIN IMMEDIATE")
                    row=self._run(con,payload.run_id)
                    self.store._require_closed_drained(con,self.store._active)
                    self._fenced(epoch)
                    if snapshot_digest(_events(con,payload.run_id))!=digest:
                        raise denied("Source changed after import")
                    if con.execute("SELECT 1 FROM outbox o JOIN fallback_orders f ON f.local_seq=o.source_local_seq WHERE f.run_id=? AND o.synced_at IS NULL",(row["run_id"],)).fetchone():
                        raise denied("Missing durable receipt")
                    local_receipts = {UUID(r[0]):(UUID(r[1]),UUID(r[2])) for r in con.execute("SELECT o.event_id,o.receipt_id,o.primary_order_ref FROM outbox o JOIN fallback_orders f ON f.local_seq=o.source_local_seq WHERE f.run_id=?",(row["run_id"],))}
                    if local_receipts != target_receipts:
                        raise denied("Source and destination receipt identities differ")
                    unknown=con.execute("SELECT 1 FROM inflight_primary WHERE outcome IN ('PENDING','UNKNOWN_COMMIT') LIMIT 1").fetchone()
                    if unknown:
                        raise denied("Primary intents remain unresolved; original writer stays closed")
                    row=self._step(con,row,"RECONCILED",gateway_closed=True,sync_exact=True,unknown_intents_resolved=True,snapshot_frozen=True)
                    row=self._step(con,row,"AWAITING_FAILBACK_APPROVAL",gateway_closed=True,sync_exact=True)
                    con.commit()
                return {"state":row["state"],"orders":len(events),"frozen_digest":digest,"primary_writer":"NONE"}
            except Exception:
                with self.store._transition_lock,self.store._condition,self.store._connect() as con:
                    con.execute("BEGIN IMMEDIATE")
                    row=self._run(con,payload.run_id)
                    if row["state"]=="SYNCING":
                        self._step(con,row,"SYNC_FAILED",gateway_closed=True)
                    con.commit()
                raise


def order_response(order: StoredOrder,replayed: bool) -> OrderResponse:
    return OrderResponse(order_ref=order.order_ref,idempotency_key=order.idempotency_key,request_digest=order.request_digest,
        total_amount_krw=order.total_amount_krw,status="accepted",replayed=replayed)
