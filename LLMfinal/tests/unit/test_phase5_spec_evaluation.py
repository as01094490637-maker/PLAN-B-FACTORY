"""Supplied-Spec consistency and HAND_AUTHORED FAKE data, never source execution."""

from __future__ import annotations

import ast
import json
from typing import Any
from uuid import uuid4

import pytest
from jinja2 import Environment

from apps.generated_runtime.contracts import GeneratedMapping, validate_mapping
from apps.runner.spec_evaluation import check_authored_case, evaluate_test_request
from packages.contracts.common import canonical_bytes, contract_digest
from packages.contracts.models import (
    GENERATED_PATHS,
    CatalogSnapshot,
    RecoverySpec,
    TestCase,
    TestRequest,
)
from packages.contracts.ordering import load_catalog_json
from packages.security import scan_candidate
from tests.fixtures import phase5 as fake_fixture
from tests.fixtures.phase5 import FakeFixtureError, build_generated_output, build_test_plan

pytestmark = pytest.mark.phase5


def make_spec(profile: str = "a", *, window: bool = False) -> RecoverySpec:
    ref = {
        "artifact_id": str(uuid4()),
        "locator": "lines:1-1",
        "quote": "HAND_AUTHORED FAKE requirement",
    }
    empty = {"min_total_krw": None, "max_per_item": None, "time_start": None, "time_end": None}
    field = "pickup_time" if profile == "a" else "table_number"
    fields: list[dict[str, Any]] = [
        {
            "name": field,
            "value_type": "local_time" if profile == "a" else "integer",
            "required": True,
            "enum_values": None,
            "max_length": None,
            "evidence_refs": [ref],
        }
    ]
    if profile == "a":
        fields.append(
            {
                "name": "allergy_memo",
                "value_type": "string",
                "required": False,
                "enum_values": None,
                "max_length": 8,
                "evidence_refs": [ref],
            }
        )
    rules = [
        {
            "rule_id": "required_pickup" if profile == "a" else "required_table",
            "kind": "required_field",
            "target_field": field,
            "parameters": empty,
            "statement": "FAKE required field",
            "evidence_refs": [ref],
        },
        {
            "rule_id": "minimum" if profile == "a" else "maximum",
            "kind": "min_total" if profile == "a" else "max_quantity",
            "target_field": None,
            "parameters": dict(
                empty, **({"min_total_krw": 5000} if profile == "a" else {"max_per_item": 4})
            ),
            "statement": "FAKE aggregate bound",
            "evidence_refs": [ref],
        },
    ]
    if window:
        rules.append(
            {
                "rule_id": "window",
                "kind": "allowed_time_window",
                "target_field": "pickup_time",
                "parameters": dict(empty, time_start="10:00", time_end="14:00"),
                "statement": "FAKE inclusive window",
                "evidence_refs": [ref],
            }
        )
    return RecoverySpec.model_validate_json(
        json.dumps(
            {
                "schema_version": "1.0",
                "run_id": str(uuid4()),
                "domain": "food_ordering",
                "catalog_version": "fake_v1",
                "evidence_bundle_sha256": "a" * 64,
                "features": [
                    {"feature_id": name, "evidence_refs": [ref]}
                    for name in ("catalog_view", "cart", "order_submit", "order_confirmation")
                ],
                "order_fields": fields,
                "business_rules": rules,
                "source_evidence_ids": [ref["artifact_id"]],
                "unknowns": [],
            }
        )
    )


@pytest.fixture
def catalog() -> CatalogSnapshot:
    return load_catalog_json(
        json.dumps(
            {
                "catalog_version": "fake_v1",
                "captured_at": "2026-11-24T00:00:00Z",
                "currency": "KRW",
                "products": [
                    {
                        "product_id": name,
                        "name": "Synthetic " + name,
                        "price_krw": price,
                        "available": available,
                    }
                    for name, price, available in (
                        ("rice", 5000, True),
                        ("tea", 1500, True),
                        ("coffee", 3000, True),
                        ("soldout", 1000, False),
                    )
                ],
            }
        )
    )


def request_data(**changes: Any) -> dict[str, Any]:
    return {
        "items": [{"product_id": "rice", "quantity": 1}],
        "customer_alias": "Synthetic customer",
        "fields": {"pickup_time": "12:00", "table_number": None, "allergy_memo": None},
        "key_label": "key_one",
        **changes,
    }


def request(**changes: Any) -> TestRequest:
    return TestRequest.model_validate_json(json.dumps(request_data(**changes)))


def case_data(
    req: dict[str, Any] | None = None,
    *,
    status: int = 422,
    refs: list[str] | None = None,
    **changes: Any,
) -> dict[str, Any]:
    return {
        "case_id": "synthetic_case",
        "requirement_ids": refs or ["minimum"],
        "action": "order_submit",
        "page_id": None,
        "request": req or request_data(),
        "expected": {
            "status": status,
            "error_code": None if status == 201 else "BUSINESS_RULE_VIOLATION",
            "contains_field_names": ["order_ref"] if status == 201 else [],
            "order_count_delta": 1 if status == 201 else 0,
        },
        **changes,
    }


def case(value: dict[str, Any]) -> TestCase:
    return TestCase.model_validate_json(json.dumps(value))


def test_known_6500_minimum_negative_is_rejected_without_changing_model_case(
    catalog: CatalogSnapshot,
) -> None:
    spec = make_spec()
    value = case(
        case_data(
            request_data(
                items=[{"product_id": "rice", "quantity": 1}, {"product_id": "tea", "quantity": 1}]
            )
        )
    )
    before = canonical_bytes(value)
    evaluated = evaluate_test_request(value.request, spec, catalog)  # type: ignore[arg-type]
    assert evaluated.total_krw == 6500 and evaluated.violated_rules == frozenset()
    assert check_authored_case(value, spec, catalog) == "AUTHORED_RULE_NOT_ISOLATED"
    assert canonical_bytes(value) == before


def test_missing_pickup_and_under_minimum_is_not_an_isolated_required_negative(
    catalog: CatalogSnapshot,
) -> None:
    spec = make_spec()
    req = request_data(
        items=[{"product_id": "tea", "quantity": 1}],
        fields={"pickup_time": None, "table_number": None, "allergy_memo": None},
    )
    evaluated = evaluate_test_request(request(**req), spec, catalog)
    assert evaluated.total_krw == 1500
    assert evaluated.violated_rules == {"minimum", "required_pickup"} and not evaluated.field_errors
    assert (
        check_authored_case(case(case_data(req, refs=["required_pickup"])), spec, catalog)
        == "AUTHORED_RULE_NOT_ISOLATED"
    )


def test_minimum_equality_and_correct_single_minimum_rejection(catalog: CatalogSnapshot) -> None:
    spec = make_spec()
    equality = evaluate_test_request(request(), spec, catalog)
    assert (
        equality.total_krw == 5000 and equality.core_error is None and not equality.violated_rules
    )
    assert check_authored_case(case(case_data(status=201)), spec, catalog) is None
    below = request_data(items=[{"product_id": "tea", "quantity": 1}])
    assert check_authored_case(case(case_data(below)), spec, catalog) is None


def test_maximum_four_is_valid_and_five_is_an_isolated_rule_failure(
    catalog: CatalogSnapshot,
) -> None:
    spec = make_spec("b")
    fields = {"pickup_time": None, "table_number": 7, "allergy_memo": None}
    for quantity, status in ((4, 201), (5, 422)):
        req = request_data(items=[{"product_id": "coffee", "quantity": quantity}], fields=fields)
        result = evaluate_test_request(request(**req), spec, catalog)
        assert result.core_error is None and result.total_krw == 3000 * quantity
        assert result.violated_rules == (frozenset() if quantity == 4 else {"maximum"})
        assert (
            check_authored_case(
                case(case_data(req, status=status, refs=["maximum"])), spec, catalog
            )
            is None
        )


def test_required_null_is_just_its_rule_not_a_duplicate_field_failure(
    catalog: CatalogSnapshot,
) -> None:
    spec = make_spec(window=True)
    req = request_data(fields={"pickup_time": None, "table_number": None, "allergy_memo": None})
    result = evaluate_test_request(request(**req), spec, catalog)
    assert result.violated_rules == {"required_pickup"} and not result.field_errors
    assert (
        check_authored_case(case(case_data(req, refs=["required_pickup"])), spec, catalog) is None
    )


@pytest.mark.parametrize(
    "time,violated", [("09:59", True), ("10:00", False), ("14:00", False), ("14:01", True)]
)
def test_time_window_includes_both_endpoints(
    catalog: CatalogSnapshot, time: str, violated: bool
) -> None:
    result = evaluate_test_request(
        request(fields={"pickup_time": time, "table_number": None, "allergy_memo": None}),
        make_spec(window=True),
        catalog,
    )
    assert result.violated_rules == ({"window"} if violated else frozenset())


@pytest.mark.parametrize(
    "change",
    [
        {"items": []},
        {"items": [{"product_id": "rice", "quantity": 0}]},
        {"items": [{"product_id": "rice", "quantity": 100}]},
        {"items": [{"product_id": "rice", "quantity": 1}, {"product_id": "rice", "quantity": 1}]},
        {"customer_alias": " "},
        {"customer_alias": "x" * 41},
    ],
)
def test_core_failures_cannot_masquerade_as_business_rule_failures(
    catalog: CatalogSnapshot, change: dict[str, Any]
) -> None:
    spec = make_spec()
    req = request_data(**change)
    result = evaluate_test_request(request(**req), spec, catalog)
    assert result.core_error == "INVALID_REQUEST" and result.total_krw is None
    assert (
        check_authored_case(case(case_data(req)), spec, catalog)
        == "AUTHORED_CORE_FAILURE_MASKS_RULE"
    )


@pytest.mark.parametrize("product", ["unknown", "soldout"])
def test_unknown_and_unavailable_catalog_products_remain_core_failures(
    catalog: CatalogSnapshot, product: str
) -> None:
    result = evaluate_test_request(
        request(items=[{"product_id": product, "quantity": 1}]), make_spec(), catalog
    )
    assert result.core_error == "PRODUCT_UNAVAILABLE" and result.total_krw is None


def test_disabled_fields_and_declared_length_errors_are_separate_from_rule_failures(
    catalog: CatalogSnapshot,
) -> None:
    spec = make_spec()
    req = request_data(
        items=[{"product_id": "tea", "quantity": 1}],
        fields={"pickup_time": "12:00", "table_number": 7, "allergy_memo": "too long memo"},
    )
    result = evaluate_test_request(request(**req), spec, catalog)
    assert result.core_error is None and result.violated_rules == {"minimum"}
    assert result.field_errors == {"table_number", "allergy_memo"}
    assert (
        check_authored_case(case(case_data(req)), spec, catalog)
        == "AUTHORED_FIELD_FAILURE_MASKS_RULE"
    )


def test_positive_expected_status_does_not_hide_core_rule_or_field_failures(
    catalog: CatalogSnapshot,
) -> None:
    changes: list[dict[str, Any]] = [
        {"items": []},
        {"items": [{"product_id": "tea", "quantity": 1}]},
        {"fields": {"pickup_time": "12:00", "table_number": 4, "allergy_memo": None}},
    ]
    for change in changes:
        assert (
            check_authored_case(
                case(case_data(request_data(**change), status=201)), make_spec(), catalog
            )
            == "AUTHORED_POSITIVE_UNSATISFIABLE"
        )


def test_fixed_readonly_assertions_and_confirmation_do_not_invent_forms_or_receipts(
    catalog: CatalogSnapshot,
) -> None:
    spec = make_spec()
    for action, page, refs, code, fields in (
        ("catalog_get", None, ["catalog_view"], None, ["product_id", "price_krw"]),
        ("page_get", "index", ["cart"], None, ["quantity", "pickup_time"]),
        ("page_get", "checkout", ["cart"], None, ["allergy_memo"]),
        ("page_get", "confirmation", ["order_confirmation"], None, []),
        ("page_get", "unknown", ["cart"], "NOT_FOUND", []),
        ("order_get", None, ["order_confirmation"], "ORDER_NOT_FOUND", []),
    ):
        value: dict[str, Any] = {
            "case_id": "fixed",
            "requirement_ids": refs,
            "action": action,
            "page_id": page,
            "request": request_data() if action == "order_get" else None,
            "expected": {
                "status": 404 if code else 200,
                "error_code": code,
                "contains_field_names": fields,
                "order_count_delta": 0,
            },
        }
        assert check_authored_case(case(value), spec, catalog) is None
        value["expected"]["contains_field_names"] = ["order_ref"]
        assert check_authored_case(case(value), spec, catalog) == "AUTHORED_CASE_ASSERTION_INVALID"


def test_readonly_action_cannot_claim_a_business_rule_was_exercised(
    catalog: CatalogSnapshot,
) -> None:
    value = case_data(
        action="catalog_get",
        request=None,
        refs=["minimum"],
        expected={
            "status": 200,
            "error_code": None,
            "contains_field_names": [],
            "order_count_delta": 0,
        },
    )
    assert check_authored_case(case(value), make_spec(), catalog) == "AUTHORED_RULE_ACTION_MISMATCH"


def test_enum_and_type_constraints_are_field_errors_not_invented_business_rules(
    catalog: CatalogSnapshot,
) -> None:
    data = make_spec().model_dump(mode="json")
    data["order_fields"][1].update(value_type="enum", enum_values=["none", "mild"])
    spec = RecoverySpec.model_validate_json(json.dumps(data))
    for memo, expected in (("mild", frozenset()), ("other", {"allergy_memo"})):
        evaluated = evaluate_test_request(
            request(fields={"pickup_time": "12:00", "table_number": None, "allergy_memo": memo}),
            spec,
            catalog,
        )
        assert evaluated.core_error is None and not evaluated.violated_rules
        assert evaluated.field_errors == expected
    data["order_fields"][1].update(value_type="integer", enum_values=None)
    typed = RecoverySpec.model_validate_json(json.dumps(data))
    assert evaluate_test_request(
        request(fields={"pickup_time": "12:00", "table_number": None, "allergy_memo": "text"}),
        typed,
        catalog,
    ).field_errors == {"allergy_memo"}


def test_catalog_version_mismatch_and_total_overflow_use_existing_ordering_helpers(
    catalog: CatalogSnapshot,
) -> None:
    mismatched = catalog.model_copy(update={"catalog_version": "different_v1"})
    result = evaluate_test_request(request(), make_spec(), mismatched)
    assert result.core_error == "CATALOG_VERSION_CONFLICT" and result.total_krw is None
    raw = catalog.model_dump(mode="json", exclude={"sha256"})
    raw["products"][0]["price_krw"] = 2147483647
    expensive = load_catalog_json(json.dumps(raw))
    result = evaluate_test_request(
        request(items=[{"product_id": "rice", "quantity": 2}]), make_spec(), expensive
    )
    assert result.core_error == "TOTAL_AMOUNT_LIMIT" and result.total_krw is None


def test_negative_cannot_claim_multiple_or_unknown_business_requirements(
    catalog: CatalogSnapshot,
) -> None:
    below = request_data(items=[{"product_id": "tea", "quantity": 1}])
    spec = make_spec()
    assert (
        check_authored_case(
            case(case_data(below, refs=["minimum", "required_pickup"])), spec, catalog
        )
        == "AUTHORED_RULE_NOT_ISOLATED"
    )
    assert (
        check_authored_case(case(case_data(below, refs=["unknown_rule"])), spec, catalog)
        == "AUTHORED_REQUIREMENT_UNKNOWN"
    )


def test_fake_positive_source_data_is_exact_bound_and_static_safe_without_execution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("Host must not execute or render fixture source")

    monkeypatch.setattr(Environment, "from_string", forbidden)
    for spec in (make_spec(), make_spec("b"), make_spec(window=True)):
        before = canonical_bytes(spec)
        output = build_generated_output(spec)
        assert output.run_id == spec.run_id and output.recovery_spec_sha256 == contract_digest(spec)
        assert set(file.path for file in output.files) == set(GENERATED_PATHS)
        files: dict[str, bytes] = {
            file.path: file.content_utf8.encode("utf-8") for file in output.files
        }
        for path in ("generated/routes.py", "generated/validation.py"):
            assert b"HAND_AUTHORED FAKE" in files[path]
            ast.parse(files[path].decode("utf-8"))  # Parse data; never compile/import/execute it.
        mapping = GeneratedMapping.model_validate_json(files["generated/mapping.json"])
        validate_mapping(mapping, spec)
        assert all(check.status == "pass" for check in scan_candidate(files, spec))
        assert b"<form" not in files["generated/templates/confirmation.html"]
        assert b"FIELDS = " in files["generated/routes.py"]
        assert canonical_bytes(spec) == before


@pytest.mark.parametrize("profile,window", [("a", False), ("b", False), ("a", True)])
def test_hand_authored_fake_plan_has_four_positives_and_one_isolated_negative_per_rule(
    catalog: CatalogSnapshot,
    profile: str,
    window: bool,
) -> None:
    spec = make_spec(profile, window=window)
    before = canonical_bytes(spec), canonical_bytes(catalog)
    plan = build_test_plan(spec, catalog)
    assert plan.run_id == spec.run_id and plan.recovery_spec_sha256 == contract_digest(spec)
    assert len(plan.cases) == 4 + len(spec.business_rules)
    assert [value.action for value in plan.cases[:4]] == [
        "catalog_get",
        "page_get",
        "page_get",
        "order_submit",
    ]
    assert (
        plan.cases[2].page_id == "confirmation"
        and plan.cases[2].expected.contains_field_names == []
    )
    assert plan.cases[3].expected.status == 201 and plan.cases[3].expected.order_count_delta == 1
    for value in plan.cases:
        assert check_authored_case(value, spec, catalog) is None
        if value.request is not None:
            assert value.request.customer_alias == "HAND_AUTHORED FAKE"
    for value in plan.cases[4:]:
        assert value.request is not None and len(value.requirement_ids) == 1
        result = evaluate_test_request(value.request, spec, catalog)
        assert result.core_error is None and not result.field_errors
        assert result.violated_rules == set(value.requirement_ids)
    assert before == (canonical_bytes(spec), canonical_bytes(catalog))
    assert canonical_bytes(plan) == canonical_bytes(build_test_plan(spec, catalog))


def test_fake_plan_can_find_a_priced_multi_product_positive_with_concurrent_min_and_max_rules(
    catalog: CatalogSnapshot,
) -> None:
    data = make_spec().model_dump(mode="json")
    data["business_rules"][1]["parameters"]["min_total_krw"] = 9000
    extra = json.loads(json.dumps(data["business_rules"][1]))
    extra.update(
        rule_id="maximum",
        kind="max_quantity",
        parameters={"min_total_krw": None, "max_per_item": 2, "time_start": None, "time_end": None},
    )
    data["business_rules"].append(extra)
    spec = RecoverySpec.model_validate_json(json.dumps(data))
    raw = catalog.model_dump(mode="json", exclude={"sha256"})
    raw["products"] = [
        {"product_id": "rice", "name": "Synthetic rice", "price_krw": 3000, "available": True},
        {"product_id": "tea", "name": "Synthetic tea", "price_krw": 2000, "available": True},
    ]
    priced = load_catalog_json(json.dumps(raw))
    plan = build_test_plan(spec, priced)
    positive = plan.cases[3].request
    assert positive is not None and len(positive.items) == 2
    total = evaluate_test_request(positive, spec, priced).total_krw
    assert total is not None and total >= 9000
    assert all(check_authored_case(value, spec, priced) is None for value in plan.cases)


@pytest.mark.parametrize("kind", ["min_total", "max_quantity", "allowed_time_window"])
def test_fake_plan_raises_instead_of_inventing_an_impossible_isolated_negative(
    catalog: CatalogSnapshot,
    kind: str,
) -> None:
    data = make_spec(
        "b" if kind == "max_quantity" else "a", window=kind == "allowed_time_window"
    ).model_dump(mode="json")
    target = next(rule for rule in data["business_rules"] if rule["kind"] == kind)
    if kind == "min_total":
        target["parameters"]["min_total_krw"] = 0
    elif kind == "max_quantity":
        target["parameters"]["max_per_item"] = 99
    else:
        target["parameters"].update(time_start="00:00", time_end="23:59")
    spec = RecoverySpec.model_validate_json(json.dumps(data))
    with pytest.raises(
        FakeFixtureError, match="FAKE_FIXTURE_NO_ISOLATED_CASE:" + target["rule_id"]
    ):
        build_test_plan(spec, catalog)


def test_fake_plan_search_is_bounded_and_never_repairs_an_unfound_case(
    catalog: CatalogSnapshot,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(fake_fixture, "MAX_FIXTURE_ORDER_CANDIDATES", 0)
    with pytest.raises(FakeFixtureError, match="FAKE_FIXTURE_NO_ISOLATED_CASE:positive"):
        build_test_plan(make_spec(), catalog)
