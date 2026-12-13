"""Public-Spec checks of HAND_AUTHORED unit data; no live model or generated execution."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from apps.control_plane.evidence import EvidenceCollector
from apps.control_plane.generation.authored_contract import (
    public_author_feedback,
    validate_authored_contract,
)
from apps.control_plane.generation.types import GenerationError
from apps.control_plane.generation.validation import load_context
from packages.contracts.common import canonical_bytes, contract_digest
from packages.contracts.models import CatalogSnapshot, RecoverySpec, TestPlan
from scripts.phase4_fixtures import _spec

pytestmark = pytest.mark.phase4


@pytest.fixture
def public_data(tmp_path: Path) -> tuple[RecoverySpec, CatalogSnapshot]:
    root = Path(__file__).resolve().parents[2]
    now = datetime(2026, 11, 16, 12, tzinfo=UTC)
    run = uuid4()
    registry = tmp_path / "evidence"
    bundle = EvidenceCollector().collect(root / "evidence/dev_a", uuid4(), run, registry, now)
    context = load_context(registry, run, bundle.bundle_sha256, now=now)
    return _spec(context, "dev_a"), context.catalog


def plan(spec: RecoverySpec, *, bad_total: bool = False, bad_cart: bool = False) -> TestPlan:
    minimum = next(rule.rule_id for rule in spec.business_rules if rule.kind == "min_total")
    cases: list[dict[str, Any]] = [
        {
            "case_id": "unit_cart", "requirement_ids": ["cart"], "action": "page_get",
            "page_id": "index", "request": None,
            "expected": {"status": 200, "error_code": None,
                "contains_field_names": ["product_id"] if bad_cart else ["quantity", "pickup_time"],
                "order_count_delta": 0},
        },
        {
            "case_id": "unit_minimum", "requirement_ids": [minimum],
            "action": "order_submit", "page_id": None,
            "request": {"items": [{"product_id": "rice" if bad_total else "tea", "quantity": 1}],
                "customer_alias": "unit_synthetic", "fields": {"pickup_time": "12:00",
                    "table_number": None, "allergy_memo": None}, "key_label": "unit_key"},
            "expected": {"status": 422, "error_code": "BUSINESS_RULE_VIOLATION",
                "contains_field_names": [], "order_count_delta": 0},
        },
    ]
    return TestPlan.model_validate_json(json.dumps({"schema_version": "1.0",
        "run_id": str(spec.run_id), "recovery_spec_sha256": contract_digest(spec), "cases": cases}))


def test_valid_public_cases_are_preserved(public_data: tuple[RecoverySpec, CatalogSnapshot]) -> None:
    spec, catalog = public_data
    authored = plan(spec)
    before = canonical_bytes(authored)
    validate_authored_contract(authored, spec, catalog)
    assert canonical_bytes(authored) == before


@pytest.mark.parametrize("changes", [{"bad_cart": True}, {"bad_total": True}])
def test_false_assertions_fail_with_general_feedback_and_no_repair(
    public_data: tuple[RecoverySpec, CatalogSnapshot], changes: dict[str, bool]
) -> None:
    spec, catalog = public_data
    authored = plan(spec, **changes)
    before = canonical_bytes(authored)
    with pytest.raises(GenerationError, match="^AUTHORED_CONTRACT_INCONSISTENT$"):
        validate_authored_contract(authored, spec, catalog)
    assert canonical_bytes(authored) == before


def test_public_feedback_excludes_valid_cases_and_preserves_all_inputs(public_data: tuple[RecoverySpec, CatalogSnapshot]) -> None:
    spec, catalog = public_data
    authored = plan(spec)
    before = tuple(canonical_bytes(value) for value in (authored, spec, catalog))
    assert public_author_feedback(authored, spec, catalog) == []
    assert tuple(canonical_bytes(value) for value in (authored, spec, catalog)) == before


def _changed_order(spec: RecoverySpec, **changes: Any) -> TestPlan:
    value = plan(spec, bad_total=True).model_dump(mode="json")
    value["cases"][1]["request"].update(changes)
    return TestPlan.model_validate_json(json.dumps(value))


def test_public_feedback_reports_the_authors_6500_total_without_selecting_a_repair(public_data: tuple[RecoverySpec, CatalogSnapshot]) -> None:
    spec, catalog = public_data
    authored = _changed_order(spec, items=[{"product_id": "rice", "quantity": 1}, {"product_id": "tea", "quantity": 1}])
    before = tuple(canonical_bytes(value) for value in (authored, spec, catalog))
    feedback = public_author_feedback(authored, spec, catalog)
    minimum = next(rule.rule_id for rule in spec.business_rules if rule.kind == "min_total")
    assert feedback == [{"case_id": "unit_minimum", "action": "order_submit",
        "error_code": "AUTHORED_RULE_NOT_ISOLATED", "intended_rule_ids": [minimum],
        "observed_total_krw": 6500, "actual_violated_rule_ids": [], "field_errors": [], "core_error": None}]
    assert tuple(canonical_bytes(value) for value in (authored, spec, catalog)) == before
    # The diagnostic contains no chosen products, quantities, request, assertion,
    # replacement expected status, or model-independent private oracle answer.
    serialized = json.dumps(feedback, allow_nan=False)
    assert all(name not in serialized for name in ("rice", "tea", "quantity", "customer_alias", "expected", "corrected"))


def test_public_feedback_distinguishes_the_actual_wrong_rule_from_the_intended_rule(public_data: tuple[RecoverySpec, CatalogSnapshot]) -> None:
    spec, catalog = public_data
    authored = _changed_order(spec, fields={"pickup_time": None, "table_number": None, "allergy_memo": None})
    feedback = public_author_feedback(authored, spec, catalog)
    required = next(rule.rule_id for rule in spec.business_rules if rule.kind == "required_field")
    assert feedback[0]["error_code"] == "AUTHORED_RULE_NOT_ISOLATED"
    assert feedback[0]["observed_total_krw"] == 5000
    assert feedback[0]["actual_violated_rule_ids"] == [required]
    assert feedback[0]["actual_violated_rule_ids"] != feedback[0]["intended_rule_ids"]


def test_public_feedback_for_non_order_assertion_does_not_invent_order_analysis(public_data: tuple[RecoverySpec, CatalogSnapshot]) -> None:
    spec, catalog = public_data
    feedback = public_author_feedback(plan(spec, bad_cart=True), spec, catalog)
    assert feedback == [{"case_id": "unit_cart", "action": "page_get", "error_code": "AUTHORED_CASE_ASSERTION_INVALID",
        "intended_rule_ids": [], "observed_total_krw": None, "actual_violated_rule_ids": [], "field_errors": [], "core_error": None}]


@pytest.mark.parametrize(("changes", "code", "field_errors", "core_error", "total"), [
    ({"fields": {"pickup_time": "12:00", "table_number": 1, "allergy_memo": None}}, "AUTHORED_FIELD_FAILURE_MASKS_RULE", ["table_number"], None, 5000),
    ({"items": [{"product_id": "unknown_product", "quantity": 1}]}, "AUTHORED_CORE_FAILURE_MASKS_RULE", [], "PRODUCT_UNAVAILABLE", None),
    ({"items": [{"product_id": "rice", "quantity": 0}]}, "AUTHORED_CORE_FAILURE_MASKS_RULE", [], "INVALID_REQUEST", None),
])
def test_public_feedback_distinguishes_field_and_core_failures(public_data: tuple[RecoverySpec, CatalogSnapshot], changes: dict[str, Any], code: str, field_errors: list[str], core_error: str | None, total: int | None) -> None:
    spec, catalog = public_data
    feedback = public_author_feedback(_changed_order(spec, **changes), spec, catalog)
    assert feedback[0]["error_code"] == code
    assert feedback[0]["field_errors"] == field_errors
    assert feedback[0]["core_error"] == core_error
    assert feedback[0]["observed_total_krw"] == total


@pytest.mark.parametrize("count", [8, 9])
def test_public_feedback_has_a_bounded_case_count(public_data: tuple[RecoverySpec, CatalogSnapshot], count: int) -> None:
    spec, catalog = public_data
    value = plan(spec, bad_cart=True).model_dump(mode="json")
    value["cases"] = [value["cases"][0] | {"case_id": f"bad_cart_{index}"} for index in range(count)]
    authored = TestPlan.model_validate_json(json.dumps(value))
    if count == 9:
        with pytest.raises(GenerationError, match="^AUTHOR_FEEDBACK_CASE_LIMIT$"):
            public_author_feedback(authored, spec, catalog)
    else:
        feedback = public_author_feedback(authored, spec, catalog)
        assert len(feedback) == 8 and len(json.dumps(feedback, allow_nan=False).encode()) < 65536
        assert all(len(entry["field_errors"]) <= 3 for entry in feedback)  # type: ignore[arg-type]
