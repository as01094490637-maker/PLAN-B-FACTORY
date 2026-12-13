"""The stronger comparison adapts declared rules without code generation."""

import json
from pathlib import Path
from uuid import uuid4

import pytest

from packages.contracts.models import CanonicalOrderRequest, RecoverySpec
from packages.contracts.ordering import load_catalog_json
from packages.evaluation.baselines import evaluate_baseline

pytestmark = pytest.mark.phase2
ROOT = Path(__file__).resolve().parents[2]


def request(product: str = "rice", pickup: str | None = "12:30") -> CanonicalOrderRequest:
    return CanonicalOrderRequest.model_validate_json(
        json.dumps(
            {
                "schema_version": "1.0",
                "catalog_version": "dev_a_v1",
                "items": [{"product_id": product, "quantity": 1}],
                "customer_alias": "Synthetic",
                "fields": {"pickup_time": pickup, "table_number": None, "allergy_memo": None},
            }
        )
    )


def spec(minimum: int = 5000, start: str | None = None) -> RecoverySpec:
    artifact = str(uuid4())
    ref = {"artifact_id": artifact, "locator": "lines:1-1", "quote": "Synthetic rules"}
    rules: list[dict[str, object]] = [
        {
            "rule_id": "minimum",
            "kind": "min_total",
            "target_field": None,
            "parameters": {
                "min_total_krw": minimum,
                "max_per_item": None,
                "time_start": None,
                "time_end": None,
            },
            "statement": "Synthetic minimum",
            "evidence_refs": [ref],
        }
    ]
    if start:
        rules.append(
            {
                "rule_id": "window",
                "kind": "allowed_time_window",
                "target_field": "pickup_time",
                "parameters": {
                    "min_total_krw": None,
                    "max_per_item": None,
                    "time_start": start,
                    "time_end": "14:00",
                },
                "statement": "Synthetic pickup window",
                "evidence_refs": [ref],
            }
        )
    return RecoverySpec.model_validate_json(
        json.dumps(
            {
                "schema_version": "1.0",
                "run_id": str(uuid4()),
                "domain": "food_ordering",
                "catalog_version": "dev_a_v1",
                "evidence_bundle_sha256": "a" * 64,
                "features": [{"feature_id": "order_submit", "evidence_refs": [ref]}],
                "order_fields": [
                    {
                        "name": "pickup_time",
                        "value_type": "local_time",
                        "required": True,
                        "enum_values": None,
                        "max_length": None,
                        "evidence_refs": [ref],
                    }
                ],
                "business_rules": rules,
                "source_evidence_ids": [artifact],
                "unknowns": [],
            }
        )
    )


def test_s0_fixed_form_has_no_new_field_or_minimum_rule() -> None:
    catalog = load_catalog_json((ROOT / "evidence/dev_a/catalog.json").read_text("utf-8"))
    assert evaluate_baseline("S0", request("tea", None), catalog).accepted
    assert evaluate_baseline("S0", request(), catalog).errors == ("UNSUPPORTED_FIELD",)


def test_s1_supports_specified_required_and_minimum_rules() -> None:
    catalog = load_catalog_json((ROOT / "evidence/dev_a/catalog.json").read_text("utf-8"))
    assert evaluate_baseline("S1", request(), catalog, spec()).accepted
    assert not evaluate_baseline("S1", request("tea"), catalog, spec()).accepted
    assert not evaluate_baseline("S1", request(pickup=None), catalog, spec()).accepted
    assert not evaluate_baseline("S1", request(), catalog, spec(6500)).accepted


def test_s1_time_window_includes_both_boundaries() -> None:
    catalog = load_catalog_json((ROOT / "evidence/dev_a/catalog.json").read_text("utf-8"))
    for value in ("12:00", "14:00"):
        assert evaluate_baseline("S1", request(pickup=value), catalog, spec(start="12:00")).accepted
    assert not evaluate_baseline(
        "S1", request(pickup="11:59"), catalog, spec(start="12:00")
    ).accepted
    with pytest.raises(ValueError, match="explicit frozen"):
        evaluate_baseline("S1", request(), catalog)


def test_s1_rejects_incompatible_declared_field_type() -> None:
    catalog = load_catalog_json((ROOT / "evidence/dev_a/catalog.json").read_text("utf-8"))
    invalid = spec()
    invalid = invalid.model_copy(
        update={
            "order_fields": [invalid.order_fields[0].model_copy(update={"value_type": "integer"})]
        }
    )
    assert evaluate_baseline("S1", request(), catalog, invalid).errors == ("INVALID_SPEC",)
