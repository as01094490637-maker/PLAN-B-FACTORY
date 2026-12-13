"""Model/evidence boundaries, independent contexts, and strict source-only DTO validation."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from apps.control_plane.evidence import EvidenceCollector
from apps.control_plane.generation.prompts import build_request
from apps.control_plane.generation.types import GenerationError
from apps.control_plane.generation.validation import (
    FrozenContext,
    load_context,
    parse_role_output,
    validate_generated,
    validate_spec,
)
from packages.contracts.common import contract_digest
from packages.contracts.models import GENERATED_PATHS, GenerationOutput, RecoverySpec

pytestmark = pytest.mark.phase4
ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 16, 12, tzinfo=UTC)


@pytest.fixture
def context(tmp_path: Path) -> FrozenContext:
    run, incident = uuid4(), uuid4()
    bundle = EvidenceCollector().collect(
        ROOT / "evidence/dev_a", incident, run, tmp_path / "registry", NOW
    )
    return load_context(
        tmp_path / "registry", run, bundle.bundle_sha256, now=NOW, incident_id=incident
    )


def spec_data(context: FrozenContext) -> dict[str, Any]:
    service = next(a for a in context.bundle.artifacts if a.kind == "service_spec")

    def ref(line: int, quote: str) -> dict[str, Any]:
        return {
            "artifact_id": str(service.artifact_id),
            "locator": f"lines:{line}-{line}",
            "quote": quote,
        }

    line2 = ref(2, "Demo food ordering. Catalog, cart, submit, confirmation.")
    line3 = ref(3, "Pickup time is required. Minimum order total is 5000 KRW.")
    return {
        "schema_version": "1.0",
        "run_id": str(context.run_id),
        "domain": "food_ordering",
        "catalog_version": context.catalog.catalog_version,
        "evidence_bundle_sha256": context.bundle.bundle_sha256,
        "features": [
            {"feature_id": x, "evidence_refs": [line2]}
            for x in ["catalog_view", "cart", "order_submit", "order_confirmation"]
        ],
        "order_fields": [
            {
                "name": "pickup_time",
                "value_type": "local_time",
                "required": True,
                "enum_values": None,
                "max_length": None,
                "evidence_refs": [line3],
            }
        ],
        "business_rules": [
            {
                "rule_id": "pickup_required",
                "kind": "required_field",
                "target_field": "pickup_time",
                "parameters": {
                    "min_total_krw": None,
                    "max_per_item": None,
                    "time_start": None,
                    "time_end": None,
                },
                "statement": "Pickup required",
                "evidence_refs": [line3],
            },
            {
                "rule_id": "minimum",
                "kind": "min_total",
                "target_field": None,
                "parameters": {
                    "min_total_krw": 5000,
                    "max_per_item": None,
                    "time_start": None,
                    "time_end": None,
                },
                "statement": "Minimum 5000",
                "evidence_refs": [line3],
            },
        ],
        "source_evidence_ids": [str(service.artifact_id)],
        "unknowns": [],
    }


def test_spec_quotes_resolve_against_frozen_bytes(context: FrozenContext) -> None:
    validate_spec(parse_role_output(json.dumps(spec_data(context)), RecoverySpec), context)


@pytest.mark.parametrize(
    "change,code",
    [
        ("run", "INVALID_SPEC_BINDING"),
        ("bundle", "INVALID_SPEC_BINDING"),
        ("quote", "EVIDENCE_QUOTE_MISMATCH"),
        ("line", "EVIDENCE_LOCATOR_RANGE"),
        ("blocking", "BLOCKING_UNKNOWN"),
        ("feature", "MISSING_CORE_FEATURE"),
        ("type", "UNSUPPORTED_FIELD_TYPE"),
        ("required", "REQUIRED_RULE_MISMATCH"),
        ("conflict", "CONFLICTING_RULES"),
    ],
)
def test_bad_spec_stops_before_next_role(context: FrozenContext, change: str, code: str) -> None:
    raw = spec_data(context)
    match change:
        case "run":
            raw["run_id"] = str(uuid4())
        case "bundle":
            raw["evidence_bundle_sha256"] = "a" * 64
        case "quote":
            raw["features"][0]["evidence_refs"][0]["quote"] = "forged quote"
        case "line":
            raw["features"][0]["evidence_refs"][0]["locator"] = "lines:999-999"
        case "blocking":
            raw["unknowns"] = [
                {
                    "subject": "payment",
                    "reason": "Unsupported essential payment",
                    "severity": "blocking",
                    "evidence_refs": [],
                }
            ]
        case "feature":
            raw["features"].pop()
        case "type":
            raw["order_fields"][0]["value_type"] = "string"
        case "required":
            raw["order_fields"][0]["required"] = False
        case "conflict":
            duplicate = json.loads(json.dumps(raw["business_rules"][1]))
            duplicate["rule_id"] = "conflicting_minimum"
            duplicate["parameters"]["min_total_krw"] = 9000
            raw["business_rules"].append(duplicate)
    with pytest.raises(GenerationError, match=code):
        validate_spec(parse_role_output(json.dumps(raw), RecoverySpec), context)


def test_json_pointer_and_exact_quote(context: FrozenContext) -> None:
    raw = spec_data(context)
    catalog = next(a for a in context.bundle.artifacts if a.kind == "catalog")
    raw["source_evidence_ids"].append(str(catalog.artifact_id))
    raw["features"][0]["evidence_refs"] = [
        {"artifact_id": str(catalog.artifact_id), "locator": "/currency", "quote": "KRW"}
    ]
    validate_spec(parse_role_output(json.dumps(raw), RecoverySpec), context)
    raw["features"][0]["evidence_refs"][0]["locator"] = "/missing"
    with pytest.raises(GenerationError, match="EVIDENCE_LOCATOR_RANGE"):
        validate_spec(parse_role_output(json.dumps(raw), RecoverySpec), context)


@pytest.mark.parametrize(
    "text,code",
    [
        ('{"a":1,"a":2}', "DUPLICATE_JSON_KEY"),
        ('{"a":NaN}', "NONFINITE_JSON"),
        ("[]", "INVALID_OUTPUT_SCHEMA"),
        ("not JSON", "INVALID_OUTPUT_SCHEMA"),
    ],
)
def test_strict_json_parser(text: str, code: str) -> None:
    with pytest.raises(GenerationError, match=code):
        parse_role_output(text, RecoverySpec)


def test_stateless_contexts_share_only_spec_and_catalog(context: FrozenContext) -> None:
    spec = parse_role_output(json.dumps(spec_data(context)), RecoverySpec)
    planner = build_request("planner", context, model="offline-model")
    author = build_request("test_author", context, spec, model="offline-model")
    generator = build_request("generator", context, spec, model="offline-model")
    assert "untrusted_evidence" in json.loads(planner.input_json)
    assert "untrusted_evidence" not in json.loads(author.input_json)
    assert "untrusted_evidence" not in json.loads(generator.input_json)
    assert (
        author.input_artifact_hashes
        == generator.input_artifact_hashes
        == [contract_digest(spec), context.catalog.sha256]
    )
    assert "TestPlan" not in json.dumps(generator.response_schema)
    assert not any(
        key in json.loads(generator.input_json)
        for key in ["test_plan", "test_plan_sha256", "oracle"]
    )
    assert len({r.request_sha256 for r in [planner, author, generator]}) == 3
    with pytest.raises(GenerationError, match="INVALID_FEEDBACK_CODE"):
        build_request(
            "generator", context, spec, feedback_code="leak hidden case", model="offline-model"
        )


def test_source_tamper_and_staleness_are_rechecked(context: FrozenContext, tmp_path: Path) -> None:
    registry = tmp_path / "registry"
    with pytest.raises(GenerationError, match="INVALID_REGISTERED_EVIDENCE"):
        load_context(
            registry, context.run_id, context.bundle.bundle_sha256, now=NOW + timedelta(days=2)
        )
    (registry / str(context.run_id) / "service.md").write_text("changed", encoding="utf-8")
    with pytest.raises(GenerationError, match="INVALID_REGISTERED_EVIDENCE"):
        load_context(registry, context.run_id, context.bundle.bundle_sha256, now=NOW)


@pytest.mark.parametrize("change", ["binding", "unresolved", "coverage", "empty"])
def test_generated_output_cannot_claim_wrong_spec_or_partial_implementation(
    context: FrozenContext, change: str
) -> None:
    spec = parse_role_output(json.dumps(spec_data(context)), RecoverySpec)
    requirements = [f.feature_id for f in spec.features] + [r.rule_id for r in spec.business_rules]
    raw: dict[str, Any] = {
        "schema_version": "1.0",
        "run_id": str(context.run_id),
        "recovery_spec_sha256": contract_digest(spec),
        "files": [
            {"path": p, "content_utf8": "synthetic inert test data"} for p in GENERATED_PATHS
        ],
        "implemented_requirement_ids": requirements,
        "unresolved_requirement_ids": [],
    }
    match change:
        case "binding":
            raw["recovery_spec_sha256"] = "b" * 64
        case "unresolved":
            raw["unresolved_requirement_ids"] = [raw["implemented_requirement_ids"].pop()]
        case "coverage":
            raw["implemented_requirement_ids"].pop()
        case "empty":
            raw["files"][0]["content_utf8"] = ""
    with pytest.raises(GenerationError):
        validate_generated(parse_role_output(json.dumps(raw), GenerationOutput), spec)
