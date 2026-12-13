"""Transition guards describe allowed workflow moves, without applying effects."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from packages.contracts.state import (
    RecoveryState,
    TransitionContext,
    TransitionError,
    validate_transition,
)

pytestmark = pytest.mark.phase1


def context(**changes: Any) -> TransitionContext:
    values: dict[str, Any] = {
        "expected_revision": 2,
        "actual_revision": 2,
        "expected_epoch": 1,
        "actual_epoch": 1,
        "gateway_closed": True,
        "primary_fenced": True,
        "drained": True,
        "evidence_valid": True,
        "spec_valid": True,
        "test_plan_valid": True,
        "manifest_valid": True,
        "verification_passed": True,
        "activation_approved": True,
        "bindings_match": True,
        "probe_passed": True,
        "primary_stable": True,
        "prepare_requested": True,
        "snapshot_frozen": True,
        "sync_exact": True,
        "unknown_intents_resolved": True,
        "failback_approved": True,
        "primary_open_observed": True,
        "retry_requested": True,
        "budget_remaining": True,
        "same_frozen_artifacts": True,
        "no_orders_committed": True,
    }
    values.update(changes)
    return TransitionContext(**values)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        ("INCIDENT_CONFIRMED", "CONTEXT_READY"),
        ("CONTEXT_READY", "SPEC_READY"),
        ("SPEC_READY", "TESTS_READY"),
        ("TESTS_READY", "GENERATED"),
        ("GENERATED", "VERIFYING"),
        ("VERIFYING", "VERIFIED"),
        ("VERIFYING", "REJECTED"),
        ("VERIFIED", "AWAITING_APPROVAL"),
        ("REJECTED", "GENERATED"),
        ("AWAITING_APPROVAL", "FALLBACK_ACTIVE"),
        ("FALLBACK_ACTIVE", "PRIMARY_RECOVERED"),
        ("PRIMARY_RECOVERED", "DRAINING"),
        ("DRAINING", "SYNCING"),
        ("SYNCING", "SYNC_FAILED"),
        ("SYNC_FAILED", "SYNCING"),
        ("SYNCING", "RECONCILED"),
        ("RECONCILED", "AWAITING_FAILBACK_APPROVAL"),
        ("AWAITING_FAILBACK_APPROVAL", "CLOSED"),
    ],
)
def test_documented_forward_and_retry_transitions(current: str, target: str) -> None:
    assert validate_transition(RecoveryState(current), RecoveryState(target), context()) is None


@pytest.mark.parametrize(
    ("current", "target"),
    [
        ("INCIDENT_CONFIRMED", "FALLBACK_ACTIVE"),
        ("TESTS_READY", "VERIFIED"),
        ("VERIFIED", "FALLBACK_ACTIVE"),
        ("SYNCING", "CLOSED"),
        ("CLOSED", "INCIDENT_CONFIRMED"),
        ("CLOSED", "RECOVERY_REQUIRED"),
        ("FALLBACK_ACTIVE", "ABORTED"),
    ],
)
def test_illegal_shortcuts_and_closed_run_mutation_are_rejected(current: str, target: str) -> None:
    with pytest.raises(TransitionError):
        validate_transition(RecoveryState(current), RecoveryState(target), context())


@pytest.mark.parametrize(
    ("current", "target", "missing_guard"),
    [
        ("INCIDENT_CONFIRMED", "CONTEXT_READY", "gateway_closed"),
        ("INCIDENT_CONFIRMED", "CONTEXT_READY", "primary_fenced"),
        ("INCIDENT_CONFIRMED", "CONTEXT_READY", "drained"),
        ("INCIDENT_CONFIRMED", "CONTEXT_READY", "evidence_valid"),
        ("CONTEXT_READY", "SPEC_READY", "spec_valid"),
        ("SPEC_READY", "TESTS_READY", "test_plan_valid"),
        ("TESTS_READY", "GENERATED", "manifest_valid"),
        ("VERIFYING", "VERIFIED", "verification_passed"),
        ("REJECTED", "GENERATED", "budget_remaining"),
        ("REJECTED", "GENERATED", "same_frozen_artifacts"),
        ("AWAITING_APPROVAL", "FALLBACK_ACTIVE", "activation_approved"),
        ("AWAITING_APPROVAL", "FALLBACK_ACTIVE", "bindings_match"),
        ("AWAITING_APPROVAL", "FALLBACK_ACTIVE", "probe_passed"),
        ("FALLBACK_ACTIVE", "PRIMARY_RECOVERED", "primary_stable"),
        ("FALLBACK_ACTIVE", "PRIMARY_RECOVERED", "primary_fenced"),
        ("PRIMARY_RECOVERED", "DRAINING", "prepare_requested"),
        ("DRAINING", "SYNCING", "gateway_closed"),
        ("DRAINING", "SYNCING", "drained"),
        ("DRAINING", "SYNCING", "snapshot_frozen"),
        ("SYNC_FAILED", "SYNCING", "retry_requested"),
        ("SYNC_FAILED", "SYNCING", "same_frozen_artifacts"),
        ("SYNCING", "RECONCILED", "sync_exact"),
        ("SYNCING", "RECONCILED", "unknown_intents_resolved"),
        ("AWAITING_FAILBACK_APPROVAL", "CLOSED", "failback_approved"),
        ("AWAITING_FAILBACK_APPROVAL", "CLOSED", "bindings_match"),
        ("AWAITING_FAILBACK_APPROVAL", "CLOSED", "primary_open_observed"),
    ],
)
def test_each_safety_guard_is_required_independently(
    current: str, target: str, missing_guard: str
) -> None:
    with pytest.raises(TransitionError):
        validate_transition(
            RecoveryState(current), RecoveryState(target), context(**{missing_guard: False})
        )


@pytest.mark.parametrize("field", ["actual_revision", "actual_epoch"])
def test_compare_and_swap_rejects_stale_revision_or_epoch(field: str) -> None:
    with pytest.raises(TransitionError):
        validate_transition(
            RecoveryState.INCIDENT_CONFIRMED,
            RecoveryState.CONTEXT_READY,
            context(**{field: 9}),
        )


def test_abort_requires_no_committed_orders() -> None:
    validate_transition(RecoveryState.REJECTED, RecoveryState.ABORTED, context())
    with pytest.raises(TransitionError):
        validate_transition(
            RecoveryState.REJECTED, RecoveryState.ABORTED, context(no_orders_committed=False)
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [("expected_revision", -1), ("actual_epoch", True), ("gateway_closed", "true")],
)
def test_guard_context_is_strict_and_nonnegative(field: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        context(**{field: value})


def test_context_rejects_unknown_operator_claims() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        context(force_activate=True)


@pytest.mark.parametrize("target", ["CONTEXT_READY", "SYNCING", "ABORTED"])
def test_restart_recovery_allows_explicit_safe_manual_routes(target: str) -> None:
    assert (
        validate_transition(RecoveryState.RECOVERY_REQUIRED, RecoveryState(target), context())
        is None
    )


@pytest.mark.parametrize(
    ("target", "missing_guard"),
    [
        ("CONTEXT_READY", "retry_requested"),
        ("CONTEXT_READY", "primary_fenced"),
        ("CONTEXT_READY", "no_orders_committed"),
        ("CONTEXT_READY", "evidence_valid"),
        ("SYNCING", "retry_requested"),
        ("SYNCING", "gateway_closed"),
        ("SYNCING", "drained"),
        ("SYNCING", "snapshot_frozen"),
        ("SYNCING", "primary_stable"),
        ("SYNCING", "same_frozen_artifacts"),
        ("ABORTED", "retry_requested"),
        ("ABORTED", "no_orders_committed"),
    ],
)
def test_restart_recovery_cannot_bypass_manual_intent_or_preserved_source_guards(
    target: str, missing_guard: str
) -> None:
    with pytest.raises(TransitionError):
        validate_transition(
            RecoveryState.RECOVERY_REQUIRED,
            RecoveryState(target),
            context(**{missing_guard: False}),
        )


@pytest.mark.parametrize("target", ["FALLBACK_ACTIVE", "CLOSED", "PRIMARY_RECOVERED"])
def test_restart_recovery_cannot_directly_reopen_customer_service(target: str) -> None:
    with pytest.raises(TransitionError):
        validate_transition(RecoveryState.RECOVERY_REQUIRED, RecoveryState(target), context())
