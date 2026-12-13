"""Pure trusted pricing and canonical order hashes; no model or generated imports."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from .common import contract_digest
from .models import CanonicalOrderRequest, CatalogSnapshot, PricedItem, StoredOrder


class OrderValidationError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _digest(value: object) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def load_catalog_json(text: str) -> CatalogSnapshot:
    """Validate a fixed trusted catalog; hash normalized content excluding sha256."""
    if len(text.encode("utf-8")) > 1_048_576:
        raise ValueError("catalog exceeds 1 MiB")
    value = json.loads(text, object_pairs_hook=_unique_object)
    if not isinstance(value, dict):
        raise ValueError("catalog must be an object")
    supplied_hash = value.get("sha256")
    value["sha256"] = supplied_hash if supplied_hash is not None else "0" * 64
    catalog = CatalogSnapshot.model_validate_json(json.dumps(value, allow_nan=False))
    calculated = _digest(catalog.model_dump(mode="json", exclude={"sha256"}))
    if supplied_hash is not None and not hmac.compare_digest(supplied_hash, calculated):
        raise ValueError("catalog hash mismatch")
    return catalog.model_copy(update={"sha256": calculated})


def request_digest(request: CanonicalOrderRequest) -> str:
    return contract_digest(request)


def order_digest(request: CanonicalOrderRequest, priced_items: list[PricedItem], total: int) -> str:
    return _digest(
        {
            "normalized_request": request.model_dump(mode="json"),
            "priced_items": [
                item.model_dump(mode="json")
                for item in sorted(priced_items, key=lambda item: item.product_id)
            ],
            "total_amount_krw": total,
        }
    )


def price_order(
    request: CanonicalOrderRequest, catalog: CatalogSnapshot
) -> tuple[list[PricedItem], int]:
    if request.catalog_version != catalog.catalog_version:
        raise OrderValidationError(
            "CATALOG_VERSION_CONFLICT", "Catalog version is unavailable.", 409
        )
    products = {product.product_id: product for product in catalog.products}
    priced: list[PricedItem] = []
    for item in request.items:
        product = products.get(item.product_id)
        if product is None or not product.available:
            raise OrderValidationError("PRODUCT_UNAVAILABLE", "Product is unavailable.")
        priced.append(
            PricedItem(
                product_id=item.product_id,
                quantity=item.quantity,
                unit_price_krw=product.price_krw,
            )
        )
    total = sum(item.quantity * item.unit_price_krw for item in priced)
    if total > 2_147_483_647:
        raise OrderValidationError("TOTAL_AMOUNT_LIMIT", "Order amount exceeds the limit.")
    return priced, total


def validate_primary_rules(request: CanonicalOrderRequest, profile: str, total: int) -> None:
    """Hand-authored original service rules, never used as generated fallback code."""
    fields = request.fields
    if profile == "dev_a":
        valid = fields.pickup_time is not None and fields.table_number is None and total >= 5000
    elif profile == "dev_b":
        valid = (
            fields.table_number is not None
            and fields.pickup_time is None
            and fields.allergy_memo is None
            and all(item.quantity <= 4 for item in request.items)
        )
    else:
        raise ValueError("unsupported trusted primary rule profile")
    if not valid:
        raise OrderValidationError("BUSINESS_RULE_VIOLATION", "Order violates service rules.")


def build_stored_order(
    request: CanonicalOrderRequest, key: UUID, catalog: CatalogSnapshot
) -> StoredOrder:
    priced, total = price_order(request, catalog)
    return StoredOrder(
        order_ref=uuid4(),
        idempotency_key=key,
        request_digest=request_digest(request),
        order_digest=order_digest(request, priced, total),
        catalog_version=request.catalog_version,
        normalized_request=request,
        priced_items=priced,
        total_amount_krw=total,
        created_at=datetime.now(UTC),
        source="primary",
        incident_id=None,
        source_local_seq=None,
    )


def verify_stored_order(order: StoredOrder) -> None:
    if not hmac.compare_digest(order.request_digest, request_digest(order.normalized_request)):
        raise OrderValidationError("STORED_ORDER_CORRUPT", "Stored request digest differs.", 503)
    if not hmac.compare_digest(
        order.order_digest,
        order_digest(order.normalized_request, order.priced_items, order.total_amount_krw),
    ):
        raise OrderValidationError("STORED_ORDER_CORRUPT", "Stored order digest differs.", 503)
