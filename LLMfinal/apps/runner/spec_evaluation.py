"""Pure consistency checks against a supplied Spec, never a human/source oracle.

No generated source is imported or executed. This checks an authored request and
its assertions without repairing it, and does not prove that the Spec is correct.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from pydantic import ValidationError

from packages.contracts.models import (
    CanonicalOrderRequest,
    CatalogSnapshot,
    OrderField,
    RecoverySpec,
    TestCase,
    TestRequest,
)
from packages.contracts.ordering import OrderValidationError, price_order


@dataclass(frozen=True)
class SpecEvaluation:
    core_error: str | None
    violated_rules: frozenset[str]
    field_errors: frozenset[str]
    total_krw: int | None


def evaluate_test_request(
    request: TestRequest,
    spec: RecoverySpec,
    catalog: CatalogSnapshot,
) -> SpecEvaluation:
    core_error: str | None = None
    total: int | None = None
    try:
        canonical = CanonicalOrderRequest.model_validate_json(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "catalog_version": spec.catalog_version,
                    "items": [item.model_dump(mode="json") for item in request.items],
                    "customer_alias": request.customer_alias,
                    "fields": request.fields.model_dump(mode="json"),
                },
                allow_nan=False,
            )
        )
    except (ValueError, TypeError, ValidationError):
        core_error = "INVALID_REQUEST"
    else:
        try:
            _, total = price_order(canonical, catalog)
        except OrderValidationError as error:
            core_error = error.code

    values = request.fields.model_dump(mode="python")
    declared: dict[str, OrderField] = {field.name: field for field in spec.order_fields}
    required_rule_targets = {
        rule.target_field for rule in spec.business_rules if rule.kind == "required_field"
    }
    field_errors: set[str] = set()
    for name, value in values.items():
        field = declared.get(name)
        if field is None:
            if value is not None:
                field_errors.add(name)
            continue
        if value is None:
            if field.required and name not in required_rule_targets:
                field_errors.add(name)
            continue
        if field.value_type in {"string", "local_time", "enum"} and not isinstance(value, str):
            field_errors.add(name)
        if field.value_type == "integer" and type(value) is not int:
            field_errors.add(name)
        if field.value_type == "enum" and value not in (field.enum_values or []):
            field_errors.add(name)
        if (
            field.max_length is not None
            and isinstance(value, str)
            and len(value) > field.max_length
        ):
            field_errors.add(name)

    violated: set[str] = set()
    for rule in spec.business_rules:
        value = values.get(rule.target_field) if rule.target_field is not None else None
        params = rule.parameters
        if rule.kind == "required_field" and value is None:
            violated.add(rule.rule_id)
        elif rule.kind == "min_total" and total is not None:
            assert params.min_total_krw is not None
            if total < params.min_total_krw:
                violated.add(rule.rule_id)
        elif rule.kind == "max_quantity":
            assert params.max_per_item is not None
            if any(item.quantity > params.max_per_item for item in request.items):
                violated.add(rule.rule_id)
        elif rule.kind == "allowed_time_window" and value is not None:
            assert params.time_start is not None and params.time_end is not None
            if not isinstance(value, str) or not params.time_start <= value <= params.time_end:
                violated.add(rule.rule_id)
    return SpecEvaluation(core_error, frozenset(violated), frozenset(field_errors), total)


def check_authored_case(case: TestCase, spec: RecoverySpec, catalog: CatalogSnapshot) -> str | None:
    """Return a general rejection code, preserving the model's case unchanged.

    Each supplied case starts with an empty trusted fixture. Only business-rule
    negatives authored against the Spec are supported; malformed/security cases
    belong to the independently maintained fixed harness.
    """
    expected = case.expected
    referenced = set(case.requirement_ids)
    rule_ids = {rule.rule_id for rule in spec.business_rules}
    feature_ids = {feature.feature_id for feature in spec.features}
    fields = set(expected.contains_field_names)
    if not referenced.issubset(rule_ids | feature_ids):
        return "AUTHORED_REQUIREMENT_UNKNOWN"
    if case.action != "order_submit" and referenced & rule_ids:
        return "AUTHORED_RULE_ACTION_MISMATCH"
    if case.action == "catalog_get":
        if (expected.status, expected.error_code, expected.order_count_delta) != (200, None, 0):
            return "AUTHORED_CASE_ASSERTION_INVALID"
        return (
            None
            if fields <= {"product_id", "name", "price_krw", "available"}
            else "AUTHORED_CASE_ASSERTION_INVALID"
        )
    if case.action == "page_get":
        known = case.page_id in {"index", "checkout", "confirmation"}
        wanted = (200, None, 0) if known else (404, "NOT_FOUND", 0)
        if (expected.status, expected.error_code, expected.order_count_delta) != wanted:
            return "AUTHORED_CASE_ASSERTION_INVALID"
        allowed = {field.name for field in spec.order_fields} | {"quantity"}
        if case.page_id not in {"index", "checkout"}:
            allowed = set()
        return None if fields <= allowed else "AUTHORED_CASE_ASSERTION_INVALID"
    if case.action == "order_get":
        if (expected.status, expected.error_code, expected.order_count_delta) != (
            404,
            "ORDER_NOT_FOUND",
            0,
        ) or fields:
            return "AUTHORED_CASE_ASSERTION_INVALID"
        return None

    assert case.request is not None
    evaluation = evaluate_test_request(case.request, spec, catalog)
    if expected.status == 201:
        if (
            expected.error_code is not None
            or expected.order_count_delta != 1
            or not fields
            <= {
                "order_ref",
                "idempotency_key",
                "request_digest",
                "total_amount_krw",
                "status",
                "replayed",
            }
        ):
            return "AUTHORED_CASE_ASSERTION_INVALID"
        if evaluation.core_error or evaluation.field_errors or evaluation.violated_rules:
            return "AUTHORED_POSITIVE_UNSATISFIABLE"
        return None
    if (expected.status, expected.error_code, expected.order_count_delta) != (
        422,
        "BUSINESS_RULE_VIOLATION",
        0,
    ) or fields:
        return "AUTHORED_CASE_ASSERTION_INVALID"
    if evaluation.core_error is not None:
        return "AUTHORED_CORE_FAILURE_MASKS_RULE"
    if evaluation.field_errors:
        return "AUTHORED_FIELD_FAILURE_MASKS_RULE"
    intended = referenced & rule_ids
    if len(intended) != 1 or evaluation.violated_rules != intended:
        return "AUTHORED_RULE_NOT_ISOLATED"
    return None
