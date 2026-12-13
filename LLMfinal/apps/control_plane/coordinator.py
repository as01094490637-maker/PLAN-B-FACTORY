"""Close admission, fence the primary, freeze evidence, then stop at CONTEXT_READY."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol
from uuid import UUID, uuid4

from packages.contracts.common import Actor
from packages.contracts.models import (
    AppendEventPayload,
    CreateRunPayload,
    EventEnvelope,
    FailureEventPayload,
    IncidentSignal,
    StageEventPayload,
    TransitionPayload,
    WorkflowCommand,
)
from packages.contracts.state import RecoveryState

from .evidence import EvidenceCollector, EvidenceValidationError
from .fence import FenceError, FenceSnapshot


class Fencer(Protocol):
    def close(self, expected_epoch: int, next_epoch: int) -> FenceSnapshot: ...


class CoordinatorGateway(Protocol):
    def active_run(self) -> dict[str, object] | None: ...
    def admission(self) -> dict[str, object]: ...
    def close(self, revision: int, epoch: int) -> dict[str, object]: ...
    def command(self, command: WorkflowCommand) -> dict[str, object]: ...


class RecoveryCoordinator:
    def __init__(
        self, gateway: CoordinatorGateway, fencer: Fencer, source_root: Path, registry_root: Path
    ) -> None:
        self.gateway, self.fencer = gateway, fencer
        self.source_root, self.registry_root = source_root, registry_root
        self.boot_id = uuid4()

    def _event(
        self, run: dict[str, object], payload: StageEventPayload | FailureEventPayload
    ) -> None:
        run_id, incident_id = UUID(str(run["run_id"])), UUID(str(run["incident_id"]))
        # Input observation metadata has no audit authority; gateway assigns its own fields.
        event = EventEnvelope(
            schema_version="1.0",
            event_id=uuid4(),
            run_id=run_id,
            incident_id=incident_id,
            event_type=payload.kind,
            actor=Actor.CONTROL_PLANE,
            timestamp=datetime.now(UTC),
            boot_id=self.boot_id,
            monotonic_ns=time.monotonic_ns(),
            sequence=1,
            payload=payload,
            prev_hash="0" * 64,
            event_hash="0" * 64,
        )
        self.gateway.command(
            WorkflowCommand(
                command_id=uuid4(),
                expected_revision=int(str(run["state_revision"])),
                run_id=run_id,
                kind="append_event",
                payload=AppendEventPayload(event=event),
            )
        )

    def stage(self, run: dict[str, object], name: str) -> None:
        payload = StageEventPayload.model_validate_json(
            json.dumps(
                {
                    "kind": "stage",
                    "stage": name,
                    "job_id": None,
                    "candidate_id": None,
                    "model_call_id": None,
                    "duration_ms": None,
                }
            )
        )
        self._event(run, payload)

    def startup(self) -> None:
        admission = self.gateway.admission()
        self.gateway.close(int(str(admission["revision"])), int(str(admission["epoch"])))
        run = self.gateway.active_run()
        if run is not None and run["state"] not in {"RECOVERY_REQUIRED", "CLOSED", "ABORTED"}:
            self.gateway.command(
                WorkflowCommand(
                    command_id=uuid4(),
                    expected_revision=int(str(run["state_revision"])),
                    run_id=UUID(str(run["run_id"])),
                    kind="transition",
                    payload=TransitionPayload(
                        current=RecoveryState(str(run["state"])),
                        target=RecoveryState.RECOVERY_REQUIRED,
                        reason="Control process restarted; inspect unfinished effects",
                        observed_effect_sha256="0" * 64,
                    ),
                )
            )

    def handle_incident(self, signal: IncidentSignal) -> dict[str, object]:
        if not signal.confirmed:
            raise ValueError("Only confirmed incidents can start recovery")
        existing = self.gateway.active_run()
        if existing is not None and not (
            existing.get("incident_id") == str(signal.incident_id)
            and existing.get("state") == "INCIDENT_CONFIRMED"
        ):
            return existing
        if existing is None:
            admission = self.gateway.admission()
            previous_epoch = int(str(admission["epoch"]))
            next_epoch = previous_epoch + 1
            self.gateway.close(int(str(admission["revision"])), next_epoch)
            run = self.gateway.command(
                WorkflowCommand(
                    command_id=uuid4(),
                    expected_revision=0,
                    run_id=None,
                    kind="create_run",
                    payload=CreateRunPayload(incident=signal, epoch=next_epoch),
                )
            )
        else:
            run = existing
            next_epoch = int(str(run["epoch"]))
            previous_epoch = next_epoch - 1
        try:
            ack = self.fencer.close(previous_epoch, next_epoch)
            if (ack.mode, ack.epoch) != ("NONE", next_epoch):
                raise FenceError("Fence acknowledgement is inconsistent")
            self.stage(run, "primary_fence_closed")
            bundle = EvidenceCollector().collect(
                self.source_root,
                signal.incident_id,
                UUID(str(run["run_id"])),
                self.registry_root,
                datetime.now(UTC),
            )
            self.stage(run, "evidence_ready")
            run = self.gateway.command(
                WorkflowCommand(
                    command_id=uuid4(),
                    expected_revision=int(str(run["state_revision"])),
                    run_id=UUID(str(run["run_id"])),
                    kind="transition",
                    payload=TransitionPayload(
                        current=RecoveryState.INCIDENT_CONFIRMED,
                        target=RecoveryState.CONTEXT_READY,
                        reason="Primary fenced and immutable evidence verified",
                        observed_effect_sha256=bundle.bundle_sha256,
                    ),
                )
            )
            return run
        except (FenceError, EvidenceValidationError) as exc:
            code = getattr(exc, "code", "RECOVERY_BLOCKED")
            self._event(
                run,
                FailureEventPayload(
                    kind="failure",
                    code=code,
                    reason="Recovery preparation blocked; admission remains closed",
                    retryable=True,
                ),
            )
            return self.gateway.command(
                WorkflowCommand(
                    command_id=uuid4(),
                    expected_revision=int(str(run["state_revision"])),
                    run_id=UUID(str(run["run_id"])),
                    kind="transition",
                    payload=TransitionPayload(
                        current=RecoveryState.INCIDENT_CONFIRMED,
                        target=RecoveryState.RECOVERY_REQUIRED,
                        reason="Recovery preparation requires manual inspection",
                        observed_effect_sha256="0" * 64,
                    ),
                )
            )
