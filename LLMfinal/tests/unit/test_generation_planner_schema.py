"""Generic planner decoding constraints; no inference or generated code execution."""

from __future__ import annotations

import json
import re
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from apps.control_plane.evidence import EvidenceCollector
from apps.control_plane.generation.prompts import PROMPT_VERSION, build_request
from apps.control_plane.generation.types import GenerationError
from apps.control_plane.generation.validation import (
    FrozenContext,
    load_context,
    parse_role_output,
    validate_spec,
)
from packages.contracts.models import RecoverySpec

pytestmark = pytest.mark.phase4
ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 16, 12, tzinfo=UTC)


def collect_context(tmp_path: Path, pack: str) -> FrozenContext:
    run, incident = uuid4(), uuid4()
    registry = tmp_path / pack
    bundle = EvidenceCollector().collect(ROOT / "evidence" / pack, incident, run, registry, NOW)
    return load_context(registry, run, bundle.bundle_sha256, now=NOW, incident_id=incident)


@pytest.fixture
def context(tmp_path: Path) -> FrozenContext:
    return collect_context(tmp_path, "dev_a")


@pytest.fixture
def schema(context: FrozenContext) -> dict[str, Any]:
    return build_request("planner", context, model="offline-model").response_schema


def matches(schema: dict[str, Any], value: Any, root: dict[str, Any]) -> bool:
    """Evaluate only the JSON Schema keywords exercised by these contract examples."""
    assert schema.keys() <= {
        "$ref",
        "$defs",
        "title",
        "description",
        "format",
        "type",
        "enum",
        "const",
        "anyOf",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "minItems",
        "maxItems",
        "minLength",
        "maxLength",
        "pattern",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
    }
    if "$ref" in schema:
        assert schema["$ref"].startswith("#/$defs/")
        if not matches(root["$defs"][schema["$ref"].split("/")[-1]], value, root):
            return False
    if "anyOf" in schema and not any(matches(branch, value, root) for branch in schema["anyOf"]):
        return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    if "const" in schema and value != schema["const"]:
        return False
    types = {
        "null": value is None,
        "boolean": isinstance(value, bool),
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "string": isinstance(value, str),
        "array": isinstance(value, list),
        "object": isinstance(value, dict),
    }
    if "type" in schema and not types[schema["type"]]:
        return False
    if isinstance(value, dict):
        if not set(schema.get("required", ())) <= value.keys():
            return False
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False and not value.keys() <= properties.keys():
            return False
        if any(
            not matches(properties[key], item, root)
            for key, item in value.items()
            if key in properties
        ):
            return False
    if isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value)):
            return False
        if "items" in schema and any(not matches(schema["items"], item, root) for item in value):
            return False
    if isinstance(value, str):
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", len(value)):
            return False
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            return False
    if isinstance(value, int) and not isinstance(value, bool):
        if not schema.get("minimum", value) <= value <= schema.get("maximum", value):
            return False
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            return False
        if "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]:
            return False
    return True


def ref(context: FrozenContext, field: str | None = None) -> dict[str, Any]:
    artifact = next(a for a in context.bundle.artifacts if a.kind == "service_spec")
    lines = context.content[artifact.relative_path].splitlines()
    number = (
        next(
            number
            for number, line in enumerate(lines, 1)
            if field.replace("_", " ") in line.lower().replace("_", " ")
        )
        if field is not None
        else 2
    )
    return {
        "artifact_id": str(artifact.artifact_id),
        "locator": f"lines:{number}-{number}",
        "quote": lines[number - 1],
    }


def rule(context: FrozenContext, kind: str) -> dict[str, Any]:
    parameters: dict[str, Any] = {
        "min_total_krw": None,
        "max_per_item": None,
        "time_start": None,
        "time_end": None,
    }
    active: dict[str, dict[str, Any]] = {
        "required_field": {},
        "min_total": {"min_total_krw": 12345},
        "max_quantity": {"max_per_item": 7},
        "allowed_time_window": {"time_start": "09:00", "time_end": "18:00"},
    }
    parameters.update(active[kind])
    return {
        "rule_id": "synthetic_rule",
        "kind": kind,
        "target_field": "pickup_time"
        if kind in {"required_field", "allowed_time_window"}
        else None,
        "parameters": parameters,
        "statement": "Synthetic rule example",
        "evidence_refs": [ref(context, "pickup_time" if kind == "required_field" else None)],
    }


@pytest.mark.parametrize(
    "kind", ["required_field", "min_total", "max_quantity", "allowed_time_window"]
)
def test_rule_variants_accept_contract_shapes_and_reject_cross_kind_fields(
    context: FrozenContext,
    schema: dict[str, Any],
    kind: str,
) -> None:
    node = schema["$defs"]["BusinessRule"]
    valid = rule(context, kind)
    assert matches(node, valid, schema)
    wrong_target = deepcopy(valid)
    wrong_target["target_field"] = None if valid["target_field"] else "table_number"
    assert not matches(node, wrong_target, schema)
    for parameter, current in valid["parameters"].items():
        changed = deepcopy(valid)
        changed["parameters"][parameter] = (
            None if current is not None else ("10:00" if parameter.startswith("time_") else 3)
        )
        assert not matches(node, changed, schema)
        missing = deepcopy(valid)
        del missing["parameters"][parameter]
        assert not matches(node, missing, schema)
    extra = deepcopy(valid)
    extra["parameters"]["invented"] = 1
    assert not matches(node, extra, schema)


@pytest.mark.parametrize(
    "kind,parameter,value,accepted",
    [
        ("min_total", "min_total_krw", 0, True),
        ("min_total", "min_total_krw", 2147483647, True),
        ("min_total", "min_total_krw", -1, False),
        ("min_total", "min_total_krw", 2147483648, False),
        ("max_quantity", "max_per_item", 1, True),
        ("max_quantity", "max_per_item", 99, True),
        ("max_quantity", "max_per_item", 0, False),
        ("max_quantity", "max_per_item", 100, False),
        ("allowed_time_window", "time_start", "23:59", True),
        ("allowed_time_window", "time_start", "24:00", False),
    ],
)
def test_rule_variants_preserve_dto_numeric_and_time_constraints(
    context: FrozenContext,
    schema: dict[str, Any],
    kind: str,
    parameter: str,
    value: Any,
    accepted: bool,
) -> None:
    example = rule(context, kind)
    example["parameters"][parameter] = value
    assert matches(schema["$defs"]["BusinessRule"], example, schema) is accepted


@pytest.mark.parametrize("target", ["pickup_time", "table_number", "allergy_memo"])
def test_required_field_does_not_select_an_evidence_specific_target(
    context: FrozenContext,
    schema: dict[str, Any],
    target: str,
) -> None:
    example = rule(context, "required_field")
    example["target_field"] = target
    example["evidence_refs"] = [ref(context, target)]
    assert matches(schema["$defs"]["BusinessRule"], example, schema)


@pytest.mark.parametrize(
    "name,value_type",
    [
        ("pickup_time", "local_time"),
        ("table_number", "integer"),
        ("allergy_memo", "string"),
    ],
)
def test_order_field_variants_bind_name_type_and_nullable_constraints(
    context: FrozenContext,
    schema: dict[str, Any],
    name: str,
    value_type: str,
) -> None:
    node = schema["$defs"]["OrderField"]
    valid = {
        "name": name,
        "value_type": value_type,
        "required": False,
        "enum_values": None,
        "max_length": None,
        "evidence_refs": [ref(context, name)],
    }
    assert matches(node, valid, schema)
    assert matches(node, dict(valid, required=True), schema)
    for other_type in {"string", "integer", "local_time", "enum"} - {value_type}:
        assert not matches(node, dict(valid, value_type=other_type), schema)
    assert not matches(node, dict(valid, enum_values=["synthetic"]), schema)
    for length in (1, 200):
        assert matches(node, dict(valid, max_length=length), schema) is (value_type == "string")
    for length in (0, 201):
        assert not matches(node, dict(valid, max_length=length), schema)


def minimal_spec(context: FrozenContext) -> dict[str, Any]:
    evidence = ref(context)
    return {
        "schema_version": "1.0",
        "run_id": str(context.run_id),
        "domain": "food_ordering",
        "catalog_version": context.catalog.catalog_version,
        "evidence_bundle_sha256": context.bundle.bundle_sha256,
        "features": [
            {"feature_id": name, "evidence_refs": [deepcopy(evidence)]}
            for name in (
                "catalog_view",
                "cart",
                "order_submit",
                "order_confirmation",
            )
        ],
        "order_fields": [],
        "business_rules": [],
        "source_evidence_ids": [evidence["artifact_id"]],
        "unknowns": [],
    }


def test_planner_schema_requires_four_features_and_preserves_wire_schema(
    context: FrozenContext,
    schema: dict[str, Any],
) -> None:
    source_schema = RecoverySpec.model_json_schema()
    assert source_schema["properties"]["features"]["minItems"] == 1
    assert "anyOf" not in source_schema["$defs"]["BusinessRule"]
    example = minimal_spec(context)
    assert matches(schema, example, schema)
    for count in (3, 5):
        changed = deepcopy(example)
        changed["features"] = (changed["features"] * 2)[:count]
        assert not matches(schema, changed, schema)
    assert RecoverySpec.model_json_schema() == source_schema


def test_numbered_evidence_preserves_original_bytes_and_host_bindings(
    context: FrozenContext,
) -> None:
    before = (
        context.bundle.model_dump_json(),
        context.catalog.model_dump_json(),
        dict(context.content),
    )
    request = build_request("planner", context, model="offline-model")
    payload = json.loads(request.input_json)
    assert request.prompt_version == PROMPT_VERSION
    assert request.input_artifact_hashes == [context.bundle.bundle_sha256, context.catalog.sha256]
    assert "response_schema" not in payload and "$defs" not in payload
    for artifact, entry in zip(
        context.bundle.artifacts, payload["untrusted_evidence"], strict=True
    ):
        assert entry["artifact_id"] == str(artifact.artifact_id)
        assert entry["path"] == artifact.relative_path
        original = (ROOT / "evidence/dev_a" / artifact.relative_path).read_bytes()
        assert entry["content"].encode("utf-8") == original
        assert entry["numbered_lines"] == [
            {"line": number, "text": line}
            for number, line in enumerate(original.decode("utf-8").splitlines(), 1)
        ]
    assert (
        context.bundle.model_dump_json(),
        context.catalog.model_dump_json(),
        dict(context.content),
    ) == before


@pytest.mark.parametrize(
    "change", ["run_id", "catalog_version", "evidence_bundle_sha256", "source_id", "ref_id"]
)
def test_schema_and_final_validation_reject_wrong_host_identity(
    context: FrozenContext,
    schema: dict[str, Any],
    change: str,
) -> None:
    example = minimal_spec(context)
    validate_spec(parse_role_output(json.dumps(example), RecoverySpec), context)
    if change in {"source_id", "ref_id"}:
        wrong_id = str(uuid4())
        example["source_evidence_ids"].append(wrong_id)
        if change == "ref_id":
            example["features"][0]["evidence_refs"][0]["artifact_id"] = wrong_id
    else:
        example[change] = {
            "run_id": str(uuid4()),
            "catalog_version": "wrong_catalog",
            "evidence_bundle_sha256": "f" * 64,
        }[change]
    assert not matches(schema, example, schema)
    with pytest.raises(GenerationError, match="INVALID_SPEC_BINDING"):
        validate_spec(parse_role_output(json.dumps(example), RecoverySpec), context)


@pytest.mark.parametrize("change", ["number_prefix", "wrong_line"])
def test_line_metadata_does_not_relax_original_quote_validation(
    context: FrozenContext,
    schema: dict[str, Any],
    change: str,
) -> None:
    example = minimal_spec(context)
    evidence = example["features"][0]["evidence_refs"][0]
    if change == "number_prefix":
        evidence["quote"] = "2: " + evidence["quote"]
    else:
        evidence["locator"] = "lines:1-1"
    assert matches(schema, example, schema)
    with pytest.raises(GenerationError, match="EVIDENCE_QUOTE_MISMATCH"):
        validate_spec(parse_role_output(json.dumps(example), RecoverySpec), context)


def generic_constraints(
    definition: dict[str, Any],
    schema: dict[str, Any],
    context: FrozenContext,
) -> dict[str, Any]:
    """Normalize only candidate data after checking its exact source and inherited constraints."""
    result = deepcopy(definition)
    original_ref = deepcopy(schema["$defs"]["EvidenceRef"])
    original_ref["properties"]["artifact_id"].pop("enum")
    by_id = {str(artifact.artifact_id): artifact for artifact in context.bundle.artifacts}
    for variant in result.get("anyOf", []):
        properties = variant["properties"]
        items = properties["evidence_refs"]["items"]
        if "anyOf" not in items:
            continue
        field = properties.get("name", properties.get("target_field"))["enum"][0]
        for candidate in items["anyOf"]:
            raw = {name: node["enum"][0] for name, node in candidate["properties"].items()}
            artifact = by_id[raw["artifact_id"]]
            start, end = map(int, raw["locator"].removeprefix("lines:").split("-"))
            assert start == end
            assert raw["quote"] == context.content[artifact.relative_path].splitlines()[start - 1]
            assert re.search(
                r"(?<!\w)" + field.replace("_", r"(?:_|\s+)") + r"(?!\w)",
                raw["quote"],
                re.IGNORECASE,
            )
            generic_ref = deepcopy(candidate)
            for node in generic_ref["properties"].values():
                assert len(node.pop("enum")) == 1
            assert generic_ref == original_ref
        properties["evidence_refs"]["items"] = {"$ref": "#/$defs/EvidenceRef"}
    return result


def test_typed_constraints_are_identical_across_evidence_packs(
    tmp_path: Path,
    context: FrozenContext,
    schema: dict[str, Any],
) -> None:
    other = collect_context(tmp_path, "dev_b")
    second = build_request("planner", other, model="offline-model").response_schema
    for name in ("BusinessRule", "OrderField", "RuleParams"):
        assert generic_constraints(schema["$defs"][name], schema, context) == generic_constraints(
            second["$defs"][name],
            second,
            other,
        )
    assert schema["properties"]["business_rules"]["maxItems"] == 30
    assert "minItems" not in schema["properties"]["business_rules"]
    assert context.bundle.bundle_sha256 != other.bundle.bundle_sha256
