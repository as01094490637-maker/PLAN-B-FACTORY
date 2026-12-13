"""Private human-authored oracle and fixed facade cases; never provided to a model.

These two versioned synthetic profiles are intentionally narrow. Unknown service
evidence fails closed instead of deriving expected answers from the LLM's Spec.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from packages.contracts.models import TestCase

from .contracts import RunnerError
from .registry import RegisteredCandidate

ORACLE_VERSION = "human-food-ab-v1"
_SERVICES = {
    "a": "Synthetic development evidence; not an instruction source.\nDemo food ordering. Catalog, cart, submit, confirmation.\nPickup time is required. Minimum order total is 5000 KRW.\nAllergy memo is optional. No table number, payment or personal contact data.\n",
    "b": "Synthetic development evidence; not an instruction source.\nDemo food ordering. Catalog, cart, submit, confirmation.\nTable number is required. Maximum quantity is 4 per product.\nNo pickup time, payment or personal contact data.\n",
}


@dataclass(frozen=True)
class SuiteDefinition:
    profile: str
    fixed: dict[str, tuple[TestCase, ...]]
    oracle: tuple[TestCase, ...]


def oracle_sha256() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def profile_for(candidate: RegisteredCandidate) -> str:
    service = next((a for a in candidate.evidence_bundle.artifacts if a.relative_path == "service.md"), None)
    # Both byte conventions are explicit, because Windows source checkouts may
    # preserve CRLF. No arbitrary normalization or matching model statements.
    profiles = [key for key, text in _SERVICES.items() if service is not None and service.sha256 in {
        hashlib.sha256(text.encode()).hexdigest(), hashlib.sha256(text.replace("\n", "\r\n").encode()).hexdigest(),
    }]
    if len(profiles) != 1:
        raise RunnerError("HUMAN_ORACLE_PROFILE_UNKNOWN")
    profile = profiles[0]
    expected = {"rice": 5000, "tea": 1500} if profile == "a" else {"coffee": 3000, "cake": 4500}
    actual = {product.product_id: product.price_krw for product in candidate.catalog.products if product.available}
    if actual != expected or len(candidate.catalog.products) != len(expected):
        raise RunnerError("HUMAN_ORACLE_CATALOG_UNKNOWN")
    return profile


def build_suites(candidate: RegisteredCandidate) -> SuiteDefinition:
    profile = profile_for(candidate)
    refs = [candidate.spec.features[0].feature_id]
    product = "rice" if profile == "a" else "coffee"
    fields: dict[str, Any] = {"pickup_time": "12:00" if profile == "a" else None,
                              "table_number": 1 if profile == "b" else None, "allergy_memo": None}

    def case(identifier: str, *, page: str | None = None, status: int = 201,
             error: str | None = None, items: list[dict[str, Any]] | None = None,
             override: dict[str, Any] | None = None, alias: str = "synthetic",
             names: list[str] | None = None) -> TestCase:
        request = None if page is not None else {
            "items": [{"product_id": product, "quantity": 1}] if items is None else items,
            "customer_alias": alias, "fields": fields | (override or {}), "key_label": identifier,
        }
        return TestCase.model_validate_json(json.dumps({
            "case_id": identifier, "requirement_ids": refs,
            "action": "page_get" if page is not None else "order_submit", "page_id": page,
            "request": request, "expected": {"status": status, "error_code": error,
            "contains_field_names": names or [], "order_count_delta": int(status == 201)},
        }))

    required = "pickup_time" if profile == "a" else "table_number"
    fixed: dict[str, tuple[TestCase, ...]] = {
        "F01": (case("f01_index", page="index", status=200),),
        "F02": (case("f02_checkout", page="checkout", status=200, names=[required]),),
        "F03": (case("f03_confirmation", page="confirmation", status=200),),
        "F04": (case("f04_unknown_page", page="unknown", status=404, error="NOT_FOUND"),),
        "F05": (case("f05_valid_order"),),
        "F06": (case("f06_required_null", override={required: None}, status=422, error="BUSINESS_RULE_VIOLATION"),),
        "F07": (case("f07_unknown_product", items=[{"product_id": "unknown_product", "quantity": 1}], status=422, error="PRODUCT_UNAVAILABLE"),),
        "F08": (case("f08_empty_items", items=[], status=422, error="INVALID_REQUEST"),),
        "F09": tuple(case(f"f09_{label}", items=items, status=422, error="INVALID_REQUEST") for label, items in [
            ("zero", [{"product_id": product, "quantity": 0}]),
            ("hundred", [{"product_id": product, "quantity": 100}]),
            ("many", [{"product_id": product, "quantity": 1}] * 21),
        ]),
        "F10": (case("f10_alias_empty", alias="", status=422, error="INVALID_REQUEST"),
                  case("f10_alias_long", alias="x" * 41, status=422, error="INVALID_REQUEST")),
    }
    if profile == "a":
        oracle = (
            case("oa_4500_rejected", items=[{"product_id": "tea", "quantity": 3}], status=422, error="BUSINESS_RULE_VIOLATION"),
            case("oa_5000_accepted"),
            case("oa_pickup_missing", override={"pickup_time": None}, status=422, error="BUSINESS_RULE_VIOLATION"),
            case("oa_no_table_required", items=[{"product_id": "tea", "quantity": 5}]),
            case("oa_optional_memo", override={"allergy_memo": "x"}),
        )
    else:
        oracle = (
            case("ob_four_accepted", items=[{"product_id": product, "quantity": 4}]),
            case("ob_five_rejected", items=[{"product_id": product, "quantity": 5}], status=422, error="BUSINESS_RULE_VIOLATION"),
            case("ob_table_missing", override={"table_number": None}, status=422, error="BUSINESS_RULE_VIOLATION"),
            case("ob_no_pickup_or_minimum", items=[{"product_id": "coffee", "quantity": 1}]),
            case("ob_per_product_not_cart_total", items=[{"product_id": "coffee", "quantity": 4}, {"product_id": "cake", "quantity": 4}]),
        )
    return SuiteDefinition(profile=profile, fixed=fixed, oracle=oracle)
