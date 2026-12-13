"""The lifecycle ledger accepts closed facts, not arbitrary code or caller-defined fields."""

import json

import pytest
from pydantic import ValidationError

from packages.contracts.models import EventEnvelope

pytestmark = pytest.mark.phase1


def event() -> dict[str, object]:
    return {
        "schema_version": "1.0",
        "event_id": "00000000-0000-4000-8000-000000000001",
        "run_id": "00000000-0000-4000-8000-000000000002",
        "incident_id": None,
        "event_type": "stage",
        "actor": "control_plane",
        "timestamp": "2026-11-16T00:00:00Z",
        "boot_id": "00000000-0000-4000-8000-000000000003",
        "monotonic_ns": 100,
        "sequence": 1,
        "prev_hash": "0" * 64,
        "event_hash": "a" * 64,
        "payload": {
            "kind": "stage",
            "stage": "planner_started",
            "job_id": None,
            "candidate_id": None,
            "model_call_id": None,
            "duration_ms": None,
        },
    }


def test_required_lifecycle_fact_can_be_recorded_without_an_executable_payload() -> None:
    record = EventEnvelope.model_validate_json(json.dumps(event()))
    assert record.event_type == "stage"
    assert record.actor.value == "control_plane"


@pytest.mark.parametrize(
    "field,value", [("stage", "execute_shell"), ("shell_command", "id"), ("duration_ms", True)]
)
def test_unknown_lifecycle_action_fields_and_coercion_are_rejected(
    field: str, value: object
) -> None:
    payload = event()
    assert isinstance(payload["payload"], dict)
    payload["payload"][field] = value
    with pytest.raises(ValidationError):
        EventEnvelope.model_validate_json(json.dumps(payload))
