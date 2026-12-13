"""Independent checks for trusted pricing and canonical order identity."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from packages.contracts.models import CanonicalOrderRequest, CatalogSnapshot
from packages.contracts.ordering import (
    OrderValidationError,
    build_stored_order,
    load_catalog_json,
    order_digest,
    price_order,
    request_digest,
    validate_primary_rules,
    verify_stored_order,
)

pytestmark = pytest.mark.phase2
ROOT = Path(__file__).resolve().parents[2]


def catalog(pack: str = "dev_a") -> CatalogSnapshot:
    return load_catalog_json((ROOT / "evidence" / pack / "catalog.json").read_text("utf-8"))


def request(pack: str = "dev_a", **changes: object) -> CanonicalOrderRequest:
    value: dict[str, object] = {
        "schema_version": "1.0",
        "catalog_version": pack + "_v1",
        "items": [{"product_id": "rice" if pack == "dev_a" else "coffee", "quantity": 1}],
        "customer_alias": "synthetic guest",
        "fields": {
            "pickup_time": "12:30" if pack == "dev_a" else None,
            "table_number": 7 if pack == "dev_b" else None,
            "allergy_memo": None,
        },
    }
    value.update(changes)
    return CanonicalOrderRequest.model_validate_json(json.dumps(value))


def test_prices_come_from_the_trusted_catalog_and_use_integer_totals() -> None:
    req = request(
        items=[{"product_id": "tea", "quantity": 1}, {"product_id": "rice", "quantity": 2}]
    )
    priced, total = price_order(req, catalog())
    assert [(p.product_id, p.quantity, p.unit_price_krw) for p in priced] == [
        ("rice", 2, 5000),
        ("tea", 1, 1500),
    ]
    assert total == 11_500 and type(total) is int


def test_request_identity_normalizes_item_order_and_unicode() -> None:
    a = request(
        customer_alias="\u00e9",
        items=[{"product_id": "rice", "quantity": 1}, {"product_id": "tea", "quantity": 2}],
    )
    b = request(
        customer_alias="e\u0301",
        items=[{"product_id": "tea", "quantity": 2}, {"product_id": "rice", "quantity": 1}],
    )
    assert request_digest(a) == request_digest(b)
    assert request_digest(a) != request_digest(request(customer_alias="different"))


def test_catalog_hash_is_canonical_and_supplied_hash_cannot_lie() -> None:
    raw = json.loads((ROOT / "evidence/dev_a/catalog.json").read_text("utf-8"))
    first = load_catalog_json(json.dumps(raw, indent=2))
    assert load_catalog_json(json.dumps(raw, separators=(",", ":"))).sha256 == first.sha256
    raw["sha256"] = first.sha256
    assert load_catalog_json(json.dumps(raw)).sha256 == first.sha256
    raw["products"][0]["price_krw"] += 1
    with pytest.raises((OrderValidationError, ValueError)):
        load_catalog_json(json.dumps(raw))


@pytest.mark.parametrize("value", [1.5, True, "5000"])
def test_catalog_rejects_non_integer_prices(value: object) -> None:
    raw = json.loads((ROOT / "evidence/dev_a/catalog.json").read_text("utf-8"))
    raw["products"][0]["price_krw"] = value
    with pytest.raises((ValidationError, OrderValidationError, ValueError)):
        load_catalog_json(json.dumps(raw))


def test_wrong_catalog_version_is_a_conflict() -> None:
    with pytest.raises(OrderValidationError) as error:
        price_order(request(catalog_version="old_version"), catalog())
    assert error.value.code == "CATALOG_VERSION_CONFLICT"
    assert error.value.status_code == 409


def test_unknown_product_and_unavailable_product_are_rejected() -> None:
    with pytest.raises(OrderValidationError):
        price_order(request(items=[{"product_id": "missing", "quantity": 1}]), catalog())
    snapshot = catalog()
    snapshot.products[0].available = False
    with pytest.raises(OrderValidationError) as error:
        price_order(request(), snapshot)
    assert error.value.code == "PRODUCT_UNAVAILABLE"


def test_integer_total_has_a_bound_before_storage() -> None:
    snapshot = catalog()
    snapshot.products[0].price_krw = 2_147_483_647
    with pytest.raises(OrderValidationError) as error:
        price_order(request(items=[{"product_id": "rice", "quantity": 2}]), snapshot)
    assert error.value.code == "TOTAL_AMOUNT_LIMIT"


@pytest.mark.parametrize("pack", ["dev_a", "dev_b"])
def test_fixed_primary_profiles_accept_their_documented_valid_case(pack: str) -> None:
    req = request(pack)
    _, total = price_order(req, catalog(pack))
    validate_primary_rules(req, pack, total)


@pytest.mark.parametrize(
    ("pack", "fields", "quantity", "total"),
    [
        ("dev_a", {"pickup_time": None, "table_number": None, "allergy_memo": None}, 1, 5000),
        ("dev_a", {"pickup_time": "12:30", "table_number": 2, "allergy_memo": None}, 1, 5000),
        ("dev_a", {"pickup_time": "12:30", "table_number": None, "allergy_memo": None}, 1, 4999),
        ("dev_b", {"pickup_time": None, "table_number": None, "allergy_memo": None}, 1, 5000),
        ("dev_b", {"pickup_time": "12:30", "table_number": 2, "allergy_memo": None}, 1, 5000),
        ("dev_b", {"pickup_time": None, "table_number": 2, "allergy_memo": "unsupported"}, 1, 5000),
        ("dev_b", {"pickup_time": None, "table_number": 2, "allergy_memo": None}, 5, 25_000),
    ],
)
def test_primary_profile_boundaries_reject_invalid_requests(
    pack: str, fields: dict[str, object], quantity: int, total: int
) -> None:
    req = request(pack, fields=fields, items=[{"product_id": "rice", "quantity": quantity}])
    with pytest.raises(OrderValidationError) as error:
        validate_primary_rules(req, pack, total)
    assert error.value.code == "BUSINESS_RULE_VIOLATION"


def test_unknown_profile_is_not_silently_treated_as_a_known_profile() -> None:
    with pytest.raises((OrderValidationError, ValueError)):
        validate_primary_rules(request(), "unrecognized", 5000)


def test_stored_order_has_recomputable_request_and_business_digest() -> None:
    req = request()
    key = uuid4()
    order = build_stored_order(req, key, catalog())
    verify_stored_order(order)
    assert order.idempotency_key == key
    assert order.request_digest == request_digest(req)
    assert order.order_digest == order_digest(req, order.priced_items, order.total_amount_krw)
    assert order.source == "primary" and order.source_local_seq is None
    assert order.total_amount_krw == 5000


@pytest.mark.parametrize("digest_field", ["request_digest", "order_digest"])
def test_stored_digest_columns_are_not_accepted_without_recomputation(digest_field: str) -> None:
    order = build_stored_order(request(), uuid4(), catalog())
    corrupt = order.model_copy(update={digest_field: "0" * 64})
    with pytest.raises(OrderValidationError) as error:
        verify_stored_order(corrupt)
    assert error.value.code == "STORED_ORDER_CORRUPT"


def test_payload_tamper_with_old_digest_is_detected() -> None:
    order = build_stored_order(request(), uuid4(), catalog())
    corrupt_request = order.normalized_request.model_copy(update={"customer_alias": "changed"})
    corrupt = order.model_copy(update={"normalized_request": corrupt_request})
    with pytest.raises(OrderValidationError):
        verify_stored_order(corrupt)


def test_pricing_change_alters_business_digest_without_changing_request_identity() -> None:
    req = request()
    priced, total = price_order(req, catalog())
    changed_priced = [priced[0].model_copy(update={"unit_price_krw": 6000})]
    assert order_digest(req, priced, total) != order_digest(req, changed_priced, 6000)
    assert request_digest(req) == request_digest(req.model_copy())
