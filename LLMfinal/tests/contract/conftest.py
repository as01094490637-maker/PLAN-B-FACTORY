"""Hand-authored valid contract payloads; no generated code is imported."""

from __future__ import annotations

from typing import Any

import pytest

pytestmark = pytest.mark.phase1

RUN_ID = "00000000-0000-4000-8000-000000000001"
INCIDENT_ID = "00000000-0000-4000-8000-000000000002"
CANDIDATE_ID = "00000000-0000-4000-8000-000000000003"
BUNDLE_ID = "00000000-0000-4000-8000-000000000004"
SPEC_ID = "00000000-0000-4000-8000-000000000005"
CATALOG_ID = "00000000-0000-4000-8000-000000000006"
SCHEMA_ID = "00000000-0000-4000-8000-000000000007"
ORDER_ID = "00000000-0000-4000-8000-000000000008"
KEY_ID = "00000000-0000-4000-8000-000000000009"
EVENT_ID = "00000000-0000-4000-8000-00000000000a"
NOW = "2026-11-16T01:00:00Z"
HASH = "a" * 64


def evidence_ref() -> dict[str, Any]:
    return {"artifact_id": SPEC_ID, "locator": "lines:1-1", "quote": "최소 주문 5,000원"}


def order() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "catalog_version": "dev_a_v1",
        "items": [{"product_id": "rice", "quantity": 1}],
        "customer_alias": "테스터",
        "fields": {"pickup_time": "12:30", "table_number": None, "allergy_memo": None},
    }


def artifact_binding() -> dict[str, Any]:
    return {
        "spec_sha256": HASH,
        "candidate_sha256": HASH,
        "test_plan_sha256": HASH,
        "oracle_version": "p0-v1",
        "oracle_sha256": HASH,
        "runtime_image_digest": "sha256:" + HASH,
        "catalog_sha256": HASH,
        "policy_sha256": HASH,
        "contract_version": "1.0",
    }


def stored_order() -> dict[str, Any]:
    return {
        "order_ref": ORDER_ID,
        "idempotency_key": KEY_ID,
        "request_digest": HASH,
        "order_digest": HASH,
        "catalog_version": "dev_a_v1",
        "normalized_request": order(),
        "priced_items": [{"product_id": "rice", "quantity": 1, "unit_price_krw": 5000}],
        "total_amount_krw": 5000,
        "created_at": NOW,
        "source": "fallback",
        "incident_id": INCIDENT_ID,
        "source_local_seq": 1,
    }


@pytest.fixture
def evidence_bundle_payload() -> dict[str, Any]:
    artifacts = [
        (SPEC_ID, "service_spec", "service.md", "text/markdown", None),
        (CATALOG_ID, "catalog", "catalog.json", "application/json", "dev_a_v1"),
        (SCHEMA_ID, "db_schema", "schema.sql", "application/sql", None),
    ]
    return {
        "schema_version": "1.0",
        "incident_id": INCIDENT_ID,
        "bundle_id": BUNDLE_ID,
        "artifacts": [
            {
                "artifact_id": artifact_id,
                "kind": kind,
                "relative_path": path,
                "media_type": media_type,
                "sha256": HASH,
                "bytes": 100,
                "captured_at": NOW,
                "catalog_version": catalog_version,
                "trust": "untrusted",
            }
            for artifact_id, kind, path, media_type, catalog_version in artifacts
        ],
        "bundle_sha256": HASH,
        "collected_at": NOW,
    }


@pytest.fixture
def recovery_spec_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "run_id": RUN_ID,
        "domain": "food_ordering",
        "catalog_version": "dev_a_v1",
        "evidence_bundle_sha256": HASH,
        "features": [
            {"feature_id": name, "evidence_refs": [evidence_ref()]}
            for name in ("catalog_view", "cart", "order_submit", "order_confirmation")
        ],
        "order_fields": [
            {
                "name": "pickup_time",
                "value_type": "local_time",
                "required": True,
                "enum_values": None,
                "max_length": None,
                "evidence_refs": [evidence_ref()],
            }
        ],
        "business_rules": [
            {
                "rule_id": "minimum_order",
                "kind": "min_total",
                "target_field": None,
                "parameters": {
                    "min_total_krw": 5000,
                    "max_per_item": None,
                    "time_start": None,
                    "time_end": None,
                },
                "statement": "최소 주문금액 5000원",
                "evidence_refs": [evidence_ref()],
            }
        ],
        "source_evidence_ids": [SPEC_ID, CATALOG_ID, SCHEMA_ID],
        "unknowns": [],
    }


@pytest.fixture
def order_payload() -> dict[str, Any]:
    return order()


@pytest.fixture
def test_plan_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "run_id": RUN_ID,
        "recovery_spec_sha256": HASH,
        "cases": [
            {
                "case_id": "submit_valid_order",
                "requirement_ids": ["order_submit", "minimum_order"],
                "action": "order_submit",
                "page_id": None,
                "request": {
                    "items": [{"product_id": "rice", "quantity": 1}],
                    "customer_alias": "테스터",
                    "fields": {
                        "pickup_time": "12:30",
                        "table_number": None,
                        "allergy_memo": None,
                    },
                    "key_label": "same_order",
                },
                "expected": {
                    "status": 201,
                    "error_code": None,
                    "contains_field_names": ["order_ref"],
                    "order_count_delta": 1,
                },
            }
        ],
    }


@pytest.fixture
def generation_output_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "run_id": RUN_ID,
        "recovery_spec_sha256": HASH,
        "files": [
            {"path": path, "content_utf8": "# hand-authored fixture\n"}
            for path in (
                "generated/routes.py",
                "generated/validation.py",
                "generated/mapping.json",
                "generated/templates/index.html",
                "generated/templates/checkout.html",
                "generated/templates/confirmation.html",
                "generated/static/generated.css",
            )
        ],
        "implemented_requirement_ids": ["catalog_view", "order_submit"],
        "unresolved_requirement_ids": [],
    }


@pytest.fixture
def worker_request_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "request_id": EVENT_ID,
        "candidate_id": CANDIDATE_ID,
        "operation": "validate_order",
        "method": "POST",
        "page_id": None,
        "order": order(),
        "catalog": {
            "catalog_version": "dev_a_v1",
            "captured_at": NOW,
            "currency": "KRW",
            "products": [
                {"product_id": "rice", "name": "밥", "price_krw": 5000, "available": True}
            ],
            "sha256": HASH,
        },
        "spec_sha256": HASH,
    }


@pytest.fixture
def worker_response_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "request_id": EVENT_ID,
        "outcome": "ok",
        "html": None,
        "accepted": True,
        "errors": [],
        "implemented_route": None,
    }


@pytest.fixture
def security_report_payload() -> dict[str, Any]:
    return {
        "candidate_id": CANDIDATE_ID,
        "candidate_sha256": HASH,
        "policy_version": "p0-v1",
        "policy_sha256": HASH,
        "checks": [
            {
                "check_id": "python_import_allowlist",
                "status": "pass",
                "file": "generated/routes.py",
                "line": 1,
                "reason": "allowed imports only",
            }
        ],
        "fatal_count": 0,
        "scanned_at": NOW,
    }


@pytest.fixture
def verification_report_payload() -> dict[str, Any]:
    counts = {"required": 2, "executed": 2, "passed": 2, "failed": 0, "skipped": 0}
    return {
        "report_id": "00000000-0000-4000-8000-00000000000b",
        "run_id": RUN_ID,
        "candidate_id": CANDIDATE_ID,
        "artifact_binding": artifact_binding(),
        "security_report_sha256": HASH,
        "fixed_tests": counts.copy(),
        "authored_tests": counts.copy(),
        "oracle_tests": counts.copy(),
        "timeout": False,
        "sandbox_profile_sha256": HASH,
        "started_at": NOW,
        "completed_at": "2026-11-16T01:00:01Z",
        "eligible": True,
    }


@pytest.fixture
def approval_payload() -> dict[str, Any]:
    return {
        "approval_id": "00000000-0000-4000-8000-00000000000c",
        "action": "ACTIVATE",
        "run_id": RUN_ID,
        "expected_revision": 2,
        "epoch": 1,
        "artifact_binding": artifact_binding(),
        "verification_report_sha256": HASH,
        "reconciliation_report_sha256": None,
        "frozen_hwm": None,
        "expires_at": "2026-11-16T01:05:00Z",
    }


@pytest.fixture
def sync_batch_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "run_id": RUN_ID,
        "incident_id": INCIDENT_ID,
        "epoch": 1,
        "frozen_hwm": 1,
        "frozen_source_sha256": HASH,
        "events": [
            {
                "event_id": EVENT_ID,
                "source_local_seq": 1,
                "fallback_order_ref": ORDER_ID,
                "idempotency_key": KEY_ID,
                "request_digest": HASH,
                "order_digest": HASH,
                "stored_order": stored_order(),
            }
        ],
    }


@pytest.fixture
def reconciliation_payload() -> dict[str, Any]:
    return {
        "run_id": RUN_ID,
        "epoch": 1,
        "frozen_hwm": 1,
        "source_sha256": HASH,
        "source_count": 1,
        "receipt_count": 1,
        "target_matched_count": 1,
        "missing_keys": [],
        "unexpected_receipt_keys": [],
        "duplicate_keys": [],
        "request_digest_mismatches": [],
        "order_digest_mismatches": [],
        "orphan_outbox_refs": [],
        "missing_outbox_refs": [],
        "unresolved_unknown_primary_keys": [],
        "unacknowledged_committed_count": 0,
        "client_ack_missing_keys": None,
        "exact": True,
        "report_sha256": HASH,
        "checked_at": NOW,
    }


@pytest.fixture
def incident_signal_payload() -> dict[str, Any]:
    return {
        "incident_id": INCIDENT_ID,
        "service": "primary",
        "checks": [
            {"probe": "readiness", "ok": False, "status": 503, "latency_ms": 1000},
            {"probe": "catalog", "ok": False, "status": 503, "latency_ms": 1000},
        ],
        "consecutive_failures": 3,
        "confirmed": True,
        "detected_at": NOW,
    }


@pytest.fixture
def transition_command_payload() -> dict[str, Any]:
    return {
        "command_id": EVENT_ID,
        "expected_revision": 2,
        "run_id": RUN_ID,
        "kind": "transition",
        "payload": {
            "current": "INCIDENT_CONFIRMED",
            "target": "CONTEXT_READY",
            "reason": "verified closed admission and source evidence",
            "observed_effect_sha256": HASH,
        },
    }


@pytest.fixture
def model_call_payload() -> dict[str, Any]:
    return {
        "call_id": EVENT_ID,
        "run_id": RUN_ID,
        "role": "planner",
        "mode": "FAKE",
        "provider_model_requested": "offline-fake",
        "provider_model_reported": None,
        "prompt_version": "p0-v1",
        "prompt_sha256": HASH,
        "input_artifact_hashes": [HASH],
        "response_id": None,
        "status": "completed",
        "attempt": 6,
        "input_tokens": None,
        "output_tokens": None,
        "cached_tokens": None,
        "latency_ms": 1,
        "cost_usd": None,
        "pricing_version": None,
        "error_code": None,
    }


@pytest.fixture
def evaluation_payload() -> dict[str, Any]:
    return {
        "run_id": RUN_ID,
        "mode": "FAKE",
        "protocol_version": "p0-v1",
        "pack_id": "dev_a",
        "condition": "G",
        "success": True,
        "failure_stage": None,
        "timings": [],
        "feature_passed": 4,
        "feature_required": 4,
        "generation_attempts": 1,
        "orders_committed": 1,
        "orders_client_acked": None,
        "reconciliation_report_hash": HASH,
        "security_fixture_results": [],
        "model_call_ids": [EVENT_ID],
        "cost_usd": None,
        "source_commit": "a" * 40,
        "machine_profile_hash": HASH,
    }
