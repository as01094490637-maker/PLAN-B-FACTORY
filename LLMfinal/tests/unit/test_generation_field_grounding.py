"""Bounded P0 field grounding rejects false citations without correcting model output."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from apps.control_plane.evidence import EvidenceCollector
from apps.control_plane.generation.types import GenerationError
from apps.control_plane.generation.validation import (
    FrozenContext,
    _field_grounding,
    _validate_spec_lexical,
    load_context,
    validate_spec,
)
from packages.contracts.models import EvidenceRef, RecoverySpec

pytestmark = pytest.mark.phase4
ROOT = Path(__file__).resolve().parents[2]


def reference(quote: str) -> EvidenceRef:
    return EvidenceRef(artifact_id=uuid4(), locator="lines:1-1", quote=quote)


@pytest.mark.parametrize(
    ("name", "required", "quote"),
    [
        ("pickup_time", True, "Pickup time is required."),
        ("pickup_time", True, "PICKUP_TIME is required."),
        ("allergy_memo", False, "Allergy memo is optional. No table number."),
        ("table_number", True, "Table number is required. Maximum quantity is 4 per product."),
    ],
)
def test_supported_english_identity_and_matching_status(
    name: str, required: bool, quote: str
) -> None:
    _field_grounding(name, required, [reference(quote)])


@pytest.mark.parametrize(
    ("name", "required", "quote", "code"),
    [
        ("pickup_time", True, "Allergy memo is optional.", "FIELD_EVIDENCE_MISMATCH"),
        ("pickup_time", True, "xpickup_time is required.", "FIELD_EVIDENCE_MISMATCH"),
        ("pickup_time", True, "pickup_time_extra is required.", "FIELD_EVIDENCE_MISMATCH"),
        (
            "table_number",
            False,
            "Allergy memo is optional. No table number.",
            "FIELD_EXCLUDED_BY_EVIDENCE",
        ),
        (
            "pickup_time",
            False,
            "No pickup time, payment or contact data.",
            "FIELD_EXCLUDED_BY_EVIDENCE",
        ),
        ("allergy_memo", True, "Allergy memo is optional.", "FIELD_REQUIRED_EVIDENCE_MISMATCH"),
        ("pickup_time", False, "Pickup time is required.", "FIELD_REQUIRED_EVIDENCE_MISMATCH"),
    ],
)
def test_false_identity_exclusion_and_required_flags_are_rejected(
    name: str,
    required: bool,
    quote: str,
    code: str,
) -> None:
    with pytest.raises(GenerationError, match="^" + code + "$"):
        _field_grounding(name, required, [reference(quote)])


def test_every_own_reference_must_anchor_its_field() -> None:
    with pytest.raises(GenerationError, match="^FIELD_EVIDENCE_MISMATCH$"):
        _field_grounding(
            "pickup_time",
            True,
            [
                reference("Pickup time is required."),
                reference("Allergy memo is optional."),
            ],
        )


@pytest.fixture
def source(tmp_path: Path) -> tuple[FrozenContext, RecoverySpec]:
    now, run, incident = datetime(2026, 11, 16, 12, tzinfo=UTC), uuid4(), uuid4()
    registry = tmp_path / "registry"
    bundle = EvidenceCollector().collect(ROOT / "evidence/dev_a", incident, run, registry, now)
    context = load_context(registry, run, bundle.bundle_sha256, now=now, incident_id=incident)
    artifact = next(item for item in bundle.artifacts if item.kind == "service_spec")

    def ref(line: int) -> dict[str, Any]:
        return {
            "artifact_id": artifact.artifact_id,
            "locator": f"lines:{line}-{line}",
            "quote": context.content[artifact.relative_path].splitlines()[line - 1],
        }

    spec = RecoverySpec.model_validate(
        {
            "schema_version": "1.0",
            "run_id": run,
            "domain": "food_ordering",
            "catalog_version": context.catalog.catalog_version,
            "evidence_bundle_sha256": bundle.bundle_sha256,
            "features": [
                {"feature_id": name, "evidence_refs": [ref(2)]}
                for name in ("catalog_view", "cart", "order_submit", "order_confirmation")
            ],
            "order_fields": [
                {
                    "name": "pickup_time",
                    "value_type": "local_time",
                    "required": True,
                    "enum_values": None,
                    "max_length": None,
                    "evidence_refs": [ref(3)],
                }
            ],
            "business_rules": [
                {
                    "rule_id": "required_pickup",
                    "kind": "required_field",
                    "target_field": "pickup_time",
                    "parameters": {
                        "min_total_krw": None,
                        "max_per_item": None,
                        "time_start": None,
                        "time_end": None,
                    },
                    "statement": "Pickup time is required.",
                    "evidence_refs": [ref(3)],
                }
            ],
            "source_evidence_ids": [artifact.artifact_id],
            "unknowns": [],
        }
    )
    return context, spec


def test_current_policy_does_not_mutate_valid_inference(
    source: tuple[FrozenContext, RecoverySpec],
) -> None:
    context, spec = source
    before = spec.model_dump_json(), dict(context.content)
    validate_spec(spec, context)
    assert before == (spec.model_dump_json(), dict(context.content))


def test_lexically_real_but_unrelated_field_citation_is_not_accepted(
    source: tuple[FrozenContext, RecoverySpec],
) -> None:
    context, spec = source
    raw = deepcopy(spec.model_dump(mode="python"))
    field_ref = raw["order_fields"][0]["evidence_refs"][0]
    field_ref.update(locator="lines:4-4", quote=context.content["service.md"].splitlines()[3])
    invalid = RecoverySpec.model_validate(raw)
    _validate_spec_lexical(invalid, context)  # historical policy genuinely accepted this
    with pytest.raises(GenerationError, match="^FIELD_EVIDENCE_MISMATCH$"):
        validate_spec(invalid, context)
    assert invalid.model_dump(mode="python") == raw


def test_excluded_field_is_blocked_even_when_its_quote_exists(
    source: tuple[FrozenContext, RecoverySpec],
) -> None:
    context, spec = source
    raw = deepcopy(spec.model_dump(mode="python"))
    raw["order_fields"].append(
        {
            "name": "table_number",
            "value_type": "integer",
            "required": False,
            "enum_values": None,
            "max_length": None,
            "evidence_refs": [
                {
                    "artifact_id": spec.source_evidence_ids[0],
                    "locator": "lines:4-4",
                    "quote": context.content["service.md"].splitlines()[3],
                }
            ],
        }
    )
    invalid = RecoverySpec.model_validate(raw)
    with pytest.raises(GenerationError, match="^FIELD_EXCLUDED_BY_EVIDENCE$"):
        validate_spec(invalid, context)


def test_required_rule_own_reference_is_checked_too(
    source: tuple[FrozenContext, RecoverySpec],
) -> None:
    context, spec = source
    raw = deepcopy(spec.model_dump(mode="python"))
    raw["business_rules"][0]["evidence_refs"][0].update(
        locator="lines:4-4",
        quote=context.content["service.md"].splitlines()[3],
    )
    with pytest.raises(GenerationError, match="^FIELD_EVIDENCE_MISMATCH$"):
        validate_spec(RecoverySpec.model_validate(raw), context)
