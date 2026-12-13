"""Bounded lexical retrieval and candidate-bound decoding; no business-rule extraction."""

from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any
from uuid import uuid4

import pytest

from apps.control_plane.evidence import EvidenceCollector
from apps.control_plane.generation.prompts import PROMPT_VERSION, build_request
from apps.control_plane.generation.types import GenerationError
from apps.control_plane.generation.validation import (
    FrozenContext,
    _field_grounding,
    load_context,
)
from packages.contracts.models import EvidenceRef, RecoverySpec, TestPlan

pytestmark = pytest.mark.phase4
ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 16, 12, tzinfo=UTC)
FIELDS = ("pickup_time", "table_number", "allergy_memo")


@pytest.fixture(params=("dev_a", "dev_b"))
def context(tmp_path: Path, request: pytest.FixtureRequest) -> FrozenContext:
    run, incident, registry = uuid4(), uuid4(), tmp_path / "registry"
    bundle = EvidenceCollector().collect(
        ROOT / "evidence" / request.param, incident, run, registry, NOW
    )
    return load_context(registry, run, bundle.bundle_sha256, now=NOW, incident_id=incident)


def synthetic_text(context: FrozenContext, text: str, path: str = "service.md") -> FrozenContext:
    """In-memory retrieval boundary fixture; original registered context is unchanged."""
    content = dict(context.content)
    content[path] = text
    return replace(context, content=MappingProxyType(content))


def planner(context: FrozenContext) -> tuple[dict[str, Any], dict[str, Any]]:
    request = build_request("planner", context, model="offline-model")
    assert request.prompt_version == PROMPT_VERSION == "phase4-v9-grounded-refs"
    return json.loads(request.input_json), request.response_schema


def literal_refs(properties: dict[str, Any]) -> list[dict[str, str]]:
    items = properties["evidence_refs"]["items"]
    if "$ref" in items:
        assert items == {"$ref": "#/$defs/EvidenceRef"}
        return []
    result = []
    for alternative in items["anyOf"]:
        assert alternative["type"] == "object"
        assert set(alternative["required"]) == {"artifact_id", "locator", "quote"}
        assert alternative["additionalProperties"] is False
        result.append({name: node["enum"][0] for name, node in alternative["properties"].items()})
        assert alternative["properties"]["quote"]["maxLength"] == 240
    return result


def test_candidates_are_exact_existing_line_refs_and_preserve_source_hashes(
    context: FrozenContext,
) -> None:
    before = (
        context.bundle.model_dump_json(),
        context.catalog.model_dump_json(),
        dict(context.content),
    )
    payload, schema = planner(context)
    candidates = payload["field_evidence_candidates"]
    assert set(candidates) == set(FIELDS)
    by_id = {str(a.artifact_id): a for a in context.bundle.artifacts}
    for name, refs in candidates.items():
        assert len(refs) <= 10
        for raw in refs:
            ref = EvidenceRef.model_validate_json(json.dumps(raw))
            artifact = by_id[raw["artifact_id"]]
            start, end = map(int, ref.locator.removeprefix("lines:").split("-"))
            assert start == end
            assert ref.quote == context.content[artifact.relative_path].splitlines()[start - 1]
            assert name.replace("_", " ") in ref.quote.lower().replace("_", " ")
            assert (
                raw["artifact_id"]
                in schema["$defs"]["EvidenceRef"]["properties"]["artifact_id"]["enum"]
            )
    for artifact in context.bundle.artifacts:
        content = context.content[artifact.relative_path].encode("utf-8")
        assert hashlib.sha256(content).hexdigest() == artifact.sha256
        entry = next(
            e
            for e in payload["untrusted_evidence"]
            if e["artifact_id"] == str(artifact.artifact_id)
        )
        assert entry["content"].encode("utf-8") == content
    assert (
        context.bundle.model_dump_json(),
        context.catalog.model_dump_json(),
        dict(context.content),
    ) == before


def test_alias_retrieval_keeps_negative_optional_and_whitespace_without_interpreting(
    context: FrozenContext,
) -> None:
    text = "Header\r\n\r\n  Pickup Time is required.  \r\nNo table number.\r\nALLERGY_MEMO is optional.\r\nnotpickup_time table_numbered allergy_memos\r\n"
    payload, _ = planner(synthetic_text(context, text))
    candidates = payload["field_evidence_candidates"]
    assert [(r["locator"], r["quote"]) for r in candidates["pickup_time"]] == [
        ("lines:3-3", "  Pickup Time is required.  ")
    ]
    assert [(r["locator"], r["quote"]) for r in candidates["table_number"]] == [
        ("lines:4-4", "No table number.")
    ]
    assert [(r["locator"], r["quote"]) for r in candidates["allergy_memo"]] == [
        ("lines:5-5", "ALLERGY_MEMO is optional.")
    ]
    excluded = EvidenceRef.model_validate_json(json.dumps(candidates["table_number"][0]))
    with pytest.raises(GenerationError, match="^FIELD_EXCLUDED_BY_EVIDENCE$"):
        _field_grounding("table_number", True, [excluded])
    optional = EvidenceRef.model_validate_json(json.dumps(candidates["allergy_memo"][0]))
    with pytest.raises(GenerationError, match="^FIELD_REQUIRED_EVIDENCE_MISMATCH$"):
        _field_grounding("allergy_memo", True, [optional])


@pytest.mark.parametrize("path", ["service.md", "schema.sql", "catalog.json"])
def test_same_alias_algorithm_reads_each_text_artifact_kind(
    context: FrozenContext, path: str
) -> None:
    payload, _ = planner(synthetic_text(context, '"pickup_time" is a raw lexical mention.\n', path))
    artifact = next(a for a in context.bundle.artifacts if a.relative_path == path)
    assert {
        "artifact_id": str(artifact.artifact_id),
        "locator": "lines:1-1",
        "quote": '"pickup_time" is a raw lexical mention.',
    } in payload["field_evidence_candidates"]["pickup_time"]


def test_candidates_cap_at_ten_per_field_in_source_order(context: FrozenContext) -> None:
    text = "\n".join(f"pickup_time table_number allergy_memo mention {n}" for n in range(13))
    payload, _ = planner(synthetic_text(context, text))
    for refs in payload["field_evidence_candidates"].values():
        assert len(refs) == 10
        assert [r["locator"] for r in refs] == [f"lines:{n}-{n}" for n in range(1, 11)]
        assert [r["quote"] for r in refs] == text.splitlines()[:10]


@pytest.mark.parametrize("after_cap", [False, True])
def test_long_matching_quote_fails_without_truncation_even_after_retrieval_cap(
    context: FrozenContext,
    after_cap: bool,
) -> None:
    maximum = EvidenceRef.model_json_schema()["properties"]["quote"]["maxLength"]
    line = "pickup_time " + "x" * (maximum - len("pickup_time ") + 1)
    text = ("pickup_time\n" * 10 if after_cap else "") + line
    with pytest.raises(GenerationError, match="^FIELD_EVIDENCE_CANDIDATE_TOO_LONG$"):
        planner(synthetic_text(context, text))
    assert len(line) == maximum + 1


def test_maximum_length_quote_and_unrelated_long_lines_remain_exact(context: FrozenContext) -> None:
    maximum = EvidenceRef.model_json_schema()["properties"]["quote"]["maxLength"]
    line = "pickup_time " + "x" * (maximum - len("pickup_time "))
    payload, _ = planner(synthetic_text(context, line + "\n" + "z" * 1000))
    assert payload["field_evidence_candidates"]["pickup_time"][0]["quote"] == line


def test_order_fields_and_required_rules_bind_to_their_own_candidate_triples(
    context: FrozenContext,
) -> None:
    payload, schema = planner(context)
    candidates = payload["field_evidence_candidates"]
    fields = schema["$defs"]["OrderField"]["anyOf"]
    required_rules = [
        v
        for v in schema["$defs"]["BusinessRule"]["anyOf"]
        if v["properties"]["kind"]["enum"] == ["required_field"]
    ]
    assert len(fields) == len(required_rules) == 3
    for field in fields:
        properties = field["properties"]
        name = properties["name"]["enum"][0]
        assert literal_refs(properties) == candidates[name]
        assert properties["required"]["type"] == "boolean" and "enum" not in properties["required"]
    for required in required_rules:
        properties = required["properties"]
        name = properties["target_field"]["enum"][0]
        assert literal_refs(properties) == candidates[name]
        assert all(p["type"] == "null" for p in properties["parameters"]["properties"].values())
    for other in schema["$defs"]["BusinessRule"]["anyOf"]:
        if other["properties"]["kind"]["enum"] != ["required_field"]:
            assert other["properties"]["evidence_refs"]["items"] == {"$ref": "#/$defs/EvidenceRef"}


def test_literal_refs_reject_wrong_field_and_mixed_locator_quote(context: FrozenContext) -> None:
    text = "pickup_time first\npickup_time second\ntable_number third\nallergy_memo fourth\n"
    payload, schema = planner(synthetic_text(context, text))
    candidates = payload["field_evidence_candidates"]
    pickup = next(
        v
        for v in schema["$defs"]["OrderField"]["anyOf"]
        if v["properties"]["name"]["enum"] == ["pickup_time"]
    )
    allowed = literal_refs(pickup["properties"])
    assert candidates["pickup_time"][0] in allowed
    assert candidates["table_number"][0] not in allowed
    mixed = dict(candidates["pickup_time"][0], quote=candidates["pickup_time"][1]["quote"])
    assert mixed not in allowed
    prefixed = dict(
        candidates["pickup_time"][0], quote="1: " + candidates["pickup_time"][0]["quote"]
    )
    assert prefixed not in allowed


def test_empty_candidate_lists_preserve_generic_fallback_and_do_not_select_fields(
    context: FrozenContext,
) -> None:
    empty = replace(
        context, content=MappingProxyType({name: "No aliases here.\n" for name in context.content})
    )
    payload, schema = planner(empty)
    assert payload["field_evidence_candidates"] == {name: [] for name in FIELDS}
    assert "minItems" not in schema["properties"]["order_fields"]
    assert "minItems" not in schema["properties"]["business_rules"]
    for definition in ("OrderField", "BusinessRule"):
        for variant in schema["$defs"][definition]["anyOf"]:
            assert variant["properties"]["evidence_refs"]["items"] == {
                "$ref": "#/$defs/EvidenceRef"
            }


def test_candidate_payload_and_literal_schema_are_both_bound_into_request_hash(
    context: FrozenContext,
) -> None:
    before = RecoverySpec.model_json_schema()
    request = build_request("planner", context, model="offline-model")
    payload = json.loads(request.input_json)
    altered = deepcopy(payload)
    altered["field_evidence_candidates"]["pickup_time"][0]["quote"] += " changed"
    assert (
        request.model_copy(update={"input_json": json.dumps(altered)}).request_sha256
        != request.request_sha256
    )
    changed_schema = deepcopy(request.response_schema)
    field = next(
        v
        for v in changed_schema["$defs"]["OrderField"]["anyOf"]
        if v["properties"]["name"]["enum"] == ["pickup_time"]
    )
    field["properties"]["evidence_refs"]["items"]["anyOf"][0]["properties"]["quote"]["enum"][0] += (
        " changed"
    )
    assert (
        request.model_copy(update={"response_schema": changed_schema}).request_sha256
        != request.request_sha256
    )
    assert request.input_artifact_hashes == [context.bundle.bundle_sha256, context.catalog.sha256]
    assert RecoverySpec.model_json_schema() == before


def accepts_dynamic_value(node: dict[str, Any], value: Any) -> bool:
    """Evaluate the primitive nullable field constraints used by the decoder."""
    if "anyOf" in node:
        return any(accepts_dynamic_value(part, value) for part in node["anyOf"])
    if node["type"] == "null":
        return value is None
    if node["type"] == "string":
        return (
            isinstance(value, str)
            and len(value) <= node.get("maxLength", len(value))
            and ("pattern" not in node or re.search(node["pattern"], value) is not None)
        )
    assert node["type"] == "integer"
    return type(value) is int and node.get("minimum", value) <= value <= node.get("maximum", value)


@pytest.mark.parametrize("optional_enabled", [True, False])
def test_test_author_disabled_fields_are_null_only_and_required_fields_stay_nullable(
    context: FrozenContext,
    optional_enabled: bool,
) -> None:
    artifact = next(a for a in context.bundle.artifacts if a.kind == "service_spec")
    evidence = {
        "artifact_id": str(artifact.artifact_id),
        "locator": "lines:2-2",
        "quote": context.content[artifact.relative_path].splitlines()[1],
    }
    spec = RecoverySpec.model_validate_json(
        json.dumps(
            {
                "schema_version": "1.0",
                "run_id": str(context.run_id),
                "domain": "food_ordering",
                "catalog_version": context.catalog.catalog_version,
                "evidence_bundle_sha256": context.bundle.bundle_sha256,
                "features": [
                    {"feature_id": name, "evidence_refs": [evidence]}
                    for name in ("catalog_view", "cart", "order_submit", "order_confirmation")
                ],
                "order_fields": [
                    {
                        "name": "pickup_time",
                        "value_type": "local_time",
                        "required": True,
                        "enum_values": None,
                        "max_length": None,
                        "evidence_refs": [evidence],
                    }
                ]
                + (
                    [
                        {
                            "name": "allergy_memo",
                            "value_type": "string",
                            "required": False,
                            "enum_values": None,
                            "max_length": None,
                            "evidence_refs": [evidence],
                        }
                    ]
                    if optional_enabled
                    else []
                ),
                "business_rules": [],
                "source_evidence_ids": [str(artifact.artifact_id)],
                "unknowns": [],
            }
        )
    )
    request = build_request("test_author", context, spec, model="offline-model")
    properties = request.response_schema["$defs"]["OrderDynamicFields"]["properties"]
    original = TestPlan.model_json_schema()["$defs"]["OrderDynamicFields"]["properties"]
    assert properties["pickup_time"] == original["pickup_time"]
    assert accepts_dynamic_value(properties["pickup_time"], None)
    assert accepts_dynamic_value(properties["pickup_time"], "12:30")
    assert not accepts_dynamic_value(properties["pickup_time"], "24:00")
    disabled = [("table_number", 1)] + ([] if optional_enabled else [("allergy_memo", "synthetic")])
    for name, nonnull in disabled:
        assert properties[name] == {"type": "null"}
        assert accepts_dynamic_value(properties[name], None)
        assert not accepts_dynamic_value(properties[name], nonnull)
        assert accepts_dynamic_value(original[name], nonnull)
    if optional_enabled:
        assert properties["allergy_memo"] == original["allergy_memo"]
        assert accepts_dynamic_value(properties["allergy_memo"], None)
        assert accepts_dynamic_value(properties["allergy_memo"], "synthetic")
    assert "field_evidence_candidates" not in json.loads(request.input_json)
    assert TestPlan.model_json_schema()["$defs"]["OrderDynamicFields"]["properties"] == original
