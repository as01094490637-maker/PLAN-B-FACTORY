"""Fixed ABI DTO checks only; no worker, scanner, generated source or model execution."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from apps.generated_runtime.contracts import (
    GeneratedMapping,
    PageMapping,
    RouteResult,
    validate_mapping,
)
from packages.contracts.common import canonical_bytes
from packages.contracts.models import RecoverySpec

pytestmark = pytest.mark.phase4
PAGES = {"index": "index", "checkout": "checkout", "confirmation": "confirmation"}


@pytest.fixture
def spec() -> RecoverySpec:
    """Typed synthetic requirements; mapping checks do not infer or execute behavior."""
    artifact = str(uuid4())
    ref = {"artifact_id": artifact, "locator": "lines:1-1", "quote": "Synthetic requirement"}
    empty = {"min_total_krw": None, "max_per_item": None, "time_start": None, "time_end": None}
    return RecoverySpec.model_validate_json(
        json.dumps(
            {
                "schema_version": "1.0",
                "run_id": str(uuid4()),
                "domain": "food_ordering",
                "catalog_version": "synthetic_abi_v1",
                "evidence_bundle_sha256": "a" * 64,
                "features": [
                    {"feature_id": feature, "evidence_refs": [ref]}
                    for feature in ("catalog_view", "cart", "order_submit", "order_confirmation")
                ],
                "order_fields": [
                    {
                        "name": "pickup_time",
                        "value_type": "local_time",
                        "required": True,
                        "enum_values": None,
                        "max_length": None,
                        "evidence_refs": [ref],
                    },
                    {
                        "name": "allergy_memo",
                        "value_type": "string",
                        "required": False,
                        "enum_values": None,
                        "max_length": 200,
                        "evidence_refs": [ref],
                    },
                ],
                "business_rules": [
                    {
                        "rule_id": "pickup_required",
                        "kind": "required_field",
                        "target_field": "pickup_time",
                        "parameters": empty,
                        "statement": "Synthetic required pickup",
                        "evidence_refs": [ref],
                    },
                    {
                        "rule_id": "minimum",
                        "kind": "min_total",
                        "target_field": None,
                        "parameters": dict(empty, min_total_krw=5000),
                        "statement": "Synthetic minimum",
                        "evidence_refs": [ref],
                    },
                ],
                "source_evidence_ids": [artifact],
                "unknowns": [],
            }
        )
    )


def mapping_data() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "fields": ["pickup_time", "allergy_memo"],
        "required_fields": ["pickup_time"],
        "rule_ids": ["pickup_required", "minimum"],
        "pages": dict(PAGES),
    }


def test_exact_mapping_accepts_different_identifier_order_without_changing_spec(
    spec: RecoverySpec,
) -> None:
    before = canonical_bytes(spec)
    raw = mapping_data()
    raw["fields"].reverse()
    raw["rule_ids"].reverse()
    mapping = GeneratedMapping.model_validate(raw)
    validate_mapping(mapping, spec)
    assert canonical_bytes(spec) == before
    assert mapping.pages.model_dump() == PAGES


def test_duplicate_field_required_field_and_rule_identifiers_are_rejected() -> None:
    for name in ("fields", "required_fields", "rule_ids"):
        raw = mapping_data()
        raw[name].append(raw[name][0])
        with pytest.raises(ValidationError, match="duplicate mapping identifier"):
            GeneratedMapping.model_validate(raw)


def test_required_mapping_field_must_be_declared() -> None:
    raw = mapping_data()
    raw["required_fields"] = ["table_number"]
    with pytest.raises(ValidationError, match="required mapping field is undeclared"):
        GeneratedMapping.model_validate(raw)


def test_fields_must_exactly_match_spec_for_both_extra_and_missing_fields(
    spec: RecoverySpec,
) -> None:
    for fields in (["pickup_time"], ["pickup_time", "allergy_memo", "table_number"]):
        raw = dict(mapping_data(), fields=fields)
        with pytest.raises(ValueError, match="mapping fields differ from spec"):
            validate_mapping(GeneratedMapping.model_validate(raw), spec)


def test_required_fields_cannot_omit_a_required_field_or_promote_an_optional_one(
    spec: RecoverySpec,
) -> None:
    for required in ([], ["pickup_time", "allergy_memo"]):
        raw = dict(mapping_data(), required_fields=required)
        with pytest.raises(ValueError, match="mapping required fields differ from spec"):
            validate_mapping(GeneratedMapping.model_validate(raw), spec)


def test_mapping_rule_ids_must_match_the_exact_spec_rule_set(spec: RecoverySpec) -> None:
    for rules in (["pickup_required"], ["pickup_required", "minimum", "invented_rule"]):
        raw = dict(mapping_data(), rule_ids=rules)
        with pytest.raises(ValueError, match="mapping rules differ from spec"):
            validate_mapping(GeneratedMapping.model_validate(raw), spec)


def test_mapping_keys_types_and_fixed_page_ids_are_closed() -> None:
    raw = mapping_data()
    cases = [
        {**raw, "extra": True},
        {key: value for key, value in raw.items() if key != "fields"},
        {**raw, "schema_version": "2.0"},
        {**raw, "fields": "pickup_time"},
        {**raw, "fields": ["unapproved_field"]},
        {**raw, "pages": {**PAGES, "admin": "admin"}},
    ]
    for value in cases:
        with pytest.raises(ValidationError):
            GeneratedMapping.model_validate(value)
    assert PageMapping.model_validate(PAGES).model_dump() == PAGES
    for pages in (
        {**PAGES, "index": "index.html"},
        {**PAGES, "checkout": "../checkout"},
        {**PAGES, "confirmation": "index"},
        {key: value for key, value in PAGES.items() if key != "index"},
    ):
        with pytest.raises(ValidationError):
            PageMapping.model_validate(pages)


def test_route_result_accepts_only_json_data_for_each_fixed_template() -> None:
    context = {
        "catalog": {"currency": "KRW", "products": []},
        "products": [{"name": "Synthetic item", "available": True, "price_krw": 5000}],
        "order": None,
        "fields": {"pickup_time": "12:30"},
        "errors": [],
        "title": "합성 화면",
        "message": [False, 3, 1.25, {"nested": None}],
    }
    for page in PAGES:
        result = RouteResult.model_validate({"template_id": page, "context": context})
        assert json.loads(canonical_bytes(result))["context"] == context


def test_route_result_rejects_unapproved_templates_missing_keys_and_extra_envelope_keys() -> None:
    for value in (
        {"template_id": "../admin", "context": {}},
        {"template_id": "index.html", "context": {}},
        {"template_id": "index"},
        {"context": {}},
        {"template_id": "index", "context": {}, "html": "unapproved"},
    ):
        with pytest.raises(ValidationError):
            RouteResult.model_validate(value)


def test_context_cannot_contain_non_json_python_values_or_nonfinite_numbers() -> None:
    for value in (
        b"raw bytes",
        {"set value"},
        ("tuple",),
        datetime.now(UTC),
        Path("inert.txt"),
        object(),
        float("nan"),
        float("inf"),
        float("-inf"),
        {1: "integer key"},
    ):
        with pytest.raises(ValidationError):
            RouteResult.model_validate({"template_id": "index", "context": {"message": value}})


def test_context_allowlist_and_twelve_property_schema_limit_are_both_enforced() -> None:
    allowed = {
        name: None
        for name in ("catalog", "products", "order", "fields", "errors", "title", "message")
    }
    assert (
        len(RouteResult.model_validate({"template_id": "index", "context": allowed}).context) == 7
    )
    schema = RouteResult.model_json_schema()
    assert schema["properties"]["context"]["maxProperties"] == 12
    for context in (
        {**allowed, "private_key": None},
        {f"key_{index}": None for index in range(13)},
    ):
        with pytest.raises(ValidationError):
            RouteResult.model_validate({"template_id": "index", "context": context})


def test_canonical_utf8_route_result_accepts_exact_64kib_and_rejects_one_more_byte() -> None:
    base = RouteResult(template_id="index", context={"message": ""})
    capacity = 65536 - len(canonical_bytes(base))
    # Both ASCII and Korean exercise byte size rather than Python character count.
    for message in ("x" * capacity, "가" * (capacity // 3) + "x" * (capacity % 3)):
        result = RouteResult(template_id="index", context={"message": message})
        assert len(canonical_bytes(result)) == 65536
        with pytest.raises(ValidationError, match="route context exceeds 64 KiB"):
            RouteResult(template_id="index", context={"message": message + "x"})
