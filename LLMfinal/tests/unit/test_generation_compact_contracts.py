"""Mechanical compact transport compilation; no inference or generated-code execution."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any
from uuid import uuid4

import pytest

from apps.control_plane.evidence import EvidenceCollector
from apps.control_plane.generation.compact import (
    ABI_PROMPT_VERSION,
    BOUNDED_PROMPT_VERSION,
    CALCULATED_TESTS_PROMPT_VERSION,
    ITEM_ABI_PROMPT_VERSION,
    LEGACY_PROMPT_VERSION,
    NONTHINKING_EVIDENCE_PROMPT_VERSION,
    PREVIOUS_PROMPT_VERSION,
    PROFILE,
    PROMPT_VERSION,
    PUBLIC_FEEDBACK_PROMPT_VERSION,
    SINGLE_ITEM_TESTS_PROMPT_VERSION,
    STATUS_PROMPT_VERSION,
    TESTS_PROMPT_VERSION,
    THINKING_EVIDENCE_PROMPT_VERSION,
    feedback_from_author_output,
    make_request,
    parse_output,
)
from apps.control_plane.generation.prompts import build_request
from apps.control_plane.generation.public_framework import PUBLIC_SCAFFOLD_VERSION
from apps.control_plane.generation.types import GenerationError, Role, RoleRequest, json_bytes
from apps.control_plane.generation.validation import (
    FrozenContext,
    load_context,
    validate_generated,
    validate_spec,
)
from packages.contracts.common import contract_digest
from packages.contracts.models import (
    GENERATED_PATHS,
    CanonicalOrderRequest,
    CatalogSnapshot,
    GenerationOutput,
    RecoverySpec,
    TestPlan,
    TestRequest,
)

pytestmark = pytest.mark.phase4
ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 16, 12, tzinfo=UTC)


@pytest.fixture
def context(tmp_path: Path) -> FrozenContext:
    run, incident, registry = uuid4(), uuid4(), tmp_path / "registry"
    bundle = EvidenceCollector().collect(ROOT / "evidence/dev_a", incident, run, registry, NOW)
    return load_context(registry, run, bundle.bundle_sha256, now=NOW, incident_id=incident)


def raw_planner(context: FrozenContext) -> dict[str, Any]:
    artifact = next(a for a in context.bundle.artifacts if a.kind == "service_spec")

    def ref(number: int) -> dict[str, str]:
        return {
            "artifact_id": str(artifact.artifact_id),
            "locator": f"lines:{number}-{number}",
            "quote": context.content[artifact.relative_path].splitlines()[number - 1],
        }

    return {
        "fields": {
            "pickup_time": {"status": "required", "evidence_refs": [ref(3)], "max_length": None},
            "table_number": {"status": "excluded", "evidence_refs": [ref(4)], "max_length": None},
            "allergy_memo": {"status": "optional", "evidence_refs": [ref(4)], "max_length": 57},
        },
        "features": {
            name: {"supported": True, "evidence_refs": [ref(2)]}
            for name in (
                "catalog_view",
                "cart",
                "order_submit",
                "order_confirmation",
            )
        },
        "constraints": {
            "min_total": {"value": 1379, "evidence_refs": [ref(3)]},
            "max_quantity": None,
            "pickup_window": None,
        },
        "unknowns": [],
    }


@pytest.fixture
def planner_request(context: FrozenContext) -> RoleRequest:
    return make_request(build_request("planner", context, model="offline-model"))


@pytest.fixture
def spec(context: FrozenContext, planner_request: RoleRequest) -> RecoverySpec:
    return parse_output(json.dumps(raw_planner(context)), RecoverySpec, planner_request)


@pytest.fixture
def generator_request(context: FrozenContext, spec: RecoverySpec) -> RoleRequest:
    return make_request(
        build_request("generator", context, spec, model="offline-model"),
        prompt_version=ABI_PROMPT_VERSION,
    )


def raw_generator(spec: RecoverySpec) -> dict[str, Any]:
    return {
        "files": {
            path: f"Synthetic inert content for {path}\r\n한글 e\u0301\n"
            for path in GENERATED_PATHS
        },
        "implemented_requirement_ids": [feature.feature_id for feature in spec.features]
        + [rule.rule_id for rule in spec.business_rules],
        "unresolved_requirement_ids": [],
    }


def with_source_text(context: FrozenContext, path: str, text: str) -> FrozenContext:
    """Create a self-consistent synthetic fixture without changing registered source files."""
    content = dict(context.content)
    content[path] = text
    raw = text.encode("utf-8")
    artifacts = [
        artifact.model_copy(update={"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)})
        if artifact.relative_path == path
        else artifact
        for artifact in context.bundle.artifacts
    ]
    bundle = context.bundle.model_copy(update={"artifacts": artifacts})
    manifest = bundle.model_dump(mode="json", exclude={"bundle_sha256"})
    bundle = bundle.model_copy(
        update={"bundle_sha256": hashlib.sha256(json_bytes(manifest)).hexdigest()}
    )
    return replace(context, bundle=bundle, content=MappingProxyType(content))


def global_refs(request: RoleRequest) -> list[dict[str, str]]:
    return [
        {name: node["enum"][0] for name, node in variant["properties"].items()}
        for variant in request.response_schema["$defs"]["EvidenceRef"]["anyOf"]
    ]


def assert_strict_objects(value: Any) -> None:
    if isinstance(value, dict):
        assert "default" not in value
        if "properties" in value:
            assert set(value["required"]) == set(value["properties"])
            assert value["additionalProperties"] is False
        for item in value.values():
            assert_strict_objects(item)
    elif isinstance(value, list):
        for item in value:
            assert_strict_objects(item)


@pytest.mark.parametrize("version", [LEGACY_PROMPT_VERSION, PROMPT_VERSION])
def test_request_conversion_preserves_original_inputs_and_binds_raw_schema(
    context: FrozenContext,
    version: str,
) -> None:
    base = build_request("planner", context, model="offline-model")
    before = base.model_dump_json()
    compact = make_request(base, prompt_version=version)
    assert PROFILE == "compact-local-v1" and compact.prompt_version == version
    assert compact.input_json == base.input_json
    assert compact.input_artifact_hashes == base.input_artifact_hashes
    assert compact.run_id == base.run_id and compact.model == base.model
    assert compact.max_output_tokens == base.max_output_tokens
    assert compact.request_sha256 != base.request_sha256
    assert base.model_dump_json() == before
    assert set(compact.response_schema["properties"]) == {
        "fields",
        "features",
        "constraints",
        "unknowns",
    }
    if version == LEGACY_PROMPT_VERSION:
        assert (
            compact.response_schema["$defs"]["EvidenceRef"]
            == base.response_schema["$defs"]["EvidenceRef"]
        )
    else:
        assert global_refs(compact)
    for variant in base.response_schema["$defs"]["OrderField"]["anyOf"]:
        name = variant["properties"]["name"]["enum"][0]
        compact_refs = compact.response_schema["$defs"]["_Fields"]["properties"][name][
            "properties"
        ]["evidence_refs"]
        assert compact_refs["items"] == variant["properties"]["evidence_refs"]["items"]
        assert compact_refs["minItems"] == 0
    assert_strict_objects(compact.response_schema)


def test_p11_global_refs_are_original_lines_without_selecting_business_facts(
    context: FrozenContext,
) -> None:
    request = make_request(build_request("planner", context, model="offline-model"))
    expected = [
        {
            "artifact_id": str(artifact.artifact_id),
            "locator": f"lines:{number}-{number}",
            "quote": line[:240],
        }
        for artifact in context.bundle.artifacts
        for number, line in enumerate(context.content[artifact.relative_path].splitlines(), 1)
        if line
    ][:64]
    assert global_refs(request) == expected
    assert request.input_json == build_request("planner", context, model="offline-model").input_json
    assert all(set(ref) == {"artifact_id", "locator", "quote"} for ref in expected)


def test_p11_long_json_quote_is_exact_original_prefix_and_keeps_timezone_text(
    context: FrozenContext,
) -> None:
    source = json.loads(context.content["catalog.json"])
    source["captured_at"] = source["captured_at"].replace("Z", "+00:00")
    text = json.dumps(source, ensure_ascii=False, separators=(",", ":"))
    assert len(text) > 240
    changed = with_source_text(context, "catalog.json", text)
    request = make_request(build_request("planner", changed, model="offline-model"))
    catalog = next(artifact for artifact in changed.bundle.artifacts if artifact.kind == "catalog")
    ref = next(
        ref for ref in global_refs(request) if ref["artifact_id"] == str(catalog.artifact_id)
    )
    assert ref == {
        "artifact_id": str(catalog.artifact_id),
        "locator": "lines:1-1",
        "quote": text[:240],
    }
    assert "+00:00" in ref["quote"]
    assert "+00:00" not in json.dumps(json.loads(request.input_json)["catalog"])
    raw = raw_planner(changed)
    raw["features"]["catalog_view"]["evidence_refs"] = [ref]
    result = parse_output(json.dumps(raw), RecoverySpec, request)
    validate_spec(result, changed)
    for quote in (ref["quote"].replace(":", "：", 1), ref["quote"][:-1]):
        raw["features"]["catalog_view"]["evidence_refs"] = [dict(ref, quote=quote)]
        with pytest.raises(GenerationError, match="^EVIDENCE_QUOTE_MISMATCH$"):
            parse_output(json.dumps(raw), RecoverySpec, request)


def test_p11_bounds_global_refs_and_verifies_later_artifact_bytes_after_cap(
    context: FrozenContext,
) -> None:
    text = "\n".join(f"Generic original line {index}" for index in range(80))
    changed = with_source_text(context, "service.md", text)
    base = build_request("planner", changed, model="offline-model")
    request = make_request(base)
    refs = global_refs(request)
    assert len(refs) == 64
    assert [ref["quote"] for ref in refs] == text.splitlines()[:64]
    payload = json.loads(base.input_json)
    entry = next(
        entry for entry in payload["untrusted_evidence"] if entry["path"] == "catalog.json"
    )
    entry["content"] += " "
    with pytest.raises(GenerationError, match="^COMPACT_PROFILE_MISMATCH$"):
        make_request(base.model_copy(update={"input_json": json.dumps(payload)}))


def test_p10_request_and_pointer_citations_are_not_reinterpreted_as_p11(
    context: FrozenContext,
) -> None:
    base = build_request("planner", context, model="offline-model")
    legacy = make_request(base, prompt_version=LEGACY_PROMPT_VERSION)
    snapshot, original_hash = legacy.model_dump_json(), legacy.request_sha256
    assert legacy.system_prompt == (ROOT / "prompts/phase4/planner_compact.md").read_text("utf-8")
    raw = raw_planner(context)
    catalog = next(artifact for artifact in context.bundle.artifacts if artifact.kind == "catalog")
    raw["features"]["catalog_view"]["evidence_refs"] = [
        {"artifact_id": str(catalog.artifact_id), "locator": "/currency", "quote": "KRW"}
    ]
    result = parse_output(json.dumps(raw), RecoverySpec, legacy)
    validate_spec(result, context)
    current = make_request(base)
    with pytest.raises(GenerationError, match="^EVIDENCE_QUOTE_MISMATCH$"):
        parse_output(json.dumps(raw), RecoverySpec, current)
    assert current.prompt_version != legacy.prompt_version
    assert current.system_prompt.startswith(legacy.system_prompt)
    assert legacy.model_dump_json() == snapshot and legacy.request_sha256 == original_hash


def test_planner_compilation_attaches_identity_and_uses_only_model_decisions(
    context: FrozenContext,
    planner_request: RoleRequest,
) -> None:
    raw = raw_planner(context)
    text = json.dumps(raw)
    spec = parse_output(text, RecoverySpec, planner_request)
    assert spec.run_id == context.run_id
    assert spec.evidence_bundle_sha256 == context.bundle.bundle_sha256
    assert spec.catalog_version == context.catalog.catalog_version
    assert [field.name for field in spec.order_fields] == ["pickup_time", "allergy_memo"]
    assert [field.required for field in spec.order_fields] == [True, False]
    assert [field.value_type for field in spec.order_fields] == ["local_time", "string"]
    assert spec.order_fields[1].max_length == 57
    rules = {rule.rule_id: rule for rule in spec.business_rules}
    assert set(rules) == {"required_pickup_time", "min_total"}
    assert rules["required_pickup_time"].evidence_refs == spec.order_fields[0].evidence_refs
    # This deliberately synthetic model declaration is not replaced by a source-pack threshold.
    assert rules["min_total"].parameters.min_total_krw == 1379
    assert spec.source_evidence_ids == [spec.features[0].evidence_refs[0].artifact_id]
    assert json.dumps(raw) == text
    validate_spec(spec, context)


@pytest.mark.parametrize(
    "status,required",
    [("required", True), ("optional", False)],
)
def test_positive_field_status_maps_mechanically_without_overriding_model_choice(
    context: FrozenContext,
    planner_request: RoleRequest,
    status: str,
    required: bool,
) -> None:
    raw = raw_planner(context)
    raw["fields"]["pickup_time"]["status"] = status
    result = parse_output(json.dumps(raw), RecoverySpec, planner_request)
    fields = {field.name: field for field in result.order_fields}
    assert "pickup_time" in fields
    assert ("required_pickup_time" in {rule.rule_id for rule in result.business_rules}) is required
    assert fields["pickup_time"].required is required


@pytest.mark.parametrize("name", ["pickup_time", "allergy_memo"])
def test_excluded_cannot_discard_its_own_explicit_required_or_optional_quote(
    context: FrozenContext,
    planner_request: RoleRequest,
    name: str,
) -> None:
    raw = raw_planner(context)
    raw["fields"][name]["status"] = "excluded"
    text = json.dumps(raw)
    with pytest.raises(GenerationError, match="^FIELD_REQUIRED_EVIDENCE_MISMATCH$"):
        parse_output(text, RecoverySpec, planner_request)
    assert json.dumps(raw) == text


@pytest.mark.parametrize("name", ["pickup_time", "table_number", "allergy_memo"])
def test_excluded_must_supply_a_citation_instead_of_evading_the_own_quote_guard(
    context: FrozenContext,
    planner_request: RoleRequest,
    name: str,
) -> None:
    raw = raw_planner(context)
    raw["fields"][name].update(status="excluded", evidence_refs=[])
    with pytest.raises(GenerationError, match="^FIELD_EVIDENCE_MISMATCH$"):
        parse_output(json.dumps(raw), RecoverySpec, planner_request)


@pytest.mark.parametrize("name", ["pickup_time", "table_number", "allergy_memo"])
def test_not_evidenced_cannot_hide_any_retrieved_mentions_even_negative_ones(
    context: FrozenContext,
    planner_request: RoleRequest,
    name: str,
) -> None:
    raw = raw_planner(context)
    raw["fields"][name].update(status="not_evidenced", evidence_refs=[])
    with pytest.raises(GenerationError, match="^FIELD_EVIDENCE_MISMATCH$"):
        parse_output(json.dumps(raw), RecoverySpec, planner_request)


def test_not_evidenced_requires_no_candidates_and_no_claimed_refs(tmp_path: Path) -> None:
    run, incident, registry = uuid4(), uuid4(), tmp_path / "registry_b"
    bundle = EvidenceCollector().collect(ROOT / "evidence/dev_b", incident, run, registry, NOW)
    context = load_context(registry, run, bundle.bundle_sha256, now=NOW, incident_id=incident)
    request = make_request(build_request("planner", context, model="offline-model"))
    raw = raw_planner(context)
    service = next(
        artifact for artifact in context.bundle.artifacts if artifact.kind == "service_spec"
    )

    def ref(number: int) -> dict[str, str]:
        return {
            "artifact_id": str(service.artifact_id),
            "locator": f"lines:{number}-{number}",
            "quote": context.content[service.relative_path].splitlines()[number - 1],
        }

    raw["fields"] = {
        "pickup_time": {"status": "excluded", "evidence_refs": [ref(4)], "max_length": None},
        "table_number": {"status": "required", "evidence_refs": [ref(3)], "max_length": None},
        "allergy_memo": {"status": "not_evidenced", "evidence_refs": [], "max_length": None},
    }
    raw["constraints"] = {
        "min_total": None,
        "max_quantity": {"value": 4, "evidence_refs": [ref(3)]},
        "pickup_window": None,
    }
    result = parse_output(json.dumps(raw), RecoverySpec, request)
    assert [field.name for field in result.order_fields] == ["table_number"]
    validate_spec(result, context)
    raw["constraints"]["pickup_window"] = {
        "time_start": "09:00",
        "time_end": "17:00",
        "evidence_refs": [ref(4)],
    }
    with pytest.raises(GenerationError, match="^INVALID_OUTPUT_SCHEMA$"):
        parse_output(json.dumps(raw), RecoverySpec, request)
    raw["constraints"]["pickup_window"] = None
    raw["fields"]["allergy_memo"]["evidence_refs"] = [ref(2)]
    with pytest.raises(GenerationError, match="^FIELD_EVIDENCE_MISMATCH$"):
        parse_output(json.dumps(raw), RecoverySpec, request)


def test_included_field_contradictions_still_reach_the_normal_strict_guard(
    context: FrozenContext,
    planner_request: RoleRequest,
) -> None:
    raw = raw_planner(context)
    raw["fields"]["pickup_time"]["status"] = "optional"
    result = parse_output(json.dumps(raw), RecoverySpec, planner_request)
    assert result.order_fields[0].required is False
    with pytest.raises(GenerationError, match="^FIELD_REQUIRED_EVIDENCE_MISMATCH$"):
        validate_spec(result, context)


def test_all_constraint_values_and_window_parameters_remain_model_declared(
    context: FrozenContext,
    planner_request: RoleRequest,
) -> None:
    raw = raw_planner(context)
    refs = raw["fields"]["pickup_time"]["evidence_refs"]
    raw["constraints"]["max_quantity"] = {"value": 11, "evidence_refs": refs}
    raw["constraints"]["pickup_window"] = {
        "time_start": "09:07",
        "time_end": "17:41",
        "evidence_refs": refs,
    }
    result = parse_output(json.dumps(raw), RecoverySpec, planner_request)
    rules = {rule.kind: rule for rule in result.business_rules}
    assert rules["max_quantity"].parameters.max_per_item == 11
    assert rules["allowed_time_window"].parameters.time_start == "09:07"
    assert rules["allowed_time_window"].parameters.time_end == "17:41"
    raw["constraints"]["pickup_window"]["time_end"] = "08:00"
    with pytest.raises(GenerationError, match="^INVALID_OUTPUT_SCHEMA$"):
        parse_output(json.dumps(raw), RecoverySpec, planner_request)


def test_source_ids_are_union_of_included_refs_and_unknowns_are_preserved(
    context: FrozenContext,
    planner_request: RoleRequest,
) -> None:
    raw = raw_planner(context)
    catalog = next(a for a in context.bundle.artifacts if a.kind == "catalog")
    raw["unknowns"] = [
        {
            "subject": "Synthetic uncertainty",
            "reason": "Model-declared reason",
            "severity": "nonblocking",
            "evidence_refs": [
                {
                    "artifact_id": str(catalog.artifact_id),
                    "locator": "lines:1-1",
                    "quote": context.content[catalog.relative_path].splitlines()[0],
                }
            ],
        }
    ]
    result = parse_output(json.dumps(raw), RecoverySpec, planner_request)
    assert set(result.source_evidence_ids) == {
        result.features[0].evidence_refs[0].artifact_id,
        catalog.artifact_id,
    }
    assert result.unknowns[0].model_dump(mode="json") == raw["unknowns"][0]


@pytest.mark.parametrize(
    "change,code",
    [
        ("bad_status", "INVALID_OUTPUT_SCHEMA"),
        ("string_flag", "INVALID_OUTPUT_SCHEMA"),
        ("unsupported_feature", "BLOCKING_UNKNOWN"),
        ("wrong_field_ref", "FIELD_EVIDENCE_MISMATCH"),
        ("unknown_source", "INVALID_SPEC_BINDING"),
        ("identity_claim", "INVALID_OUTPUT_SCHEMA"),
        ("wrong_max_length", "INVALID_OUTPUT_SCHEMA"),
        ("empty_positive_refs", "INVALID_OUTPUT_SCHEMA"),
        ("bad_constraint_bound", "INVALID_OUTPUT_SCHEMA"),
        ("undeclared_time_target", "FIELD_REQUIRED_EVIDENCE_MISMATCH"),
    ],
)
def test_invalid_raw_planner_claims_fail_without_repair(
    context: FrozenContext,
    planner_request: RoleRequest,
    change: str,
    code: str,
) -> None:
    raw = raw_planner(context)
    if change == "bad_status":
        raw["fields"]["pickup_time"]["status"] = "Required"
    elif change == "string_flag":
        raw["features"]["cart"]["supported"] = "true"
    elif change == "unsupported_feature":
        raw["features"]["cart"]["supported"] = False
    elif change == "wrong_field_ref":
        raw["fields"]["pickup_time"]["evidence_refs"] = raw["features"]["cart"]["evidence_refs"]
    elif change == "unknown_source":
        raw["features"]["cart"]["evidence_refs"][0]["artifact_id"] = str(uuid4())
    elif change == "identity_claim":
        raw["run_id"] = str(context.run_id)
    elif change == "wrong_max_length":
        raw["fields"]["table_number"]["max_length"] = 20
    elif change == "empty_positive_refs":
        raw["fields"]["pickup_time"]["evidence_refs"] = []
    elif change == "bad_constraint_bound":
        raw["constraints"]["max_quantity"] = {
            "value": 100,
            "evidence_refs": raw["fields"]["pickup_time"]["evidence_refs"],
        }
    else:
        raw["fields"]["pickup_time"]["status"] = "excluded"
        raw["constraints"]["pickup_window"] = {
            "time_start": "09:00",
            "time_end": "17:00",
            "evidence_refs": raw["fields"]["pickup_time"]["evidence_refs"],
        }
    with pytest.raises(GenerationError, match=f"^{code}$"):
        parse_output(json.dumps(raw), RecoverySpec, planner_request)


@pytest.mark.parametrize(
    "text,code",
    [
        ('{"fields":{},"fields":{}}', "DUPLICATE_JSON_KEY"),
        ('{"features":{"cart":{"supported":true,"supported":false}}}', "DUPLICATE_JSON_KEY"),
        ('{"x":NaN}', "NONFINITE_JSON"),
    ],
)
def test_raw_json_is_not_rewritten_before_strict_parsing(
    planner_request: RoleRequest,
    text: str,
    code: str,
) -> None:
    with pytest.raises(GenerationError, match=f"^{code}$"):
        parse_output(text, RecoverySpec, planner_request)


def test_generator_compilation_preserves_every_content_string_and_model_claim(
    spec: RecoverySpec,
    generator_request: RoleRequest,
    tmp_path: Path,
) -> None:
    raw = raw_generator(spec)
    marker = tmp_path / "must-not-exist"
    raw["files"]["generated/routes.py"] = (
        f"from pathlib import Path\r\nPath({str(marker)!r}).write_text('NO')\r\n# e\u0301 한글\n"
    )
    before = json.dumps(raw, ensure_ascii=False)
    result = parse_output(before, GenerationOutput, generator_request)
    assert {file.path: file.content_utf8 for file in result.files} == raw["files"]
    assert all(
        file.content_utf8.encode("utf-8") == raw["files"][file.path].encode("utf-8")
        for file in result.files
    )
    assert [file.path for file in result.files] == list(GENERATED_PATHS)
    assert result.run_id == spec.run_id and result.recovery_spec_sha256 == contract_digest(spec)
    assert result.implemented_requirement_ids == raw["implemented_requirement_ids"]
    assert result.unresolved_requirement_ids == raw["unresolved_requirement_ids"]
    assert not marker.exists()
    assert json.dumps(raw, ensure_ascii=False) == before
    validate_generated(result, spec)
    assert_strict_objects(generator_request.response_schema)
    assert set(generator_request.response_schema["$defs"]["_Files"]["properties"]) == set(
        GENERATED_PATHS
    )


def test_raw_file_object_duplicate_keys_are_rejected_before_compilation(
    generator_request: RoleRequest,
) -> None:
    text = '{"files":{"generated/routes.py":"first","generated/routes.py":"second"}}'
    with pytest.raises(GenerationError, match="^DUPLICATE_JSON_KEY$"):
        parse_output(text, GenerationOutput, generator_request)


def test_raw_output_limit_is_enforced_before_raw_model_validation(
    planner_request: RoleRequest,
) -> None:
    with pytest.raises(GenerationError, match="^OUTPUT_TOO_LARGE$"):
        parse_output(" " * 1048577, RecoverySpec, planner_request)


@pytest.mark.parametrize(
    "change,code",
    [
        ("traversal", "INVALID_OUTPUT_SCHEMA"),
        ("missing_file", "INVALID_OUTPUT_SCHEMA"),
        ("extra_file", "INVALID_OUTPUT_SCHEMA"),
        ("wrapped_content", "INVALID_OUTPUT_SCHEMA"),
        ("duplicate_claim", "INVALID_OUTPUT_SCHEMA"),
        ("unknown_claim", "UNRESOLVED_REQUIREMENTS"),
        ("file_utf8_limit", "INVALID_OUTPUT_SCHEMA"),
        ("total_byte_limit", "INVALID_OUTPUT_SCHEMA"),
    ],
)
def test_invalid_raw_generator_paths_claims_and_sizes_fail(
    spec: RecoverySpec,
    generator_request: RoleRequest,
    change: str,
    code: str,
) -> None:
    raw = raw_generator(spec)
    if change == "traversal":
        raw["files"]["generated/../routes.py"] = raw["files"].pop("generated/routes.py")
    elif change == "missing_file":
        del raw["files"]["generated/routes.py"]
    elif change == "extra_file":
        raw["files"]["generated/extra.py"] = "extra"
    elif change == "wrapped_content":
        raw["files"]["generated/routes.py"] = {"content_utf8": "wrapped"}
    elif change == "duplicate_claim":
        raw["implemented_requirement_ids"].append(raw["implemented_requirement_ids"][0])
    elif change == "unknown_claim":
        raw["implemented_requirement_ids"].append("invented_requirement")
    elif change == "file_utf8_limit":
        raw["files"]["generated/routes.py"] = "한" * 22000
    else:
        raw["files"] = {path: "x" * 40000 for path in GENERATED_PATHS}
    with pytest.raises(GenerationError, match=f"^{code}$"):
        parse_output(json.dumps(raw), GenerationOutput, generator_request)


def test_partial_claims_remain_partial_for_independent_gate_to_reject(
    spec: RecoverySpec,
    generator_request: RoleRequest,
) -> None:
    raw = raw_generator(spec)
    missing = raw["implemented_requirement_ids"].pop()
    raw["unresolved_requirement_ids"] = [missing]
    result = parse_output(json.dumps(raw), GenerationOutput, generator_request)
    assert result.implemented_requirement_ids == raw["implemented_requirement_ids"]
    assert result.unresolved_requirement_ids == [missing]
    with pytest.raises(GenerationError, match="^UNRESOLVED_REQUIREMENTS$"):
        validate_generated(result, spec)


@pytest.mark.parametrize("version", [LEGACY_PROMPT_VERSION, PREVIOUS_PROMPT_VERSION])
def test_test_author_schema_and_system_prompt_remain_canonical(
    context: FrozenContext,
    spec: RecoverySpec,
    version: str,
) -> None:
    base = build_request("test_author", context, spec, model="offline-model")
    compact = make_request(base, prompt_version=version)
    assert compact == base.model_copy(update={"prompt_version": version})
    assert compact.response_schema["properties"]["cases"]["maxItems"] == 8
    plan = {
        "schema_version": "1.0",
        "run_id": str(spec.run_id),
        "recovery_spec_sha256": contract_digest(spec),
        "cases": [
            {
                "case_id": "synthetic_catalog",
                "requirement_ids": ["catalog_view"],
                "action": "catalog_get",
                "page_id": None,
                "request": None,
                "expected": {
                    "status": 200,
                    "error_code": None,
                    "contains_field_names": ["product_id"],
                    "order_count_delta": 0,
                },
            }
        ],
    }
    assert parse_output(json.dumps(plan), TestPlan, compact).model_dump(mode="json") == plan


@pytest.mark.parametrize(
    "change", ["old_version", "wrong_role", "wrong_canonical", "wrong_run", "wrong_hash"]
)
def test_profile_cannot_compile_against_other_request_identity_or_role(
    context: FrozenContext,
    planner_request: RoleRequest,
    change: str,
) -> None:
    request = planner_request.model_copy(deep=True)
    canonical: type[Any] = RecoverySpec
    if change == "old_version":
        request.prompt_version = "phase4-v9-grounded-refs"
    elif change == "wrong_role":
        request.role = "generator"
    elif change == "wrong_canonical":
        canonical = GenerationOutput
    elif change == "wrong_run":
        request.run_id = uuid4()
    else:
        request.input_artifact_hashes = ["f" * 64, context.catalog.sha256]
    with pytest.raises(GenerationError, match="^COMPACT_PROFILE_MISMATCH$"):
        parse_output(json.dumps(raw_planner(context)), canonical, request)
    with pytest.raises(GenerationError, match="^COMPACT_PROFILE_MISMATCH$"):
        make_request(planner_request)


def author_raw(spec: RecoverySpec) -> dict[str, Any]:
    request = {
        "items": [{"product_id": "rice", "quantity": 1}],
        "customer_alias": "P12_PRIVATE_MODEL_e\u0301",
        "key_label": "model_key",
        "fields": {"pickup_time": "12:30", "table_number": None, "allergy_memo": "model-only memo"},
    }

    def expected(status: int, error: str | None, delta: int, fields: list[str]) -> dict[str, Any]:
        return {
            "status": status,
            "error_code": error,
            "order_count_delta": delta,
            "contains_field_names": fields,
        }

    rejections = {}
    for rule in spec.business_rules:
        negative = json.loads(json.dumps(request))
        if rule.kind == "required_field":
            negative["fields"][rule.target_field] = None
        else:
            negative["items"] = [{"product_id": "tea", "quantity": 1}]
        rejections[rule.rule_id] = {
            "request": negative,
            "expected": expected(422, "BUSINESS_RULE_VIOLATION", 0, []),
        }
    return {
        "catalog": expected(200, None, 0, ["product_id", "name"]),
        "cart": expected(200, None, 0, ["pickup_time", "quantity"]),
        "confirmation": expected(200, None, 0, []),
        "valid_order": {"request": request, "expected": expected(201, None, 1, ["order_ref"])},
        "rule_rejections": rejections,
    }


def calculated_author_raw(
    spec: RecoverySpec, catalog: CatalogSnapshot, raw: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Explicit synthetic P23 reply fixture; never model inference or source execution."""
    from apps.runner.spec_evaluation import evaluate_test_request

    result = json.loads(json.dumps(author_raw(spec) if raw is None else raw))
    prices = {product.product_id: product.price_krw for product in catalog.products}

    def checked(case: dict[str, Any]) -> dict[str, Any]:
        request = TestRequest.model_validate_json(json_bytes(case["request"]))
        item = request.items[0]
        actual = evaluate_test_request(request, spec, catalog)
        return {"a_check": {
            "a_product_id": item.product_id, "b_quantity": item.quantity,
            "c_unit_price_krw": prices[item.product_id], "d_total_krw": actual.total_krw,
            "e_violated_rule_ids": sorted(actual.violated_rules),
        }, "b_case": case}

    result["valid_order"] = checked(result["valid_order"])
    result["rule_rejections"] = {key: checked(case) for key, case in result["rule_rejections"].items()}
    return result


def test_p12_author_compiles_only_framework_metadata_and_copies_model_cases(
    context: FrozenContext,
    spec: RecoverySpec,
) -> None:
    request = make_request(
        build_request("test_author", context, spec, model="offline-model"),
        prompt_version=TESTS_PROMPT_VERSION,
    )
    raw = author_raw(spec)
    text = json.dumps(raw, ensure_ascii=False)
    plan = parse_output(text, TestPlan, request)
    assert json.dumps(raw, ensure_ascii=False) == text
    assert [case.case_id for case in plan.cases] == [
        "compact_catalog",
        "compact_cart",
        "compact_confirmation",
        "compact_valid_order",
        "compact_rule_01",
        "compact_rule_02",
    ]
    assert [(case.action, case.page_id) for case in plan.cases[:4]] == [
        ("catalog_get", None),
        ("page_get", "index"),
        ("page_get", "confirmation"),
        ("order_submit", None),
    ]
    assert [case.requirement_ids for case in plan.cases[:3]] == [
        ["catalog_view"],
        ["cart"],
        ["order_confirmation"],
    ]
    assert plan.cases[3].requirement_ids == [
        "order_submit",
        *[rule.rule_id for rule in spec.business_rules],
    ]
    assert plan.cases[3].request is not None
    assert plan.cases[3].request.model_dump(mode="json") == raw["valid_order"]["request"]
    for index, key in enumerate(("catalog", "cart", "confirmation")):
        assert plan.cases[index].expected.model_dump(mode="json") == raw[key]
    assert plan.cases[3].expected.model_dump(mode="json") == raw["valid_order"]["expected"]
    for case, rule in zip(plan.cases[4:], spec.business_rules, strict=True):
        assert case.requirement_ids == [rule.rule_id] and case.request is not None
        assert (
            case.request.model_dump(mode="json") == raw["rule_rejections"][rule.rule_id]["request"]
        )
        assert (
            case.expected.model_dump(mode="json")
            == raw["rule_rejections"][rule.rule_id]["expected"]
        )
    assert plan.run_id == spec.run_id and plan.recovery_spec_sha256 == contract_digest(spec)
    generator = make_request(build_request("generator", context, spec, model="offline-model"))
    assert "P12_PRIVATE_MODEL" not in generator.model_dump_json()
    assert_strict_objects(request.response_schema)
    assert set(request.response_schema["properties"]) == {
        "catalog",
        "cart",
        "confirmation",
        "valid_order",
        "rule_rejections",
    }
    assert set(request.response_schema["properties"]["rule_rejections"]["required"]) == {
        rule.rule_id for rule in spec.business_rules
    }
    assert request.response_schema["$defs"]["OrderDynamicFields"]["properties"]["table_number"] == {
        "type": "null"
    }


@pytest.mark.parametrize(
    "change",
    [
        "catalog_status",
        "catalog_error",
        "catalog_delta",
        "valid_status",
        "valid_error",
        "valid_delta",
        "negative_status",
        "negative_error_null",
        "negative_error_wrong",
        "negative_delta",
        "negative_fields",
        "missing_framework",
        "extra_framework",
        "missing_rule",
        "unknown_rule",
        "model_tags",
        "null_order",
    ],
)
def test_p12_author_rejects_protocol_or_shape_errors_without_correction(
    context: FrozenContext,
    spec: RecoverySpec,
    change: str,
) -> None:
    request = make_request(
        build_request("test_author", context, spec, model="offline-model"),
        prompt_version=TESTS_PROMPT_VERSION,
    )
    raw = author_raw(spec)
    negative = next(iter(raw["rule_rejections"].values()))
    if change == "catalog_status":
        raw["catalog"]["status"] = 404
    elif change == "catalog_error":
        raw["catalog"]["error_code"] = "FAKE_ERROR"
    elif change == "catalog_delta":
        raw["catalog"]["order_count_delta"] = 1
    elif change == "valid_status":
        raw["valid_order"]["expected"]["status"] = 200
    elif change == "valid_error":
        raw["valid_order"]["expected"]["error_code"] = "FAKE_ERROR"
    elif change == "valid_delta":
        raw["valid_order"]["expected"]["order_count_delta"] = 0
    elif change == "negative_status":
        negative["expected"]["status"] = 201
    elif change == "negative_error_null":
        negative["expected"]["error_code"] = None
    elif change == "negative_error_wrong":
        negative["expected"]["error_code"] = "INVALID_REQUEST"
    elif change == "negative_delta":
        negative["expected"]["order_count_delta"] = 1
    elif change == "negative_fields":
        negative["expected"]["contains_field_names"] = ["pickup_time"]
    elif change == "missing_framework":
        del raw["confirmation"]
    elif change == "extra_framework":
        raw["case_ids"] = []
    elif change == "missing_rule":
        del raw["rule_rejections"][spec.business_rules[0].rule_id]
    elif change == "unknown_rule":
        raw["rule_rejections"]["invented_rule"] = negative
    elif change == "model_tags":
        raw["valid_order"]["requirement_ids"] = ["cart"]
    else:
        raw["valid_order"]["request"] = None
    text = json.dumps(raw)
    with pytest.raises(GenerationError, match="^INVALID_OUTPUT_SCHEMA$"):
        parse_output(text, TestPlan, request)
    assert json.dumps(raw) == text


def test_p12_does_not_correct_model_order_boundary_values(
    context: FrozenContext, spec: RecoverySpec
) -> None:
    request = make_request(
        build_request("test_author", context, spec, model="offline-model"),
        prompt_version=TESTS_PROMPT_VERSION,
    )
    raw = author_raw(spec)
    # Deliberately wrong negative input remains the model's declaration for the independent runtime gate.
    raw["rule_rejections"]["min_total"]["request"]["items"] = [
        {"product_id": "rice", "quantity": 1}
    ]
    plan = parse_output(json.dumps(raw), TestPlan, request)
    case = next(case for case in plan.cases if case.requirement_ids == ["min_total"])
    assert case.request is not None and case.request.items[0].quantity == 1
    assert case.request.items[0].product_id == "rice"
    assert case.expected.status == 422


def test_p12_keeps_p11_planner_request_body_and_previous_parser(context: FrozenContext) -> None:
    base = build_request("planner", context, model="offline-model")
    previous = make_request(base, prompt_version=PREVIOUS_PROMPT_VERSION)
    current = make_request(base, prompt_version=TESTS_PROMPT_VERSION)
    assert current.system_prompt == previous.system_prompt
    assert (
        current.response_schema == previous.response_schema
        and current.input_json == previous.input_json
    )
    assert current.request_sha256 != previous.request_sha256
    assert parse_output(json.dumps(raw_planner(context)), RecoverySpec, current) == parse_output(
        json.dumps(raw_planner(context)), RecoverySpec, previous
    )


@pytest.mark.parametrize("count", [0, 4, 5])
def test_p12_framework_budget_keeps_four_cases_plus_exactly_one_per_rule(
    context: FrozenContext,
    spec: RecoverySpec,
    count: int,
) -> None:
    data = json.loads(spec.model_dump_json())
    refs = data["business_rules"][0]["evidence_refs"]
    if count == 0:
        data["business_rules"] = []
        for field in data["order_fields"]:
            field["required"] = False
    else:
        data["business_rules"].extend(
            [
                {
                    "rule_id": "max_quantity",
                    "kind": "max_quantity",
                    "target_field": None,
                    "parameters": {
                        "min_total_krw": None,
                        "max_per_item": 4,
                        "time_start": None,
                        "time_end": None,
                    },
                    "statement": "Synthetic model limit",
                    "evidence_refs": refs,
                },
                {
                    "rule_id": "allowed_time_window",
                    "kind": "allowed_time_window",
                    "target_field": "pickup_time",
                    "parameters": {
                        "min_total_krw": None,
                        "max_per_item": None,
                        "time_start": "09:00",
                        "time_end": "18:00",
                    },
                    "statement": "Synthetic model window",
                    "evidence_refs": refs,
                },
            ]
        )
        if count == 5:
            data["order_fields"][1]["required"] = True
            data["business_rules"].append(
                {
                    "rule_id": "required_allergy_memo",
                    "kind": "required_field",
                    "target_field": "allergy_memo",
                    "parameters": {
                        "min_total_krw": None,
                        "max_per_item": None,
                        "time_start": None,
                        "time_end": None,
                    },
                    "statement": "Synthetic model field declaration",
                    "evidence_refs": refs,
                }
            )
    typed = RecoverySpec.model_validate_json(json.dumps(data))
    base = build_request("test_author", context, typed, model="offline-model")
    if count == 5:
        with pytest.raises(GenerationError, match="^TEST_PLAN_JOB_CASE_LIMIT$"):
            make_request(base, prompt_version=TESTS_PROMPT_VERSION)
        return
    request = make_request(base, prompt_version=TESTS_PROMPT_VERSION)
    raw = author_raw(typed)
    plan = parse_output(json.dumps(raw), TestPlan, request)
    assert len(plan.cases) == 4 + count <= 8
    assert set(request.response_schema["properties"]["rule_rejections"]["properties"]) == {
        rule.rule_id for rule in typed.business_rules
    }
    assert TestPlan.model_json_schema()["properties"]["cases"]["maxItems"] == 100


def test_p12_rule_object_duplicate_keys_do_not_become_compiled_cases(
    context: FrozenContext,
    spec: RecoverySpec,
) -> None:
    request = make_request(
        build_request("test_author", context, spec, model="offline-model"),
        prompt_version=TESTS_PROMPT_VERSION,
    )
    with pytest.raises(GenerationError, match="^DUPLICATE_JSON_KEY$"):
        parse_output('{"rule_rejections":{"min_total":{},"min_total":{}}}', TestPlan, request)


def test_p12_native_expected_protocol_matches_postvalidation_without_host_values(
    context: FrozenContext,
    spec: RecoverySpec,
) -> None:
    request = make_request(
        build_request("test_author", context, spec, model="offline-model"),
        prompt_version=TESTS_PROMPT_VERSION,
    )
    properties = request.response_schema["properties"]
    for key in ("catalog", "cart", "confirmation"):
        node = properties[key]["properties"]
        assert node["status"]["enum"] == [200]
        assert node["error_code"] == {"type": "null"}
        assert node["order_count_delta"]["enum"] == [0]
    valid = properties["valid_order"]["properties"]["expected"]["properties"]
    assert valid["status"]["enum"] == [201] and valid["error_code"] == {"type": "null"}
    assert valid["order_count_delta"]["enum"] == [1]
    for case in properties["rule_rejections"]["properties"].values():
        expected = case["properties"]["expected"]["properties"]
        assert expected["status"]["enum"] == [422]
        assert expected["error_code"]["enum"] == ["BUSINESS_RULE_VIOLATION"]
        assert expected["order_count_delta"]["enum"] == [0]
        assert expected["contains_field_names"]["maxItems"] == 0
        assert case["properties"]["request"] == {"$ref": "#/$defs/TestRequest"}


def test_p13_adds_only_trusted_platform_facts_and_preserves_inputs(
    context: FrozenContext,
    spec: RecoverySpec,
) -> None:
    for role in ("planner", "generator"):
        base = build_request(
            role, context, spec if role == "generator" else None, model="offline-model"
        )
        previous = make_request(base, prompt_version=TESTS_PROMPT_VERSION)
        current = make_request(base, prompt_version=ABI_PROMPT_VERSION)
        assert current.prompt_version == "phase4-v13-platform-abi"
        assert current.system_prompt.startswith(previous.system_prompt)
        assert current.response_schema == previous.response_schema
        assert current.input_json == previous.input_json == base.input_json
        assert (
            current.input_artifact_hashes
            == previous.input_artifact_hashes
            == base.input_artifact_hashes
        )
        assert "1379" not in current.system_prompt
        assert "P12_PRIVATE_MODEL" not in current.model_dump_json()
        assert current.request_sha256 != previous.request_sha256
        if role == "planner":
            assert "no dedicated SQL order-item table is required" in current.system_prompt
            assert (
                "Essential unresolved or conflicting business requirements still block"
                in current.system_prompt
            )
            assert "explicit start/end evidence" in current.system_prompt
        else:
            assert "each order item has product_id and quantity" in current.system_prompt
            assert "check the value rather than key membership" in current.system_prompt
            assert "^[A-Z][A-Z0-9_]{0,63}$" in current.system_prompt
            assert "Every render_page has order null" in current.system_prompt


@pytest.mark.parametrize("version", [ABI_PROMPT_VERSION, STATUS_PROMPT_VERSION])
def test_p13_retains_p12_compact_author_bytes_schema_and_compilation(
    context: FrozenContext,
    spec: RecoverySpec,
    version: str,
) -> None:
    base = build_request("test_author", context, spec, model="offline-model")
    previous = make_request(base, prompt_version=TESTS_PROMPT_VERSION)
    current = make_request(base, prompt_version=version)
    assert current == previous.model_copy(update={"prompt_version": version})
    text = json.dumps(author_raw(spec), ensure_ascii=False)
    assert parse_output(text, TestPlan, current) == parse_output(text, TestPlan, previous)


def test_p13_does_not_remove_model_declared_blocking_business_unknowns(
    context: FrozenContext,
    planner_request: RoleRequest,
) -> None:
    raw = raw_planner(context)
    raw["unknowns"] = [
        {
            "subject": "Essential unresolved business requirement",
            "reason": "Model-declared conflict",
            "severity": "blocking",
            "evidence_refs": raw["fields"]["pickup_time"]["evidence_refs"],
        }
    ]
    result = parse_output(json.dumps(raw), RecoverySpec, planner_request)
    assert result.unknowns[0].severity == "blocking"
    with pytest.raises(GenerationError, match="^BLOCKING_UNKNOWN$"):
        validate_spec(result, context)


def status_generator(spec: RecoverySpec) -> dict[str, Any]:
    declared = raw_generator(spec)
    return {
        "files": declared["files"],
        "requirement_status": {
            requirement: "implemented" for requirement in declared["implemented_requirement_ids"]
        },
    }


def test_p14_maps_only_model_statuses_and_preserves_exact_files(
    context: FrozenContext, spec: RecoverySpec
) -> None:
    base = build_request("generator", context, spec, model="offline-model")
    request = make_request(base, prompt_version=STATUS_PROMPT_VERSION)
    raw = status_generator(spec)
    text = json.dumps(raw, ensure_ascii=False)
    result = parse_output(text, GenerationOutput, request)
    required = [feature.feature_id for feature in spec.features] + [
        rule.rule_id for rule in spec.business_rules
    ]
    assert (
        result.implemented_requirement_ids == required and result.unresolved_requirement_ids == []
    )
    assert all(
        file.content_utf8.encode("utf-8") == raw["files"][file.path].encode("utf-8")
        for file in result.files
    )
    assert json.dumps(raw, ensure_ascii=False) == text
    assert (
        request.input_json == base.input_json
        and request.input_artifact_hashes == base.input_artifact_hashes
    )
    status = request.response_schema["properties"]["requirement_status"]
    assert status["required"] == required and set(status["properties"]) == set(required)
    assert status["additionalProperties"] is False
    assert all(
        value == {"type": "string", "enum": ["implemented", "unresolved"]}
        for value in status["properties"].values()
    )
    assert set(request.response_schema["properties"]) == {"files", "requirement_status"}
    assert_strict_objects(request.response_schema)
    validate_generated(result, spec)


@pytest.mark.parametrize(
    "change",
    [
        "missing_feature",
        "missing_rule",
        "unknown_id",
        "invalid_status",
        "boolean_status",
        "old_arrays",
        "traversal",
        "oversize",
    ],
)
def test_p14_rejects_missing_or_invented_statuses_without_defaulting(
    context: FrozenContext, spec: RecoverySpec, change: str
) -> None:
    request = make_request(
        build_request("generator", context, spec, model="offline-model"),
        prompt_version=STATUS_PROMPT_VERSION,
    )
    raw = status_generator(spec)
    if change == "missing_feature":
        del raw["requirement_status"]["cart"]
    elif change == "missing_rule":
        del raw["requirement_status"][spec.business_rules[0].rule_id]
    elif change == "unknown_id":
        raw["requirement_status"]["invented_requirement"] = "implemented"
    elif change == "invalid_status":
        raw["requirement_status"]["cart"] = "Implemented"
    elif change == "boolean_status":
        raw["requirement_status"]["cart"] = True
    elif change == "old_arrays":
        raw = raw_generator(spec)
    elif change == "traversal":
        raw["files"]["generated/../routes.py"] = raw["files"].pop("generated/routes.py")
    else:
        raw["files"]["generated/routes.py"] = "한" * 22000
    text = json.dumps(raw)
    with pytest.raises(GenerationError, match="^INVALID_OUTPUT_SCHEMA$"):
        parse_output(text, GenerationOutput, request)
    assert json.dumps(raw) == text


def test_p14_unresolved_states_are_never_promoted_to_implemented(
    context: FrozenContext, spec: RecoverySpec
) -> None:
    request = make_request(
        build_request("generator", context, spec, model="offline-model"),
        prompt_version=STATUS_PROMPT_VERSION,
    )
    raw = status_generator(spec)
    raw["requirement_status"]["catalog_view"] = "unresolved"
    result = parse_output(json.dumps(raw), GenerationOutput, request)
    assert result.unresolved_requirement_ids == ["catalog_view"]
    assert "catalog_view" not in result.implemented_requirement_ids
    with pytest.raises(GenerationError, match="^UNRESOLVED_REQUIREMENTS$"):
        validate_generated(result, spec)
    raw["requirement_status"] = {
        requirement: "unresolved" for requirement in raw["requirement_status"]
    }
    with pytest.raises(GenerationError, match="^UNRESOLVED_REQUIREMENTS$"):
        parse_output(json.dumps(raw), GenerationOutput, request)


def test_p14_duplicate_status_keys_fail_before_compilation(
    context: FrozenContext, spec: RecoverySpec
) -> None:
    request = make_request(
        build_request("generator", context, spec, model="offline-model"),
        prompt_version=STATUS_PROMPT_VERSION,
    )
    with pytest.raises(GenerationError, match="^DUPLICATE_JSON_KEY$"):
        parse_output(
            '{"requirement_status":{"cart":"implemented","cart":"unresolved"}}',
            GenerationOutput,
            request,
        )


def test_p14_preserves_p13_arrays_and_adds_public_argument_shapes_only(
    context: FrozenContext, spec: RecoverySpec
) -> None:
    base = build_request("generator", context, spec, model="offline-model")
    legacy = make_request(base, prompt_version=ABI_PROMPT_VERSION)
    snapshot, original_hash = legacy.model_dump_json(), legacy.request_sha256
    raw = raw_generator(spec)
    raw["implemented_requirement_ids"] = [rule.rule_id for rule in spec.business_rules]
    result = parse_output(json.dumps(raw), GenerationOutput, legacy)
    assert result.implemented_requirement_ids == raw["implemented_requirement_ids"]
    with pytest.raises(GenerationError, match="^UNRESOLVED_REQUIREMENTS$"):
        validate_generated(result, spec)
    current = make_request(base, prompt_version=STATUS_PROMPT_VERSION)
    assert legacy.model_dump_json() == snapshot and legacy.request_sha256 == original_hash
    assert "implemented_requirement_ids" in legacy.response_schema["properties"]
    assert "requirement_status" not in legacy.response_schema["properties"]
    assert "items: list[OrderItem]" in current.system_prompt
    assert "products: list[CatalogProduct]" in current.system_prompt
    assert "dynamic values are nested in order.fields" in current.system_prompt
    assert "no top-level fields, required_fields or rule_ids" in current.system_prompt
    assert "accepted is true exactly when errors is empty" in current.system_prompt
    assert "1379" not in current.system_prompt
    assert current.input_json == legacy.input_json


@pytest.mark.parametrize("role", ["planner", "test_author", "generator"])
def test_p15_keeps_p14_dto_inputs_and_historical_prompt_bytes(
    context: FrozenContext, spec: RecoverySpec, role: Role
) -> None:
    expected_p14 = {
        "planner": "5ffff0d32230fbbd53e12f506293ac4ddbd36d5a4ab4648e1784161ee9be6e1a",
        "test_author": "b9d4c4fc41fe6ab075e605fa6d957591589a3e6239ff1952dd670450f3640dd1",
        "generator": "a88e0a45b7c349d7a6a210fc8896cc16871a914deff7accba8257b055687d085",
    }
    base = build_request(
        role, context, None if role == "planner" else spec, model="offline-model"
    )
    previous = make_request(base, prompt_version=STATUS_PROMPT_VERSION)
    current = make_request(base, prompt_version=BOUNDED_PROMPT_VERSION)
    assert current.prompt_version == "phase4-v15-bounded-runtime"
    assert hashlib.sha256(previous.system_prompt.encode()).hexdigest() == expected_p14[role]
    assert current.response_schema == previous.response_schema
    assert current.input_json == previous.input_json == base.input_json
    assert current.input_artifact_hashes == previous.input_artifact_hashes
    assert current.request_sha256 != previous.request_sha256
    if role == "generator":
        raw = status_generator(spec)
        compiled = parse_output(json.dumps(raw), GenerationOutput, current)
        assert compiled == parse_output(json.dumps(raw), GenerationOutput, previous)
        assert all(file.content_utf8 == raw["files"][file.path] for file in compiled.files)
        raw["requirement_status"]["catalog_view"] = "unresolved"
        unresolved = parse_output(json.dumps(raw), GenerationOutput, current)
        with pytest.raises(GenerationError, match="^UNRESOLVED_REQUIREMENTS$"):
            validate_generated(unresolved, spec)
    elif role == "test_author":
        raw = author_raw(spec)
        assert parse_output(json.dumps(raw), TestPlan, current) == parse_output(
            json.dumps(raw), TestPlan, previous
        )


def test_p15_public_runtime_guidance_has_no_pack_values_or_private_test_context(
    context: FrozenContext, spec: RecoverySpec
) -> None:
    base = build_request("generator", context, spec, model="offline-model")
    request = make_request(base, prompt_version=BOUNDED_PROMPT_VERSION)
    for phrase in (
        "request['page_id']", "catalog.products is a LIST", "required values for null",
        "^[A-Z][A-Z0-9_]{0,63}$", "fields is a LIST", "required_fields is a LIST",
        "quantity__<product_id>", "No product_id input", "No calls, assignments",
        "next,float,type,print are not", "Write all seven complete allowlisted files yourself",
    ):
        assert phrase in request.system_prompt
    assert "1379" not in request.system_prompt
    assert "dev_a" not in request.system_prompt and "dev_b" not in request.system_prompt
    assert "test_plan" not in json.loads(request.input_json)
    author = make_request(
        build_request("test_author", context, spec, model="offline-model"),
        prompt_version=BOUNDED_PROMPT_VERSION,
    )
    for phrase in (
        "quantity plus enabled", "product_id is NOT a form input", "rule alone",
        "STRICTLY", "same quantities", "required-field absence is null",
    ):
        assert phrase in author.system_prompt
    assert "files" not in json.loads(author.input_json)


@pytest.fixture
def p16_spec(spec: RecoverySpec) -> RecoverySpec:
    """New synthetic P16 fixture; historical model fixtures remain unchanged."""
    data = spec.model_dump(mode="json")
    for rule in data["business_rules"]:
        if rule["kind"] == "min_total":
            rule["parameters"]["min_total_krw"] = 5000
    return RecoverySpec.model_validate_json(json.dumps(data))


def test_p16_action_schema_matches_public_form_and_json_fields(
    context: FrozenContext, p16_spec: RecoverySpec
) -> None:
    base = build_request("test_author", context, p16_spec, model="offline-model")
    old = make_request(base, prompt_version=BOUNDED_PROMPT_VERSION)
    request = make_request(base)
    assert request.prompt_version == "phase4-v16-authored-contracts"
    properties = request.response_schema["properties"]
    def fields(node: dict[str, Any]) -> set[str]:
        return set(node["properties"]["contains_field_names"]["items"]["enum"])
    assert fields(properties["catalog"]) == {"product_id", "name", "price_krw", "available"}
    assert fields(properties["cart"]) == {"quantity", "pickup_time", "allergy_memo"}
    confirmation = properties["confirmation"]["properties"]["contains_field_names"]
    assert confirmation["minItems"] == confirmation["maxItems"] == 0
    assert fields(properties["valid_order"]["properties"]["expected"]) == {
        "order_ref", "idempotency_key", "request_digest", "total_amount_krw", "status", "replayed",
    }
    assert request.input_json == old.input_json
    assert "product_id" in old.response_schema["properties"]["cart"]["properties"]["contains_field_names"]["items"]["enum"]
    assert_strict_objects(request.response_schema)


def test_p16_case_schemas_bind_only_public_required_types_and_preserve_bounds(
    context: FrozenContext, p16_spec: RecoverySpec
) -> None:
    data = p16_spec.model_dump(mode="json")
    data["order_fields"][1]["max_length"] = 57
    typed = RecoverySpec.model_validate_json(json.dumps(data))
    base = build_request("test_author", context, typed, model="offline-model")
    request = make_request(base)
    properties = request.response_schema["properties"]
    valid = properties["valid_order"]["properties"]["request"]
    dynamic = valid["properties"]["fields"]["properties"]
    assert dynamic["pickup_time"]["type"] == "string" and "anyOf" not in dynamic["pickup_time"]
    assert dynamic["table_number"] == {"type": "null"}
    assert dynamic["allergy_memo"]["anyOf"][0]["maxLength"] == 57
    rejected = properties["rule_rejections"]["properties"]
    required = rejected["required_pickup_time"]["properties"]["request"]["properties"]["fields"]["properties"]
    minimum = rejected["min_total"]["properties"]["request"]["properties"]["fields"]["properties"]
    assert required["pickup_time"] == {"type": "null"}
    assert minimum["pickup_time"] == dynamic["pickup_time"]
    for case in [valid, *(row["properties"]["request"] for row in rejected.values())]:
        # No product/quantity/price answer is chosen or inserted by schema narrowing.
        assert case["properties"]["items"] == base.response_schema["$defs"]["TestRequest"]["properties"]["items"]
        assert case["properties"]["customer_alias"] == base.response_schema["$defs"]["TestRequest"]["properties"]["customer_alias"]


@pytest.mark.parametrize("fault", ["cart_json_field", "wrong_minimum", "missing_other_required"])
def test_p16_rejects_unchanged_semantically_invalid_model_cases(
    context: FrozenContext, p16_spec: RecoverySpec, fault: str
) -> None:
    base = build_request("test_author", context, p16_spec, model="offline-model")
    request = make_request(base)
    raw = author_raw(p16_spec)
    if fault == "cart_json_field":
        raw["cart"]["contains_field_names"] = ["product_id"]
    elif fault == "wrong_minimum":
        raw["rule_rejections"]["min_total"]["request"]["items"] = [
            {"product_id": "rice", "quantity": 1},
        ]
    else:
        raw["rule_rejections"]["min_total"]["request"]["fields"]["pickup_time"] = None
    text = json.dumps(raw)
    with pytest.raises(GenerationError, match="^AUTHORED_CONTRACT_INCONSISTENT$"):
        parse_output(text, TestPlan, request)
    assert json.dumps(raw) == text
    # P15 replay semantics still accept that same historical DTO without a repair.
    old = make_request(base, prompt_version=BOUNDED_PROMPT_VERSION)
    assert parse_output(text, TestPlan, old).cases


def test_p16_passes_consistent_model_cases_without_rewriting_values(
    context: FrozenContext, p16_spec: RecoverySpec
) -> None:
    base = build_request("test_author", context, p16_spec, model="offline-model")
    request = make_request(base)
    raw = author_raw(p16_spec)
    text = json.dumps(raw)
    result = parse_output(text, TestPlan, request)
    assert result == parse_output(text, TestPlan, make_request(base, prompt_version=BOUNDED_PROMPT_VERSION))
    assert json.dumps(raw) == text
    generator = make_request(build_request("generator", context, p16_spec, model="offline-model"))
    for phrase in ("list-to-map syntax", "No [attribute] selectors", "quantity__{{", "INSIDE context.fields"):
        assert phrase in generator.system_prompt
    assert all(
        term not in generator.system_prompt for term in ("5000", "'rice'", '"rice"', "Synthetic rice")
    )


@pytest.mark.parametrize("role", ["planner", "test_author", "generator"])
def test_p20_changes_only_versioned_inference_policy_not_model_inputs_or_scaffold(
    context: FrozenContext, p16_spec: RecoverySpec, role: Role
) -> None:
    from apps.control_plane.generation.ollama import local_settings

    base = build_request(role, context, None if role == "planner" else p16_spec,
        model="qwen3.5:4b-q4_K_M")
    old = make_request(base, prompt_version=THINKING_EVIDENCE_PROMPT_VERSION)
    new = make_request(base, prompt_version=NONTHINKING_EVIDENCE_PROMPT_VERSION)
    assert old.system_prompt == new.system_prompt
    assert old.input_json == new.input_json and old.response_schema == new.response_schema
    assert old.input_artifact_hashes == new.input_artifact_hashes
    old_settings, new_settings = local_settings(old), local_settings(new)
    assert old_settings.pop("think") is True
    assert new_settings.pop("think") is False
    assert old_settings == new_settings


@pytest.mark.parametrize("role", ["planner", "test_author", "generator"])
def test_p21_preserves_p20_contracts_and_limits_public_feedback_to_author(
    context: FrozenContext, p16_spec: RecoverySpec, role: Role
) -> None:
    base = build_request(role, context, None if role == "planner" else p16_spec, model="offline-model")
    original = base.model_dump_json()
    previous = make_request(base, prompt_version=NONTHINKING_EVIDENCE_PROMPT_VERSION)
    current = make_request(base, prompt_version=PUBLIC_FEEDBACK_PROMPT_VERSION)
    assert PROMPT_VERSION == "phase4-v16-authored-contracts"
    assert current.response_schema == previous.response_schema
    assert current.input_artifact_hashes == previous.input_artifact_hashes
    assert current.request_sha256 != previous.request_sha256
    payload = json.loads(current.input_json)
    if role == "test_author":
        assert payload.pop("public_consistency_feedback") == []
        assert payload.pop("public_catalog_prices_krw") == {
            product.product_id: product.price_krw for product in context.catalog.products
        }
        assert payload == json.loads(previous.input_json)
        assert current.system_prompt == (
            ROOT / "prompts/phase4/test_author_feedback_compact.md"
        ).read_text("utf-8")
        assert "host never repairs" in current.system_prompt
        assert "6500" not in current.system_prompt and "5000" not in current.system_prompt
    else:
        assert current.input_json == previous.input_json
        assert current.system_prompt == previous.system_prompt
        assert "public_consistency_feedback" not in payload
        assert "public_catalog_prices_krw" not in payload
    assert base.model_dump_json() == original


@pytest.mark.parametrize("version", [
    PUBLIC_SCAFFOLD_VERSION, ITEM_ABI_PROMPT_VERSION,
    THINKING_EVIDENCE_PROMPT_VERSION, NONTHINKING_EVIDENCE_PROMPT_VERSION,
    PUBLIC_FEEDBACK_PROMPT_VERSION,
])
@pytest.mark.parametrize("role", ["planner", "test_author", "generator"])
def test_p21_feedback_cannot_enter_other_versions_or_role_contexts(
    context: FrozenContext, p16_spec: RecoverySpec, version: str, role: Role
) -> None:
    base = build_request(role, context, None if role == "planner" else p16_spec, model="offline-model")
    facts = [{"case_id": "compact_rule_02", "observed_total_krw": 6500}]
    if version == PUBLIC_FEEDBACK_PROMPT_VERSION and role == "test_author":
        request = make_request(base, prompt_version=version, public_feedback=facts)
        payload = json.loads(request.input_json)
        assert payload["public_consistency_feedback"] == facts
        facts[0]["observed_total_krw"] = 1
        assert json.loads(request.input_json)["public_consistency_feedback"][0]["observed_total_krw"] == 6500
    else:
        with pytest.raises(GenerationError, match="^COMPACT_PROFILE_MISMATCH$"):
            make_request(base, prompt_version=version, public_feedback=facts)
        assert make_request(base, prompt_version=version, public_feedback=[]).input_json == make_request(
            base, prompt_version=version,
        ).input_json


@pytest.mark.parametrize("feedback", [{}, "feedback", [1], [None], ["text"]])
def test_p21_feedback_shape_is_checked_before_building_request(
    context: FrozenContext, p16_spec: RecoverySpec, feedback: Any
) -> None:
    base = build_request("test_author", context, p16_spec, model="offline-model")
    with pytest.raises(GenerationError, match="^COMPACT_PROFILE_MISMATCH$"):
        make_request(base, prompt_version=PUBLIC_FEEDBACK_PROMPT_VERSION, public_feedback=feedback)


def test_p21_public_feedback_does_not_bypass_request_size_bound(
    context: FrozenContext, p16_spec: RecoverySpec
) -> None:
    base = build_request("test_author", context, p16_spec, model="offline-model")
    with pytest.raises(GenerationError, match="^REQUEST_TOO_LARGE$"):
        make_request(base, prompt_version=PUBLIC_FEEDBACK_PROMPT_VERSION,
            public_feedback=[{"fact": "x" * 131072}])


def test_p21_rejects_unchanged_bad_plan_and_explains_only_public_arithmetic(
    context: FrozenContext, p16_spec: RecoverySpec
) -> None:
    base = build_request("test_author", context, p16_spec, model="offline-model")
    request = make_request(base, prompt_version=PUBLIC_FEEDBACK_PROMPT_VERSION)
    raw = author_raw(p16_spec)
    raw["rule_rejections"]["min_total"]["request"]["items"] = [
        {"product_id": "rice", "quantity": 1},
    ]
    text = json.dumps(raw)
    with pytest.raises(GenerationError, match="^AUTHORED_CONTRACT_INCONSISTENT$"):
        parse_output(text, TestPlan, request)
    feedback = feedback_from_author_output(text, request)
    assert len(feedback) == 1
    fact = feedback[0]
    assert set(fact) == {
        "case_id", "action", "error_code", "intended_rule_ids", "observed_total_krw",
        "actual_violated_rule_ids", "field_errors", "core_error",
    }
    assert fact["observed_total_krw"] == next(
        product.price_krw for product in context.catalog.products if product.product_id == "rice"
    )
    assert fact["intended_rule_ids"] == ["min_total"]
    assert fact["actual_violated_rule_ids"] == []
    assert "P12_PRIVATE_MODEL" not in json.dumps(feedback)
    assert not {"request", "expected", "items", "quantity", "corrected_payload"} & set(fact)
    assert json.dumps(raw) == text
    retry = make_request(base, prompt_version=PUBLIC_FEEDBACK_PROMPT_VERSION, public_feedback=feedback)
    assert json.loads(retry.input_json)["public_consistency_feedback"] == feedback
    with pytest.raises(GenerationError, match="^AUTHORED_CONTRACT_INCONSISTENT$"):
        parse_output(text, TestPlan, retry)


def test_p21_valid_author_plan_and_raw_values_are_preserved(
    context: FrozenContext, p16_spec: RecoverySpec
) -> None:
    request = make_request(
        build_request("test_author", context, p16_spec, model="offline-model"),
        prompt_version=PUBLIC_FEEDBACK_PROMPT_VERSION,
    )
    raw = author_raw(p16_spec)
    text = json.dumps(raw)
    plan = parse_output(text, TestPlan, request)
    assert feedback_from_author_output(text, request) == []
    assert plan.cases[3].request is not None
    assert plan.cases[3].request.model_dump(mode="json") == raw["valid_order"]["request"]
    assert plan.cases[3].expected.model_dump(mode="json") == raw["valid_order"]["expected"]
    assert json.dumps(raw) == text


@pytest.mark.parametrize("role", ["planner", "test_author", "generator"])
def test_p21_feedback_decoder_is_version_and_role_scoped(
    context: FrozenContext, p16_spec: RecoverySpec, role: Role
) -> None:
    request = make_request(
        build_request(role, context, None if role == "planner" else p16_spec, model="offline-model"),
        prompt_version=NONTHINKING_EVIDENCE_PROMPT_VERSION,
    )
    with pytest.raises(GenerationError, match="^COMPACT_PROFILE_MISMATCH$"):
        feedback_from_author_output("{}", request)
    if role != "test_author":
        current = make_request(
            build_request(role, context, None if role == "planner" else p16_spec, model="offline-model"),
            prompt_version=PUBLIC_FEEDBACK_PROMPT_VERSION,
        )
        with pytest.raises(GenerationError, match="^COMPACT_PROFILE_MISMATCH$"):
            feedback_from_author_output("{}", current)


def test_p21_feedback_decoder_rejects_structurally_invalid_plan_without_repair(
    context: FrozenContext, p16_spec: RecoverySpec
) -> None:
    request = make_request(
        build_request("test_author", context, p16_spec, model="offline-model"),
        prompt_version=PUBLIC_FEEDBACK_PROMPT_VERSION,
    )
    raw = author_raw(p16_spec)
    raw["valid_order"]["expected"]["status"] = 422
    text = json.dumps(raw)
    with pytest.raises(GenerationError, match="^INVALID_OUTPUT_SCHEMA$"):
        feedback_from_author_output(text, request)
    assert json.dumps(raw) == text


@pytest.fixture
def p22_context(context: FrozenContext) -> FrozenContext:
    """Extra unavailable product in a synthetic public catalog, never model output repair."""
    data = context.catalog.model_dump(mode="json", exclude={"sha256"})
    data["products"].append({
        "product_id": "unavailable", "name": "Unavailable fixture", "price_krw": 1,
        "available": False,
    })
    data["sha256"] = hashlib.sha256(json_bytes(data)).hexdigest()
    return replace(context, catalog=CatalogSnapshot.model_validate_json(json_bytes(data)))


@pytest.mark.parametrize("role", ["planner", "test_author", "generator"])
def test_p22_changes_only_author_prompt_and_item_scope(
    p22_context: FrozenContext, p16_spec: RecoverySpec, role: Role
) -> None:
    base = build_request(role, p22_context, None if role == "planner" else p16_spec, model="offline-model")
    previous = make_request(base, prompt_version=PUBLIC_FEEDBACK_PROMPT_VERSION)
    current = make_request(base, prompt_version=SINGLE_ITEM_TESTS_PROMPT_VERSION)
    assert PROMPT_VERSION == "phase4-v16-authored-contracts"
    assert current.input_json == previous.input_json
    assert current.input_artifact_hashes == previous.input_artifact_hashes
    if role != "test_author":
        assert current.system_prompt == previous.system_prompt
        assert current.response_schema == previous.response_schema
        return
    assert current.system_prompt == (
        ROOT / "prompts/phase4/test_author_single_item_compact.md"
    ).read_text("utf-8")
    assert all(phrase in current.system_prompt for phrase in (
        "EXACTLY ONE", "DO NOT need to include every", "prices 7 and 60", "minimum is 50",
        "quantity8 gives total56", "exactly equal", "Do NOT copy cheap/costly",
        "multi-item orders", "host never repairs",
    ))
    assert all(term not in current.system_prompt for term in (
        "5000", "6500", "'rice'", '"rice"', "'tea'", '"tea"', "dev_a", "dev_b",
    ))
    old, new = previous.response_schema, current.response_schema
    for name in ("catalog", "cart", "confirmation"):
        assert old["properties"][name] == new["properties"][name]
    pairs = [
        (old["properties"]["valid_order"], new["properties"]["valid_order"]),
        *((old["properties"]["rule_rejections"]["properties"][key], value)
            for key, value in new["properties"]["rule_rejections"]["properties"].items()),
    ]
    for old_case, new_case in pairs:
        assert old_case["properties"]["expected"] == new_case["properties"]["expected"]
        old_request, new_request = old_case["properties"]["request"], new_case["properties"]["request"]
        assert old_request["properties"]["fields"] == new_request["properties"]["fields"]
        items = new_request["properties"]["items"]
        assert items["minItems"] == items["maxItems"] == 1
        item = items["items"]["properties"]
        assert item["product_id"]["enum"] == ["rice", "tea"]
        assert item["quantity"]["minimum"] == 1 and item["quantity"]["maximum"] == 99
    assert old["$defs"] == new["$defs"]
    assert new["properties"]["rule_rejections"]["required"] == [r.rule_id for r in p16_spec.business_rules]


@pytest.mark.parametrize("case_id", ["valid_order", "min_total", "required_pickup_time"])
@pytest.mark.parametrize("fault", ["empty", "multi", "zero", "100", "unknown", "unavailable"])
def test_p22_parser_and_feedback_reject_out_of_scope_items_without_repair(
    p22_context: FrozenContext, p16_spec: RecoverySpec, case_id: str, fault: str
) -> None:
    request = make_request(
        build_request("test_author", p22_context, p16_spec, model="offline-model"),
        prompt_version=SINGLE_ITEM_TESTS_PROMPT_VERSION,
    )
    raw = author_raw(p16_spec)
    case = raw["valid_order"] if case_id == "valid_order" else raw["rule_rejections"][case_id]
    if fault == "empty":
        case["request"]["items"] = []
    elif fault == "multi":
        case["request"]["items"] = [{"product_id": "rice", "quantity": 1}, {"product_id": "tea", "quantity": 1}]
    else:
        case["request"]["items"] = [{
            "product_id": fault if fault in {"unknown", "unavailable"} else "rice",
            "quantity": 0 if fault == "zero" else 100 if fault == "100" else 1,
        }]
    text = json.dumps(raw)
    with pytest.raises(GenerationError, match="^INVALID_OUTPUT_SCHEMA$"):
        parse_output(text, TestPlan, request)
    with pytest.raises(GenerationError, match="^INVALID_OUTPUT_SCHEMA$"):
        feedback_from_author_output(text, request)
    assert json.dumps(raw) == text


@pytest.mark.parametrize("product,quantity", [("rice", 1), ("tea", 4), ("rice", 99)])
def test_p22_model_still_chooses_available_product_and_quantity(
    p22_context: FrozenContext, p16_spec: RecoverySpec, product: str, quantity: int
) -> None:
    base = build_request("test_author", p22_context, p16_spec, model="offline-model")
    request = make_request(base, prompt_version=SINGLE_ITEM_TESTS_PROMPT_VERSION)
    raw = author_raw(p16_spec)
    raw["valid_order"]["request"]["items"] = [{"product_id": product, "quantity": quantity}]
    text = json.dumps(raw)
    plan = parse_output(text, TestPlan, request)
    assert len(plan.cases) == 4 + len(p16_spec.business_rules)
    assert plan.cases[3].request is not None
    assert plan.cases[3].request.model_dump(mode="json") == raw["valid_order"]["request"]
    assert feedback_from_author_output(text, request) == []
    assert json.dumps(raw) == text


def test_p22_keeps_public_feedback_and_consistency_rejection(
    p22_context: FrozenContext, p16_spec: RecoverySpec
) -> None:
    base = build_request("test_author", p22_context, p16_spec, model="offline-model")
    first = make_request(base, prompt_version=SINGLE_ITEM_TESTS_PROMPT_VERSION)
    raw = author_raw(p16_spec)
    raw["rule_rejections"]["min_total"]["request"]["items"] = [{"product_id": "rice", "quantity": 1}]
    text = json.dumps(raw)
    with pytest.raises(GenerationError, match="^AUTHORED_CONTRACT_INCONSISTENT$"):
        parse_output(text, TestPlan, first)
    feedback = feedback_from_author_output(text, first)
    assert len(feedback) == 1 and feedback[0]["observed_total_krw"] == 5000
    retry = make_request(base, prompt_version=SINGLE_ITEM_TESTS_PROMPT_VERSION, public_feedback=feedback)
    assert json.loads(retry.input_json)["public_consistency_feedback"] == feedback
    with pytest.raises(GenerationError, match="^AUTHORED_CONTRACT_INCONSISTENT$"):
        parse_output(text, TestPlan, retry)
    assert json.dumps(raw) == text


def test_p22_does_not_reinterpret_p21_multi_item_case_or_real_order_contract(
    context: FrozenContext, p16_spec: RecoverySpec
) -> None:
    base = build_request("test_author", context, p16_spec, model="offline-model")
    old = make_request(base, prompt_version=PUBLIC_FEEDBACK_PROMPT_VERSION)
    new = make_request(base, prompt_version=SINGLE_ITEM_TESTS_PROMPT_VERSION)
    raw = author_raw(p16_spec)
    raw["valid_order"]["request"]["items"] = [{"product_id": "rice", "quantity": 1}, {"product_id": "tea", "quantity": 1}]
    text = json.dumps(raw)
    assert parse_output(text, TestPlan, old).cases[3].request is not None
    with pytest.raises(GenerationError, match="^INVALID_OUTPUT_SCHEMA$"):
        parse_output(text, TestPlan, new)
    actual = dict(raw["valid_order"]["request"])
    actual.pop("key_label")
    actual.update(schema_version="1.0", catalog_version=context.catalog.catalog_version)
    assert len(CanonicalOrderRequest.model_validate_json(json_bytes(actual)).items) == 2
    assert TestRequest.model_json_schema()["properties"]["items"]["maxItems"] == 21
    assert CanonicalOrderRequest.model_json_schema()["properties"]["items"]["maxItems"] == 20
    assert json.dumps(raw) == text


def test_p22_no_available_catalog_product_stops_before_model_request(
    p22_context: FrozenContext, p16_spec: RecoverySpec
) -> None:
    data = p22_context.catalog.model_dump(mode="json", exclude={"sha256"})
    for product in data["products"]:
        product["available"] = False
    data["sha256"] = hashlib.sha256(json_bytes(data)).hexdigest()
    changed = replace(p22_context, catalog=CatalogSnapshot.model_validate_json(json_bytes(data)))
    base = build_request("test_author", changed, p16_spec, model="offline-model")
    with pytest.raises(GenerationError, match="^COMPACT_PROFILE_MISMATCH$"):
        make_request(base, prompt_version=SINGLE_ITEM_TESTS_PROMPT_VERSION)


@pytest.mark.parametrize("role", ["planner", "test_author", "generator"])
def test_p23_only_wraps_model_authored_cases_and_native_order_is_calculator_first(
    p22_context: FrozenContext, p16_spec: RecoverySpec, role: Role
) -> None:
    base = build_request(role, p22_context, None if role == "planner" else p16_spec, model="offline-model")
    previous = make_request(base, prompt_version=SINGLE_ITEM_TESTS_PROMPT_VERSION)
    current = make_request(base, prompt_version=CALCULATED_TESTS_PROMPT_VERSION)
    assert PROMPT_VERSION == "phase4-v16-authored-contracts"
    assert current.input_json == previous.input_json
    assert current.input_artifact_hashes == previous.input_artifact_hashes
    if role != "test_author":
        assert current.system_prompt == previous.system_prompt
        assert current.response_schema == previous.response_schema
        return
    assert current.system_prompt == (ROOT / "prompts/phase4/test_author_calculated_compact.md").read_text("utf-8")
    assert "calculator facts, not reasoning prose" in current.system_prompt
    assert all(term not in current.system_prompt for term in (
        "5000", "6500", "'rice'", '"rice"', "'tea'", '"tea"', "dev_a", "dev_b",
    ))
    old, encoded = previous.response_schema, json.loads(json_bytes(current.response_schema))
    assert old["$defs"] == encoded["$defs"]
    for key in ("catalog", "cart", "confirmation"):
        assert old["properties"][key] == encoded["properties"][key]
    wrappers = [(encoded["properties"]["valid_order"], old["properties"]["valid_order"])]
    wrappers.extend(
        (value, old["properties"]["rule_rejections"]["properties"][key])
        for key, value in encoded["properties"]["rule_rejections"]["properties"].items()
    )
    for wrapper, original_case in wrappers:
        assert list(wrapper["properties"]) == ["a_check", "b_case"]
        assert wrapper["properties"]["b_case"] == original_case
        facts = wrapper["properties"]["a_check"]["properties"]
        assert list(facts) == [
            "a_product_id", "b_quantity", "c_unit_price_krw", "d_total_krw", "e_violated_rule_ids",
        ]
        assert facts["a_product_id"]["enum"] == ["rice", "tea"]
        assert facts["b_quantity"]["minimum"] == 1 and facts["b_quantity"]["maximum"] == 99
        assert "enum" not in facts["c_unit_price_krw"] and "const" not in facts["c_unit_price_krw"]
        assert "enum" not in facts["d_total_krw"] and "const" not in facts["d_total_krw"]
        assert set(facts["e_violated_rule_ids"]["items"]["enum"]) == {rule.rule_id for rule in p16_spec.business_rules}


def test_p23_compiles_only_unchanged_model_cases_after_calculation_checks(
    p22_context: FrozenContext, p16_spec: RecoverySpec
) -> None:
    base = build_request("test_author", p22_context, p16_spec, model="offline-model")
    old = make_request(base, prompt_version=SINGLE_ITEM_TESTS_PROMPT_VERSION)
    new = make_request(base, prompt_version=CALCULATED_TESTS_PROMPT_VERSION)
    previous = author_raw(p16_spec)
    raw = calculated_author_raw(p16_spec, p22_context.catalog, previous)
    text = json.dumps(raw)
    result = parse_output(text, TestPlan, new)
    assert result == parse_output(json.dumps(previous), TestPlan, old)
    assert len(result.cases) == 4 + len(p16_spec.business_rules)
    assert feedback_from_author_output(text, new) == []
    assert "a_check" not in result.model_dump_json() and "b_case" not in result.model_dump_json()
    assert json.dumps(raw) == text


@pytest.mark.parametrize("slot", ["valid_order", "min_total", "required_pickup_time"])
@pytest.mark.parametrize("fault", ["item", "quantity", "price", "total", "violations", "duplicates"])
def test_p23_false_calculator_facts_are_rejected_with_bounded_public_feedback(
    p22_context: FrozenContext, p16_spec: RecoverySpec, slot: str, fault: str
) -> None:
    request = make_request(
        build_request("test_author", p22_context, p16_spec, model="offline-model"),
        prompt_version=CALCULATED_TESTS_PROMPT_VERSION,
    )
    raw = calculated_author_raw(p16_spec, p22_context.catalog)
    case = raw["valid_order"] if slot == "valid_order" else raw["rule_rejections"][slot]
    check = case["a_check"]
    if fault == "item":
        check["a_product_id"] = "tea" if check["a_product_id"] == "rice" else "rice"
    elif fault == "quantity":
        check["b_quantity"] += 1
    elif fault == "price":
        check["c_unit_price_krw"] += 1
    elif fault == "total":
        check["d_total_krw"] += 1
    elif fault == "violations":
        check["e_violated_rule_ids"] = [] if check["e_violated_rule_ids"] else ["min_total"]
    else:
        rule = (check["e_violated_rule_ids"] or ["min_total"])[0]
        check["e_violated_rule_ids"] = [rule, rule]
    text = json.dumps(raw)
    with pytest.raises(GenerationError, match="^AUTHORED_CONTRACT_INCONSISTENT$"):
        parse_output(text, TestPlan, request)
    facts = feedback_from_author_output(text, request)
    assert len(facts) == 1
    assert set(facts[0]) == {
        "case_id", "action", "error_code", "intended_rule_ids", "observed_total_krw",
        "actual_violated_rule_ids", "field_errors", "core_error",
    }
    assert len(json_bytes(facts)) <= 65536
    item = case["b_case"]["request"]["items"][0]
    prices = {product.product_id: product.price_krw for product in p22_context.catalog.products}
    assert facts[0]["observed_total_krw"] == prices[item["product_id"]] * item["quantity"]
    assert not {"request", "expected", "items", "quantity", "product_id", "corrected_payload"} & set(facts[0])
    assert json.dumps(raw) == text


def test_p23_truthful_worksheet_does_not_override_bad_case_assertions(
    p22_context: FrozenContext, p16_spec: RecoverySpec
) -> None:
    request = make_request(
        build_request("test_author", p22_context, p16_spec, model="offline-model"),
        prompt_version=CALCULATED_TESTS_PROMPT_VERSION,
    )
    previous = author_raw(p16_spec)
    previous["rule_rejections"]["min_total"]["request"]["items"] = [{"product_id": "rice", "quantity": 1}]
    raw = calculated_author_raw(p16_spec, p22_context.catalog, previous)
    assert raw["rule_rejections"]["min_total"]["a_check"]["e_violated_rule_ids"] == []
    text = json.dumps(raw)
    with pytest.raises(GenerationError, match="^AUTHORED_CONTRACT_INCONSISTENT$"):
        parse_output(text, TestPlan, request)
    assert feedback_from_author_output(text, request)
    assert json.dumps(raw) == text


def test_p23_does_not_reinterpret_p22_raw_protocol(
    p22_context: FrozenContext, p16_spec: RecoverySpec
) -> None:
    base = build_request("test_author", p22_context, p16_spec, model="offline-model")
    old = make_request(base, prompt_version=SINGLE_ITEM_TESTS_PROMPT_VERSION)
    new = make_request(base, prompt_version=CALCULATED_TESTS_PROMPT_VERSION)
    plain = json.dumps(author_raw(p16_spec))
    wrapped = json.dumps(calculated_author_raw(p16_spec, p22_context.catalog))
    assert parse_output(plain, TestPlan, old)
    with pytest.raises(GenerationError, match="^INVALID_OUTPUT_SCHEMA$"):
        parse_output(plain, TestPlan, new)
    with pytest.raises(GenerationError, match="^INVALID_OUTPUT_SCHEMA$"):
        parse_output(wrapped, TestPlan, old)


@pytest.mark.parametrize(
    "version", [PUBLIC_SCAFFOLD_VERSION, ITEM_ABI_PROMPT_VERSION, THINKING_EVIDENCE_PROMPT_VERSION, NONTHINKING_EVIDENCE_PROMPT_VERSION, PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION]
)
def test_p17_fixes_only_public_framework_and_keeps_business_source_model_authored(
    context: FrozenContext, spec: RecoverySpec, version: str
) -> None:
    from apps.control_plane.generation.public_framework import SCAFFOLD_FILES
    from packages.security.html_policy import (
        check_css_source,
        check_template_html,
        validate_template_source,
    )

    base = build_request("generator", context, spec, model="offline-model")
    request = make_request(base, prompt_version=version)
    payload = json.loads(request.input_json)
    assert payload["public_framework"] == SCAFFOLD_FILES
    assert payload["recovery_spec"] == json.loads(base.input_json)["recovery_spec"]
    definitions = request.response_schema["$defs"]["_Files"]["properties"]
    for name, content in SCAFFOLD_FILES.items():
        assert definitions[name]["enum"] == [content]
        if name.endswith(".html"):
            validate_template_source(content)
            check_template_html(content)
        else:
            check_css_source(content)
        assert all(term not in content for term in ("5000", "pickup_time", "table_number", "allergy_memo"))
    for name in ("generated/routes.py", "generated/validation.py", "generated/mapping.json"):
        assert "enum" not in definitions[name]
    raw = status_generator(spec)
    raw["files"].update(SCAFFOLD_FILES)
    text = json.dumps(raw, ensure_ascii=False)
    result = parse_output(text, GenerationOutput, request)
    assert {source.path: source.content_utf8 for source in result.files} == raw["files"]
    raw["files"]["generated/static/generated.css"] += "body{color:red;}"
    changed = json.dumps(raw)
    with pytest.raises(GenerationError, match="^GENERATED_FRAMEWORK_MISMATCH$"):
        parse_output(changed, GenerationOutput, request)
    assert json.dumps(raw) == changed


@pytest.mark.parametrize("role", ["planner", "test_author", "generator"])
def test_p18_is_opt_in_and_preserves_p17_inputs_schemas_and_framework(
    context: FrozenContext, p16_spec: RecoverySpec, role: Role
) -> None:
    base = build_request(role, context, None if role == "planner" else p16_spec, model="offline-model")
    previous = make_request(base, prompt_version=PUBLIC_SCAFFOLD_VERSION)
    current = make_request(base, prompt_version=ITEM_ABI_PROMPT_VERSION)
    assert make_request(base).prompt_version == PROMPT_VERSION == "phase4-v16-authored-contracts"
    assert current.prompt_version == "phase4-v18-item-abi"
    assert current.input_json == previous.input_json
    assert current.input_artifact_hashes == previous.input_artifact_hashes
    assert current.response_schema == previous.response_schema
    assert current.request_sha256 != previous.request_sha256
    assert hashlib.sha256((ROOT / "prompts/phase4/generator_scaffold_compact.md").read_bytes()).hexdigest() == "003de5e0fd6fb5c8c68d7a25d86f31e7f8ad8699f7b006c19c50aa5417c061e5"
    assert hashlib.sha256((ROOT / "apps/control_plane/generation/public_framework.py").read_bytes()).hexdigest() == "0a32d6f0cf4002c0799c012d85d9fe91e6f10b41dfeaeea639ca2a1c1ac0f88d"
    if role != "generator":
        assert current.system_prompt == previous.system_prompt
    if role == "test_author":
        text = json.dumps(author_raw(p16_spec))
        assert parse_output(text, TestPlan, current) == parse_output(text, TestPlan, previous)


def test_p18_public_two_list_examples_do_not_supply_business_answers(
    context: FrozenContext, p16_spec: RecoverySpec
) -> None:
    base = build_request("generator", context, p16_spec, model="offline-model")
    request = make_request(base, prompt_version=ITEM_ABI_PROMPT_VERSION)
    for phrase in (
        "these TWO values are LISTS", "for item in order['items']:",
        "pid = item['product_id']", "quantity = item['quantity']",
        "{p['product_id']: p for p in catalog['products']}",
        "Reject any non-null", "EXCLUDED field", "No top-level required_fields",
    ):
        assert phrase in request.system_prompt
    assert all(term not in request.system_prompt for term in ("5000", "'rice'", '"tea"', "dev_a", "dev_b", "qwen"))
    payload = json.loads(request.input_json)
    assert "test_plan" not in payload and "human_oracle" not in payload
    assert set(payload["public_framework"]) == {
        "generated/templates/index.html", "generated/templates/checkout.html",
        "generated/templates/confirmation.html", "generated/static/generated.css",
    }
    raw = status_generator(p16_spec)
    raw["files"].update(payload["public_framework"])
    text = json.dumps(raw, ensure_ascii=False)
    result = parse_output(text, GenerationOutput, request)
    assert {file.path: file.content_utf8 for file in result.files} == raw["files"]
    assert json.dumps(raw, ensure_ascii=False) == text


@pytest.mark.parametrize("role", ["planner", "test_author", "generator"])
def test_p19_changes_only_planner_guidance_and_keeps_p18_contracts(
    context: FrozenContext, p16_spec: RecoverySpec, role: Role
) -> None:
    base = build_request(role, context, None if role == "planner" else p16_spec, model="offline-model")
    previous = make_request(base, prompt_version=ITEM_ABI_PROMPT_VERSION)
    current = make_request(base, prompt_version=THINKING_EVIDENCE_PROMPT_VERSION)
    assert PROMPT_VERSION == "phase4-v16-authored-contracts"
    assert current.prompt_version == "phase4-v19-thinking-evidence"
    assert current.input_json == previous.input_json
    assert current.input_artifact_hashes == previous.input_artifact_hashes
    assert current.response_schema == previous.response_schema
    assert current.request_sha256 != previous.request_sha256
    assert hashlib.sha256((ROOT / "prompts/phase4/generator_item_abi_compact.md").read_bytes()).hexdigest() == "e248ca2206db037de7ddc241ee030239afd54bc8b94aa3fa735191a9adcbfa12"
    if role == "planner":
        assert hashlib.sha256(previous.system_prompt.encode()).hexdigest() == "5ffff0d32230fbbd53e12f506293ac4ddbd36d5a4ab4648e1784161ee9be6e1a"
        assert current.system_prompt.startswith((ROOT / "prompts/phase4/planner_compact.md").read_text("utf-8"))
        for phrase in ("literal feature IDs", "DIRECT support evidence", "SAME exact", "not the host", "genuine conflicts"):
            assert phrase in current.system_prompt
        decision = current.response_schema["$defs"]["_FeatureDecision"]["properties"]["supported"]
        assert decision["type"] == "boolean" and "enum" not in decision
    else:
        assert current.system_prompt == previous.system_prompt


@pytest.mark.parametrize("version", [
    THINKING_EVIDENCE_PROMPT_VERSION, NONTHINKING_EVIDENCE_PROMPT_VERSION,
    PUBLIC_FEEDBACK_PROMPT_VERSION,
    SINGLE_ITEM_TESTS_PROMPT_VERSION,
])
@pytest.mark.parametrize("unsupported", [None, "cart", "order_submit", "order_confirmation"])
def test_p19_literal_feature_citations_do_not_override_model_decisions(
    context: FrozenContext, unsupported: str | None, version: str
) -> None:
    lines = context.content["service.md"].splitlines()
    lines[1] = "Features: catalog_view, cart, order_submit, order_confirmation."
    changed = with_source_text(context, "service.md", "\n".join(lines) + "\n")
    request = make_request(
        build_request("planner", changed, model="offline-model"),
        prompt_version=version,
    )
    raw = raw_planner(changed)
    if unsupported is not None:
        raw["features"][unsupported]["supported"] = False
    text = json.dumps(raw)
    if unsupported is not None:
        with pytest.raises(GenerationError, match="^BLOCKING_UNKNOWN$"):
            parse_output(text, RecoverySpec, request)
    else:
        result = parse_output(text, RecoverySpec, request)
        assert {f.feature_id for f in result.features} == set(raw["features"])
        assert all(f.evidence_refs[0].quote == lines[1] for f in result.features)
        assert {f.evidence_refs[0].locator for f in result.features} == {"lines:2-2"}
    assert json.dumps(raw) == text
