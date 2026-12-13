"""Declared coverage never requires impossible read-only failures; no candidate execution."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any
from uuid import uuid4

import pytest

from packages.contracts.common import contract_digest
from packages.contracts.models import RecoverySpec, validate_test_plan_against_spec
from packages.contracts.models import TestPlan as AuthoredTestPlan

pytestmark = pytest.mark.phase4


@pytest.fixture
def spec(recovery_spec_payload: dict[str, Any]) -> RecoverySpec:
    raw = deepcopy(recovery_spec_payload)
    raw["features"] = [raw["features"][index] for index in (0, 2, 3)]
    raw["business_rules"].append(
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
            "statement": "Pickup time is required.",
            "evidence_refs": raw["order_fields"][0]["evidence_refs"],
        }
    )
    return RecoverySpec.model_validate_json(json.dumps(raw))


def plan_data(spec: RecoverySpec) -> dict[str, Any]:
    order = {
        "items": [{"product_id": "tea", "quantity": 3}],
        "customer_alias": "Synthetic",
        "fields": {"pickup_time": "12:30", "table_number": None, "allergy_memo": None},
        "key_label": "fresh_key",
    }

    def case(
        name: str,
        refs: list[str],
        action: str,
        status: int,
        *,
        page: str | None = None,
        request: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "case_id": name,
            "requirement_ids": refs,
            "action": action,
            "page_id": page,
            "request": request,
            "expected": {
                "status": status,
                "error_code": None if status < 400 else "BUSINESS_RULE_VIOLATION",
                "contains_field_names": [],
                "order_count_delta": 1 if status == 201 else 0,
            },
        }

    missing = deepcopy(order)
    missing["fields"]["pickup_time"] = None
    below = deepcopy(order)
    below["items"][0]["quantity"] = 1
    return {
        "schema_version": "1.0",
        "run_id": str(spec.run_id),
        "recovery_spec_sha256": contract_digest(spec),
        "cases": [
            case("catalog_positive", ["catalog_view"], "catalog_get", 200),
            case(
                "confirmation_positive",
                ["order_confirmation"],
                "page_get",
                200,
                page="confirmation",
            ),
            case(
                "submit_positive",
                ["order_submit", "minimum_order", "pickup_required"],
                "order_submit",
                201,
                request=order,
            ),
            case("required_negative", ["pickup_required"], "order_submit", 422, request=missing),
            case("minimum_negative", ["minimum_order"], "order_submit", 422, request=below),
        ],
    }


def check(raw: dict[str, Any], spec: RecoverySpec) -> None:
    plan = AuthoredTestPlan.model_validate_json(json.dumps(raw))
    validate_test_plan_against_spec(plan, spec, contract_digest(spec))


def test_three_features_and_two_rules_need_no_fictional_catalog_negative(
    spec: RecoverySpec,
) -> None:
    raw = plan_data(spec)
    check(raw, spec)
    assert len(spec.features) == 3 and len(spec.business_rules) == 2
    assert all(
        case["expected"]["status"] == 200
        for case in raw["cases"]
        if case["action"] == "catalog_get"
    )
    assert {
        ref
        for case in raw["cases"]
        if case["expected"]["status"] >= 400
        for ref in case["requirement_ids"]
    } == {"minimum_order", "pickup_required"}


@pytest.mark.parametrize(
    "requirement",
    ["catalog_view", "order_submit", "order_confirmation", "minimum_order", "pickup_required"],
)
def test_every_feature_and_rule_still_needs_positive_coverage(
    spec: RecoverySpec, requirement: str
) -> None:
    raw = plan_data(spec)
    cases = []
    for case in raw["cases"]:
        if case["expected"]["status"] < 400:
            case["requirement_ids"] = [ref for ref in case["requirement_ids"] if ref != requirement]
        if case["requirement_ids"]:
            cases.append(case)
    raw["cases"] = cases
    with pytest.raises(ValueError, match="positive requirement coverage missing"):
        check(raw, spec)


@pytest.mark.parametrize("rule", ["minimum_order", "pickup_required"])
def test_every_business_rule_still_needs_negative_coverage(spec: RecoverySpec, rule: str) -> None:
    raw = plan_data(spec)
    raw["cases"] = [
        case
        for case in raw["cases"]
        if case["expected"]["status"] < 400 or rule not in case["requirement_ids"]
    ]
    with pytest.raises(ValueError, match="requirement rejection/boundary coverage missing"):
        check(raw, spec)


@pytest.mark.parametrize(
    ("case_index", "status", "error", "delta"),
    [
        (0, 422, "INVALID_REQUEST", 0),
        (0, 200, "INVALID_REQUEST", 0),
        (0, 200, None, None),
        (0, 200, None, 1),
        (1, 422, "INVALID_REQUEST", 0),
        (1, 404, "PAGE_NOT_FOUND", 0),
        (2, 200, None, 0),
        (2, 400, "INVALID_REQUEST", 0),
        (2, 201, "INVALID_REQUEST", 1),
        (3, 422, None, 0),
    ],
)
def test_impossible_operation_expectations_fail(
    spec: RecoverySpec,
    case_index: int,
    status: int,
    error: str | None,
    delta: int | None,
) -> None:
    raw = plan_data(spec)
    raw["cases"][case_index]["expected"].update(
        status=status, error_code=error, order_count_delta=delta
    )
    with pytest.raises(ValueError):
        check(raw, spec)


def test_unknown_page_and_empty_order_lookup_accept_only_not_found(spec: RecoverySpec) -> None:
    raw = plan_data(spec)
    unknown = deepcopy(raw["cases"][1])
    unknown.update(case_id="unknown_page", page_id="missing")
    unknown["expected"].update(status=404, error_code="PAGE_NOT_FOUND")
    lookup = deepcopy(raw["cases"][2])
    lookup.update(case_id="lookup_empty", action="order_get", requirement_ids=["order_submit"])
    lookup["expected"].update(status=404, error_code="ORDER_NOT_FOUND", order_count_delta=0)
    raw["cases"].extend([unknown, lookup])
    check(raw, spec)
    unknown["expected"].update(status=200, error_code=None)
    with pytest.raises(ValueError, match="page_get expected status"):
        check(raw, spec)
    unknown["expected"].update(status=404, error_code="PAGE_NOT_FOUND")
    lookup["expected"].update(status=200, error_code=None)
    with pytest.raises(ValueError, match="empty-fixture"):
        check(raw, spec)


@pytest.mark.parametrize("tamper", ["run", "hash", "unknown_requirement", "unknown_field"])
def test_bindings_and_namespaces_remain_strict(spec: RecoverySpec, tamper: str) -> None:
    raw = plan_data(spec)
    if tamper == "run":
        raw["run_id"] = str(uuid4())
    elif tamper == "hash":
        raw["recovery_spec_sha256"] = "f" * 64
    elif tamper == "unknown_requirement":
        raw["cases"][0]["requirement_ids"].append("invented_rule")
    else:
        raw["cases"][0]["expected"]["contains_field_names"] = ["table_number"]
    with pytest.raises(ValueError):
        check(raw, spec)
