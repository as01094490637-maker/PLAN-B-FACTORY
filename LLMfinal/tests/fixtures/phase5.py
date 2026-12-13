"""HAND_AUTHORED FAKE source data for isolated tests, never real model output.

Importing this fixture only constructs strings. Candidate source must never be
imported, executed or rendered on the developer host. Actual behavior checks
belong to the restricted worker container and do not establish LLM success.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from copy import deepcopy
from itertools import combinations
from typing import Any

from apps.runner.spec_evaluation import check_authored_case, evaluate_test_request
from packages.contracts.common import contract_digest
from packages.contracts.models import (
    GENERATED_PATHS,
    CatalogSnapshot,
    GenerationOutput,
    RecoverySpec,
    TestPlan,
    TestRequest,
    validate_test_plan_against_spec,
)

MAX_FIXTURE_ORDER_CANDIDATES = 4096


class FakeFixtureError(ValueError):
    """The bounded HAND_AUTHORED FAKE fixture has no consistent requested case."""


def _fixture_fields(spec: RecoverySpec) -> dict[str, Any]:
    result: dict[str, Any] = {"pickup_time": None, "table_number": None, "allergy_memo": None}
    required = {rule.target_field for rule in spec.business_rules if rule.kind == "required_field"}
    for field in spec.order_fields:
        if not field.required and field.name not in required:
            continue
        if field.name == "pickup_time":
            times = ["12:00", *(f"{minute // 60:02d}:{minute % 60:02d}" for minute in range(1440))]
            windows = [
                rule.parameters
                for rule in spec.business_rules
                if rule.kind == "allowed_time_window"
            ]
            result[field.name] = next(
                (
                    time
                    for time in times
                    if all(
                        params.time_start is not None
                        and params.time_end is not None
                        and params.time_start <= time <= params.time_end
                        for params in windows
                    )
                ),
                None,
            )
        elif field.value_type == "enum":
            result[field.name] = next(
                (
                    value
                    for value in field.enum_values or []
                    if field.max_length is None or len(value) <= field.max_length
                ),
                None,
            )
        elif field.name == "table_number":
            result[field.name] = 1
        else:
            result[field.name] = "x"
    return result


def _order_candidates(
    spec: RecoverySpec, catalog: CatalogSnapshot
) -> Iterator[list[dict[str, Any]]]:
    """Small deterministic price/bound candidates; the caller caps evaluation count."""
    products = sorted(
        (product for product in catalog.products if product.available), key=lambda p: p.product_id
    )
    minima = [
        rule.parameters.min_total_krw for rule in spec.business_rules if rule.kind == "min_total"
    ]
    maxima = [
        rule.parameters.max_per_item for rule in spec.business_rules if rule.kind == "max_quantity"
    ]
    domains: dict[str, list[int]] = {}
    for product in products:
        quantities = {1, 2, 99}
        for bound in maxima:
            assert bound is not None
            quantities.update((bound - 1, bound, bound + 1))
        for bound in minima:
            assert bound is not None
            if product.price_krw:
                threshold = (bound + product.price_krw - 1) // product.price_krw
                quantities.update((threshold - 1, threshold, threshold + 1))
        domains[product.product_id] = sorted(
            quantity for quantity in quantities if 1 <= quantity <= 99
        )
        for quantity in domains[product.product_id]:
            yield [{"product_id": product.product_id, "quantity": quantity}]

    # A capped greedy multi-product candidate handles totals requiring >1 item.
    target = max((bound for bound in minima if bound is not None), default=0)
    cap = min((bound for bound in maxima if bound is not None), default=99)
    items: list[dict[str, Any]] = []
    total = 0
    for product in sorted(products, key=lambda p: (-p.price_krw, p.product_id))[:20]:
        needed = (
            max(1, (target - total + product.price_krw - 1) // product.price_krw)
            if product.price_krw
            else 1
        )
        quantity = min(cap, needed)
        items.append({"product_id": product.product_id, "quantity": quantity})
        total += product.price_krw * quantity
        yield deepcopy(items)
    for first, second in combinations(products[:20], 2):
        for first_quantity in domains[first.product_id]:
            for second_quantity in domains[second.product_id]:
                yield [
                    {"product_id": first.product_id, "quantity": first_quantity},
                    {"product_id": second.product_id, "quantity": second_quantity},
                ]


def build_test_plan(spec: RecoverySpec, catalog: CatalogSnapshot) -> TestPlan:
    """Build test data only; never substitute this for a model-authored TestPlan."""
    if {feature.feature_id for feature in spec.features} != {
        "catalog_view",
        "cart",
        "order_submit",
        "order_confirmation",
    }:
        raise FakeFixtureError("FAKE_FIXTURE_CORE_FEATURES_REQUIRED")
    base_fields = _fixture_fields(spec)

    def parse(items: list[dict[str, Any]], fields: dict[str, Any]) -> TestRequest | None:
        try:
            return TestRequest.model_validate_json(
                json.dumps(
                    {
                        "items": items,
                        "customer_alias": "HAND_AUTHORED FAKE",
                        "fields": fields,
                        "key_label": "fake_fixture_key",
                    }
                )
            )
        except ValueError:
            return None

    def matches(request: TestRequest | None, wanted: frozenset[str]) -> bool:
        if request is None:
            return False
        result = evaluate_test_request(request, spec, catalog)
        return (
            result.core_error is None
            and not result.field_errors
            and result.violated_rules == wanted
        )

    def find_order(wanted: frozenset[str]) -> TestRequest:
        for index, items in enumerate(_order_candidates(spec, catalog)):
            if index >= MAX_FIXTURE_ORDER_CANDIDATES:
                break
            candidate = parse(items, base_fields)
            if candidate is not None and matches(candidate, wanted):
                return candidate
        target = next(iter(wanted), "positive")
        raise FakeFixtureError("FAKE_FIXTURE_NO_ISOLATED_CASE:" + target)

    positive = find_order(frozenset())
    cases: list[dict[str, Any]] = []

    def add(
        case_id: str,
        refs: list[str],
        action: str,
        page: str | None,
        request: TestRequest | None,
        status: int,
        fields: list[str],
        error: str | None,
        delta: int,
    ) -> None:
        cases.append(
            {
                "case_id": case_id,
                "requirement_ids": refs,
                "action": action,
                "page_id": page,
                "request": request.model_dump(mode="json") if request is not None else None,
                "expected": {
                    "status": status,
                    "error_code": error,
                    "contains_field_names": fields,
                    "order_count_delta": delta,
                },
            }
        )

    add(
        "fake_catalog",
        ["catalog_view"],
        "catalog_get",
        None,
        None,
        200,
        ["product_id", "name", "price_krw", "available"],
        None,
        0,
    )
    add(
        "fake_cart",
        ["cart"],
        "page_get",
        "index",
        None,
        200,
        ["quantity", *[field.name for field in spec.order_fields]],
        None,
        0,
    )
    add(
        "fake_confirmation",
        ["order_confirmation"],
        "page_get",
        "confirmation",
        None,
        200,
        [],
        None,
        0,
    )
    add(
        "fake_valid_order",
        ["order_submit", *[rule.rule_id for rule in spec.business_rules]],
        "order_submit",
        None,
        positive,
        201,
        ["order_ref", "total_amount_krw"],
        None,
        1,
    )
    for index, rule in enumerate(spec.business_rules):
        wanted = frozenset({rule.rule_id})
        negative: TestRequest | None = None
        if rule.kind in {"min_total", "max_quantity"}:
            negative = find_order(wanted)
        else:
            values = (
                [None]
                if rule.kind == "required_field"
                else [f"{minute // 60:02d}:{minute % 60:02d}" for minute in range(1440)]
            )
            for value in values:
                fields = {**base_fields, str(rule.target_field): value}
                candidate = parse([item.model_dump(mode="json") for item in positive.items], fields)
                if candidate is not None and matches(candidate, wanted):
                    negative = candidate
                    break
        if negative is None:
            raise FakeFixtureError("FAKE_FIXTURE_NO_ISOLATED_CASE:" + rule.rule_id)
        add(
            f"fake_rule_negative_{index:02d}",
            [rule.rule_id],
            "order_submit",
            None,
            negative,
            422,
            [],
            "BUSINESS_RULE_VIOLATION",
            0,
        )
    plan = TestPlan.model_validate_json(
        json.dumps(
            {
                "schema_version": "1.0",
                "run_id": str(spec.run_id),
                "recovery_spec_sha256": contract_digest(spec),
                "cases": cases,
            }
        )
    )
    validate_test_plan_against_spec(plan, spec, contract_digest(spec))
    for authored in plan.cases:
        if check_authored_case(authored, spec, catalog) is not None:
            raise FakeFixtureError("FAKE_FIXTURE_INCONSISTENT_CASE:" + authored.case_id)
    return plan


_BANNER = "# HAND_AUTHORED FAKE test fixture; NOT model-generated.\n"
_VALIDATOR = """def validate_order(order, catalog):
    errors = []
    values = order.get('fields', {})
    declared = {field['name']: field for field in FIELDS}
    required_targets = {rule['target_field'] for rule in RULES if rule['kind'] == 'required_field'}
    for name in ('pickup_time', 'table_number', 'allergy_memo'):
        value = values.get(name)
        field = declared.get(name)
        if field is None:
            if value is not None:
                errors.append({'field': name, 'code': 'FIELD_DISABLED'})
            continue
        if value is None:
            if field['required'] and name not in required_targets:
                errors.append({'field': name, 'code': 'REQUIRED_FIELD'})
            continue
        kind = field['value_type']
        if kind in ('string', 'enum', 'local_time') and not isinstance(value, str):
            errors.append({'field': name, 'code': 'INVALID_FIELD'})
        if kind == 'integer' and (not isinstance(value, int) or isinstance(value, bool)):
            errors.append({'field': name, 'code': 'INVALID_FIELD'})
        if kind == 'enum' and value not in field['enum_values']:
            errors.append({'field': name, 'code': 'INVALID_FIELD'})
        if field['max_length'] is not None and isinstance(value, str) and len(value) > field['max_length']:
            errors.append({'field': name, 'code': 'MAX_LENGTH'})
    products = {product['product_id']: product for product in catalog['products']}
    total = 0
    core_valid = True
    seen = set()
    items = order.get('items', [])
    if not items or len(items) > 20 or not isinstance(order.get('customer_alias'), str) or not order['customer_alias'].strip() or len(order['customer_alias']) > 40:
        core_valid = False
    if order.get('schema_version') != '1.0' or order.get('catalog_version') != catalog['catalog_version']:
        core_valid = False
    for item in items:
        quantity = item.get('quantity')
        product_id = item.get('product_id')
        product = products.get(product_id)
        if not isinstance(quantity, int) or isinstance(quantity, bool) or not 1 <= quantity <= 99 or product_id in seen or product is None or not product['available']:
            core_valid = False
        else:
            total += quantity * product['price_krw']
        seen.add(product_id)
    if total > 2147483647:
        core_valid = False
    if not core_valid:
        errors.append({'field': 'order', 'code': 'INVALID_REQUEST'})
    for rule in RULES:
        kind = rule['kind']
        target = rule['target_field']
        value = values.get(target)
        params = rule['parameters']
        failed = kind == 'required_field' and value is None
        if kind == 'min_total' and core_valid:
            failed = total < params['min_total_krw']
        if kind == 'max_quantity':
            failed = any(isinstance(item.get('quantity'), int) and item['quantity'] > params['max_per_item'] for item in items)
        if kind == 'allowed_time_window' and value is not None:
            failed = not isinstance(value, str) or not params['time_start'] <= value <= params['time_end']
        if failed:
            errors.append({'field': target or 'order', 'code': 'BUSINESS_RULE_VIOLATION'})
    return {'accepted': not errors, 'errors': errors}
"""


def build_generated_output(spec: RecoverySpec) -> GenerationOutput:
    """Return an explicitly FAKE positive source fixture bound to supplied Spec."""
    fields = [
        field.model_dump(mode="json", exclude={"evidence_refs"}) for field in spec.order_fields
    ]
    rules = [
        rule.model_dump(mode="json", exclude={"evidence_refs", "statement"})
        for rule in spec.business_rules
    ]
    routes = (
        _BANNER
        + "FIELDS = "
        + repr(fields)
        + """
def handle(request):
    return {'template_id': request['page_id'], 'context': {
        'title': 'HAND_AUTHORED FAKE fixture', 'catalog': request['catalog'],
        'products': request['catalog']['products'], 'fields': FIELDS,
        'message': 'Synthetic container test only',
    }}
"""
    )
    validator = (
        _BANNER + "FIELDS = " + repr(fields) + "\nRULES = " + repr(rules) + "\n" + _VALIDATOR
    )
    controls: list[str] = []
    for field in spec.order_fields:
        input_type = {"integer": "number", "local_time": "time"}.get(field.value_type, "text")
        required = " required" if field.required else ""
        limit = f' maxlength="{field.max_length}"' if field.max_length is not None else ""
        controls.append(
            f'<label>{field.name}<input name="{field.name}" type="{input_type}"{required}{limit}></label>'
        )
    head = '<!DOCTYPE html><html lang="en"><head><title>FAKE fixture</title><link rel="stylesheet" href="/static/generated.css"></head><body><main><h1>{{ title|e }}</h1>'
    form = (
        '<form action="/checkout" method="POST"><input name="customer_alias" type="text" maxlength="40" required>'
        "{% for product in products %}<label>{{ product.name|e }} {{ product.price_krw }} KRW"
        '<input name="quantity__{{ product.product_id }}" type="number" min="0" max="99" value="0"></label>{% endfor %}'
        + "".join(controls)
        + '<button type="submit">Submit synthetic order</button></form>'
    )
    end = "</main></body></html>"
    contents = {
        "generated/routes.py": routes,
        "generated/validation.py": validator,
        "generated/mapping.json": json.dumps(
            {
                "schema_version": "1.0",
                "fields": [field.name for field in spec.order_fields],
                "required_fields": [field.name for field in spec.order_fields if field.required],
                "rule_ids": [rule.rule_id for rule in spec.business_rules],
                "pages": {"index": "index", "checkout": "checkout", "confirmation": "confirmation"},
            }
        ),
        "generated/templates/index.html": head + form + end,
        "generated/templates/checkout.html": head + form + end,
        "generated/templates/confirmation.html": head
        + "<p>FAKE generic acknowledgement; no stored receipt.</p>"
        + end,
        "generated/static/generated.css": "/* HAND_AUTHORED FAKE */ body { color: black; background-color: white; } main { max-width: 960px; margin: 0; }",
    }
    return GenerationOutput.model_validate_json(
        json.dumps(
            {
                "schema_version": "1.0",
                "run_id": str(spec.run_id),
                "recovery_spec_sha256": contract_digest(spec),
                "files": [
                    {"path": path, "content_utf8": contents[path]} for path in GENERATED_PATHS
                ],
                "implemented_requirement_ids": [feature.feature_id for feature in spec.features]
                + [rule.rule_id for rule in spec.business_rules],
                "unresolved_requirement_ids": [],
            }
        )
    )
