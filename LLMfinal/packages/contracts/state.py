"""Pure transition specification. Does not authorize actions or apply external effects."""

from __future__ import annotations

from enum import StrEnum

from .common import NonNegative, StrictModel


class RecoveryState(StrEnum):
    INCIDENT_CONFIRMED = "INCIDENT_CONFIRMED"
    CONTEXT_READY = "CONTEXT_READY"
    SPEC_READY = "SPEC_READY"
    TESTS_READY = "TESTS_READY"
    GENERATED = "GENERATED"
    VERIFYING = "VERIFYING"
    REJECTED = "REJECTED"
    VERIFIED = "VERIFIED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    FALLBACK_ACTIVE = "FALLBACK_ACTIVE"
    PRIMARY_RECOVERED = "PRIMARY_RECOVERED"
    DRAINING = "DRAINING"
    SYNCING = "SYNCING"
    SYNC_FAILED = "SYNC_FAILED"
    RECONCILED = "RECONCILED"
    AWAITING_FAILBACK_APPROVAL = "AWAITING_FAILBACK_APPROVAL"
    CLOSED = "CLOSED"
    ABORTED = "ABORTED"
    RECOVERY_REQUIRED = "RECOVERY_REQUIRED"


class TransitionContext(StrictModel):
    expected_revision: NonNegative
    actual_revision: NonNegative
    expected_epoch: NonNegative
    actual_epoch: NonNegative
    gateway_closed: bool
    primary_fenced: bool
    drained: bool
    evidence_valid: bool
    spec_valid: bool
    test_plan_valid: bool
    manifest_valid: bool
    verification_passed: bool
    activation_approved: bool
    bindings_match: bool
    probe_passed: bool
    primary_stable: bool
    prepare_requested: bool
    snapshot_frozen: bool
    sync_exact: bool
    unknown_intents_resolved: bool
    failback_approved: bool
    primary_open_observed: bool
    retry_requested: bool
    budget_remaining: bool
    same_frozen_artifacts: bool
    no_orders_committed: bool


class TransitionError(ValueError):
    """Illegal/stale transitions are never treated as successful operations."""


TRANSITIONS: dict[tuple[RecoveryState, RecoveryState], tuple[str, ...]] = {
    (RecoveryState.INCIDENT_CONFIRMED, RecoveryState.CONTEXT_READY): (
        "gateway_closed",
        "primary_fenced",
        "drained",
        "evidence_valid",
    ),
    (RecoveryState.CONTEXT_READY, RecoveryState.SPEC_READY): ("spec_valid",),
    (RecoveryState.SPEC_READY, RecoveryState.TESTS_READY): ("test_plan_valid",),
    (RecoveryState.TESTS_READY, RecoveryState.GENERATED): ("manifest_valid",),
    (RecoveryState.GENERATED, RecoveryState.VERIFYING): ("manifest_valid",),
    (RecoveryState.VERIFYING, RecoveryState.VERIFIED): ("verification_passed", "bindings_match"),
    (RecoveryState.VERIFYING, RecoveryState.REJECTED): (),
    (RecoveryState.VERIFIED, RecoveryState.AWAITING_APPROVAL): ("verification_passed",),
    (RecoveryState.REJECTED, RecoveryState.GENERATED): (
        "budget_remaining",
        "same_frozen_artifacts",
        "manifest_valid",
    ),
    (RecoveryState.AWAITING_APPROVAL, RecoveryState.FALLBACK_ACTIVE): (
        "gateway_closed",
        "primary_fenced",
        "drained",
        "activation_approved",
        "bindings_match",
        "verification_passed",
        "probe_passed",
    ),
    (RecoveryState.FALLBACK_ACTIVE, RecoveryState.PRIMARY_RECOVERED): (
        "primary_stable",
        "primary_fenced",
    ),
    (RecoveryState.PRIMARY_RECOVERED, RecoveryState.DRAINING): (
        "prepare_requested",
        "gateway_closed",
    ),
    (RecoveryState.DRAINING, RecoveryState.SYNCING): (
        "gateway_closed",
        "primary_fenced",
        "drained",
        "snapshot_frozen",
    ),
    (RecoveryState.SYNCING, RecoveryState.SYNC_FAILED): ("gateway_closed",),
    (RecoveryState.SYNC_FAILED, RecoveryState.SYNCING): (
        "gateway_closed",
        "primary_fenced",
        "snapshot_frozen",
        "retry_requested",
        "same_frozen_artifacts",
    ),
    (RecoveryState.SYNCING, RecoveryState.RECONCILED): (
        "gateway_closed",
        "sync_exact",
        "unknown_intents_resolved",
        "snapshot_frozen",
    ),
    (RecoveryState.RECONCILED, RecoveryState.AWAITING_FAILBACK_APPROVAL): (
        "gateway_closed",
        "sync_exact",
    ),
    (RecoveryState.AWAITING_FAILBACK_APPROVAL, RecoveryState.CLOSED): (
        "failback_approved",
        "bindings_match",
        "sync_exact",
        "unknown_intents_resolved",
        "primary_open_observed",
    ),
}
PRE_ACTIVATION = frozenset(
    {
        RecoveryState.INCIDENT_CONFIRMED,
        RecoveryState.CONTEXT_READY,
        RecoveryState.SPEC_READY,
        RecoveryState.TESTS_READY,
        RecoveryState.GENERATED,
        RecoveryState.VERIFYING,
        RecoveryState.REJECTED,
        RecoveryState.VERIFIED,
        RecoveryState.AWAITING_APPROVAL,
    }
)
for state in PRE_ACTIVATION:
    TRANSITIONS[(state, RecoveryState.ABORTED)] = ("gateway_closed", "no_orders_committed")
for state in RecoveryState:
    if state not in {RecoveryState.CLOSED, RecoveryState.ABORTED, RecoveryState.RECOVERY_REQUIRED}:
        TRANSITIONS[(state, RecoveryState.RECOVERY_REQUIRED)] = ("gateway_closed",)


TRANSITIONS[(RecoveryState.RECOVERY_REQUIRED, RecoveryState.CONTEXT_READY)] = (
    "gateway_closed",
    "primary_fenced",
    "drained",
    "evidence_valid",
    "no_orders_committed",
    "retry_requested",
)
TRANSITIONS[(RecoveryState.RECOVERY_REQUIRED, RecoveryState.SYNCING)] = (
    "gateway_closed",
    "primary_fenced",
    "drained",
    "snapshot_frozen",
    "primary_stable",
    "same_frozen_artifacts",
    "retry_requested",
)
TRANSITIONS[(RecoveryState.RECOVERY_REQUIRED, RecoveryState.ABORTED)] = (
    "gateway_closed",
    "no_orders_committed",
    "retry_requested",
)


def validate_transition(
    current: RecoveryState, target: RecoveryState, context: TransitionContext
) -> None:
    if (
        context.expected_revision != context.actual_revision
        or context.expected_epoch != context.actual_epoch
    ):
        raise TransitionError("stale state revision or epoch")
    guards = TRANSITIONS.get((current, target))
    if guards is None:
        raise TransitionError(f"illegal transition: {current} -> {target}")
    for guard in guards:
        if getattr(context, guard) is not True:
            raise TransitionError(f"transition requires verified observation: {guard}")
