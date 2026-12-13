"""Independent examples of the Phase 1 trust-boundary contracts."""

from __future__ import annotations

import copy
import json
from typing import Any
from uuid import UUID

import pytest
from pydantic import BaseModel, ValidationError

from packages.contracts.common import IdempotencyConflict, ensure_same_request
from packages.contracts.models import (
    ApprovalRequest,
    CanonicalOrderRequest,
    EvaluationReport,
    EventEnvelope,
    EvidenceBundle,
    GenerationOutput,
    IncidentSignal,
    ModelCallRecord,
    ReconciliationReport,
    RecoverySpec,
    SecurityReport,
    SyncBatch,
    VerificationReport,
    WorkerRequest,
    WorkerResponse,
    WorkflowCommand,
    validate_spec_against_bundle,
    validate_test_plan_against_spec,
)
from packages.contracts.models import (
    TestPlan as ContractTestPlan,
)

pytestmark = pytest.mark.phase1


def validate(model: type[BaseModel], payload: dict[str, Any]) -> BaseModel:
    """Exercise the JSON transport boundary without Python-mode UUID coercion."""
    return model.model_validate_json(json.dumps(payload, ensure_ascii=False))


def replace(payload: dict[str, Any], path: str, value: Any) -> None:
    parent: Any = payload
    parts = path.split(".")
    for part in parts[:-1]:
        parent = parent[int(part)] if isinstance(parent, list) else parent[part]
    if isinstance(parent, list):
        parent[int(parts[-1])] = value
    else:
        parent[parts[-1]] = value


@pytest.mark.parametrize(
    ("model", "fixture_name"),
    [
        (EvidenceBundle, "evidence_bundle_payload"),
        (RecoverySpec, "recovery_spec_payload"),
        (CanonicalOrderRequest, "order_payload"),
        (ContractTestPlan, "test_plan_payload"),
        (GenerationOutput, "generation_output_payload"),
        (WorkerRequest, "worker_request_payload"),
        (WorkerResponse, "worker_response_payload"),
        (SecurityReport, "security_report_payload"),
        (VerificationReport, "verification_report_payload"),
        (ApprovalRequest, "approval_payload"),
        (SyncBatch, "sync_batch_payload"),
        (ReconciliationReport, "reconciliation_payload"),
        (IncidentSignal, "incident_signal_payload"),
        (WorkflowCommand, "transition_command_payload"),
        (ModelCallRecord, "model_call_payload"),
        (EvaluationReport, "evaluation_payload"),
    ],
)
def test_complete_contract_payloads_round_trip_without_data_loss(
    model: type[BaseModel], fixture_name: str, request: pytest.FixtureRequest
) -> None:
    payload = request.getfixturevalue(fixture_name)
    instance = validate(model, payload)
    assert json.loads(instance.model_dump_json()) == payload


@pytest.mark.parametrize(
    ("model", "fixture_name", "path", "invalid_value"),
    [
        (CanonicalOrderRequest, "order_payload", "schema_version", "2.0"),
        (CanonicalOrderRequest, "order_payload", "items.0.quantity", True),
        (CanonicalOrderRequest, "order_payload", "items.0.quantity", "1"),
        (CanonicalOrderRequest, "order_payload", "items.0.quantity", 1.0),
        (CanonicalOrderRequest, "order_payload", "items.0.quantity", 0),
        (CanonicalOrderRequest, "order_payload", "items.0.quantity", 100),
        (CanonicalOrderRequest, "order_payload", "customer_alias", "x" * 41),
        (CanonicalOrderRequest, "order_payload", "fields.allergy_memo", "x" * 201),
        (CanonicalOrderRequest, "order_payload", "fields.pickup_time", "24:00"),
        (CanonicalOrderRequest, "order_payload", "fields.table_number", True),
        (CanonicalOrderRequest, "order_payload", "items.0.product_id", "Rice"),
        (EvidenceBundle, "evidence_bundle_payload", "incident_id", "not-a-uuid"),
        (EvidenceBundle, "evidence_bundle_payload", "bundle_sha256", "A" * 64),
        (EvidenceBundle, "evidence_bundle_payload", "collected_at", "2026-11-16T01:00:00"),
        (EvidenceBundle, "evidence_bundle_payload", "artifacts.0.bytes", 1048577),
        (EvidenceBundle, "evidence_bundle_payload", "artifacts.0.bytes", True),
        (EvidenceBundle, "evidence_bundle_payload", "artifacts.0.trust", "trusted"),
        (EvidenceBundle, "evidence_bundle_payload", "artifacts.0.relative_path", "../secret.md"),
        (EvidenceBundle, "evidence_bundle_payload", "artifacts.0.relative_path", "C:/secret.md"),
        (EvidenceBundle, "evidence_bundle_payload", "artifacts.0.relative_path", "dir\\file.md"),
        (EvidenceBundle, "evidence_bundle_payload", "artifacts.0.relative_path", "sample.exe"),
        (RecoverySpec, "recovery_spec_payload", "features.0.evidence_refs", []),
        (RecoverySpec, "recovery_spec_payload", "order_fields.0.name", "phone_number"),
        (RecoverySpec, "recovery_spec_payload", "order_fields.0.required", "true"),
        (RecoverySpec, "recovery_spec_payload", "business_rules.0.kind", "python_expression"),
        (RecoverySpec, "recovery_spec_payload", "business_rules.0.parameters.min_total_krw", 1.5),
        (RecoverySpec, "recovery_spec_payload", "business_rules.0.parameters.min_total_krw", True),
        (
            RecoverySpec,
            "recovery_spec_payload",
            "business_rules.0.evidence_refs.0.quote",
            "x" * 241,
        ),
        (ContractTestPlan, "test_plan_payload", "cases", []),
        (ContractTestPlan, "test_plan_payload", "cases.0.requirement_ids", []),
        (ContractTestPlan, "test_plan_payload", "cases.0.action", "https://attacker.invalid"),
        (ContractTestPlan, "test_plan_payload", "cases.0.page_id", "https://attacker.invalid"),
        (ContractTestPlan, "test_plan_payload", "cases.0.expected.status", True),
        (ContractTestPlan, "test_plan_payload", "cases.0.expected.status", "201"),
        (ContractTestPlan, "test_plan_payload", "cases.0.expected.order_count_delta", True),
        (ContractTestPlan, "test_plan_payload", "cases.0.expected.order_count_delta", 1.0),
        (GenerationOutput, "generation_output_payload", "files.0.path", "generated/admin.py"),
        (GenerationOutput, "generation_output_payload", "files.0.path", "generated/../routes.py"),
        (GenerationOutput, "generation_output_payload", "files.0.path", "Generated/routes.py"),
        (GenerationOutput, "generation_output_payload", "files.0.content_utf8", "x" * 65537),
        (GenerationOutput, "generation_output_payload", "files.0.content_utf8", "한" * 21846),
        (VerificationReport, "verification_report_payload", "fixed_tests.passed", True),
        (VerificationReport, "verification_report_payload", "eligible", "true"),
        (ApprovalRequest, "approval_payload", "action", "FORCE_ACTIVATE"),
        (ApprovalRequest, "approval_payload", "expected_revision", -1),
        (ApprovalRequest, "approval_payload", "epoch", 1.0),
        (ApprovalRequest, "approval_payload", "expires_at", "2026-11-16T01:05:00"),
        (SyncBatch, "sync_batch_payload", "events.0.stored_order.total_amount_krw", 5000.0),
        (
            SyncBatch,
            "sync_batch_payload",
            "events.0.stored_order.priced_items.0.unit_price_krw",
            True,
        ),
    ],
)
def test_invalid_values_are_rejected_at_json_boundary(
    model: type[BaseModel],
    fixture_name: str,
    path: str,
    invalid_value: Any,
    request: pytest.FixtureRequest,
) -> None:
    payload = request.getfixturevalue(fixture_name)
    replace(payload, path, invalid_value)
    with pytest.raises(ValidationError):
        validate(model, payload)


@pytest.mark.parametrize("nested", [False, True])
def test_order_rejects_client_price_and_unknown_nested_fields(
    order_payload: dict[str, Any], nested: bool
) -> None:
    target = order_payload["items"][0] if nested else order_payload
    target["price_krw"] = 1
    with pytest.raises(ValidationError, match="extra_forbidden"):
        validate(CanonicalOrderRequest, order_payload)


def test_nullable_fields_are_required_but_accept_explicit_null(
    order_payload: dict[str, Any],
) -> None:
    order_payload["fields"] = {"pickup_time": None, "table_number": None, "allergy_memo": None}
    validate(CanonicalOrderRequest, order_payload)
    del order_payload["fields"]["table_number"]
    with pytest.raises(ValidationError, match="missing"):
        validate(CanonicalOrderRequest, order_payload)


def test_order_rejects_duplicate_products_and_more_than_twenty_distinct_items(
    order_payload: dict[str, Any],
) -> None:
    order_payload["items"] *= 2
    with pytest.raises(ValidationError):
        validate(CanonicalOrderRequest, order_payload)
    order_payload["items"] = [{"product_id": f"item_{n}", "quantity": 1} for n in range(21)]
    with pytest.raises(ValidationError):
        validate(CanonicalOrderRequest, order_payload)


def test_order_accepts_documented_upper_bounds(order_payload: dict[str, Any]) -> None:
    order_payload["items"] = [{"product_id": f"item_{n}", "quantity": 99} for n in range(20)]
    order_payload["customer_alias"] = "한" * 40
    order_payload["fields"] = {
        "pickup_time": "23:59",
        "table_number": 999,
        "allergy_memo": "한" * 200,
    }
    result = validate(CanonicalOrderRequest, order_payload)
    assert len(result.model_dump()["items"]) == 20


def test_evidence_accepts_exact_per_artifact_byte_limit(
    evidence_bundle_payload: dict[str, Any],
) -> None:
    evidence_bundle_payload["artifacts"][0]["bytes"] = 1048576
    validate(EvidenceBundle, evidence_bundle_payload)


def test_evidence_bundle_rejects_duplicate_ids_and_missing_mandatory_kind(
    evidence_bundle_payload: dict[str, Any],
) -> None:
    payload = copy.deepcopy(evidence_bundle_payload)
    payload["artifacts"][1]["artifact_id"] = payload["artifacts"][0]["artifact_id"]
    with pytest.raises(ValidationError):
        validate(EvidenceBundle, payload)
    evidence_bundle_payload["artifacts"] = evidence_bundle_payload["artifacts"][:2]
    with pytest.raises(ValidationError):
        validate(EvidenceBundle, evidence_bundle_payload)


def test_evidence_bundle_enforces_aggregate_bytes(evidence_bundle_payload: dict[str, Any]) -> None:
    original = evidence_bundle_payload["artifacts"][0]
    extra = []
    for n in range(6):
        artifact = copy.deepcopy(original)
        artifact["artifact_id"] = f"00000000-0000-4000-8000-{n + 100:012d}"
        artifact["relative_path"] = f"extra_{n}.md"
        artifact["bytes"] = 1048576
        extra.append(artifact)
    evidence_bundle_payload["artifacts"].extend(extra)
    with pytest.raises(ValidationError):
        validate(EvidenceBundle, evidence_bundle_payload)


def test_grounded_spec_matches_existing_bundle_metadata(
    recovery_spec_payload: dict[str, Any], evidence_bundle_payload: dict[str, Any]
) -> None:
    spec = RecoverySpec.model_validate_json(json.dumps(recovery_spec_payload))
    bundle = EvidenceBundle.model_validate_json(json.dumps(evidence_bundle_payload))
    assert validate_spec_against_bundle(spec, bundle) is None


@pytest.mark.parametrize("mismatch", ["bundle_hash", "unknown_artifact", "catalog_version"])
def test_grounded_spec_rejects_cross_artifact_binding_mismatch(
    recovery_spec_payload: dict[str, Any],
    evidence_bundle_payload: dict[str, Any],
    mismatch: str,
) -> None:
    if mismatch == "bundle_hash":
        recovery_spec_payload["evidence_bundle_sha256"] = "b" * 64
    elif mismatch == "unknown_artifact":
        recovery_spec_payload["source_evidence_ids"].append("00000000-0000-4000-8000-000000000099")
    else:
        recovery_spec_payload["catalog_version"] = "another_catalog"
    spec = RecoverySpec.model_validate_json(json.dumps(recovery_spec_payload))
    bundle = EvidenceBundle.model_validate_json(json.dumps(evidence_bundle_payload))
    with pytest.raises(ValueError):
        validate_spec_against_bundle(spec, bundle)


def test_evidence_refs_must_be_declared_and_resolve_to_bundle_artifacts(
    recovery_spec_payload: dict[str, Any], evidence_bundle_payload: dict[str, Any]
) -> None:
    unknown_id = "00000000-0000-4000-8000-000000000099"
    recovery_spec_payload["features"][0]["evidence_refs"][0]["artifact_id"] = unknown_id
    with pytest.raises(ValidationError):
        validate(RecoverySpec, recovery_spec_payload)
    recovery_spec_payload["source_evidence_ids"].append(unknown_id)
    spec = RecoverySpec.model_validate_json(json.dumps(recovery_spec_payload))
    bundle = EvidenceBundle.model_validate_json(json.dumps(evidence_bundle_payload))
    with pytest.raises(ValueError):
        validate_spec_against_bundle(spec, bundle)


def test_blocking_unknown_is_recordable_but_prevents_spec_ready(
    recovery_spec_payload: dict[str, Any], evidence_bundle_payload: dict[str, Any]
) -> None:
    recovery_spec_payload["unknowns"] = [
        {
            "subject": "minimum_order",
            "reason": "two evidence sources conflict",
            "severity": "blocking",
            "evidence_refs": [],
        }
    ]
    spec = RecoverySpec.model_validate_json(json.dumps(recovery_spec_payload))
    bundle = EvidenceBundle.model_validate_json(json.dumps(evidence_bundle_payload))
    with pytest.raises(ValueError, match="blocking"):
        validate_spec_against_bundle(spec, bundle)


def test_same_idempotency_key_requires_same_digest() -> None:
    key = UUID("00000000-0000-4000-8000-000000000009")
    assert ensure_same_request(key, "a" * 64, key, "a" * 64) is None
    with pytest.raises(IdempotencyConflict, match="IDEMPOTENCY_CONFLICT"):
        ensure_same_request(key, "b" * 64, key, "a" * 64)
    with pytest.raises(ValueError):
        ensure_same_request(key, "a" * 64, UUID(int=10), "a" * 64)


@pytest.mark.parametrize("field", ["url", "python", "shell", "expression"])
def test_testplan_dsl_rejects_arbitrary_execution_fields(
    test_plan_payload: dict[str, Any], field: str
) -> None:
    test_plan_payload["cases"][0][field] = "untrusted input"
    with pytest.raises(ValidationError, match="extra_forbidden"):
        validate(ContractTestPlan, test_plan_payload)


def test_testplan_rejects_stale_action_request_shape(test_plan_payload: dict[str, Any]) -> None:
    test_plan_payload["cases"][0]["action"] = "catalog_get"
    with pytest.raises(ValidationError):
        validate(ContractTestPlan, test_plan_payload)


def test_testplan_caps_cases(test_plan_payload: dict[str, Any]) -> None:
    case = test_plan_payload["cases"][0]
    test_plan_payload["cases"] = [
        {**copy.deepcopy(case), "case_id": f"case_{n}"} for n in range(101)
    ]
    with pytest.raises(ValidationError):
        validate(ContractTestPlan, test_plan_payload)


def test_testplan_accepts_exactly_one_hundred_cases(test_plan_payload: dict[str, Any]) -> None:
    case = test_plan_payload["cases"][0]
    test_plan_payload["cases"] = [
        {**copy.deepcopy(case), "case_id": f"case_{n}"} for n in range(100)
    ]
    plan = validate(ContractTestPlan, test_plan_payload)
    assert len(plan.model_dump()["cases"]) == 100


def test_testplan_caps_json_bytes_even_with_at_most_one_hundred_cases(
    test_plan_payload: dict[str, Any],
) -> None:
    case = test_plan_payload["cases"][0]
    case["request"]["items"] = [
        {"product_id": f"item_{n:02d}_" + "x" * 40, "quantity": 99} for n in range(20)
    ]
    case["request"]["fields"]["allergy_memo"] = "한" * 200
    test_plan_payload["cases"] = [
        {**copy.deepcopy(case), "case_id": f"case_{n}"} for n in range(100)
    ]
    assert len(json.dumps(test_plan_payload, ensure_ascii=False).encode("utf-8")) > 128 * 1024
    with pytest.raises(ValidationError):
        validate(ContractTestPlan, test_plan_payload)


def covered_test_plan(
    test_plan_payload: dict[str, Any], recovery_spec_payload: dict[str, Any]
) -> tuple[dict[str, Any], RecoverySpec]:
    recovery_spec_payload["features"] = [recovery_spec_payload["features"][2]]
    rejection = copy.deepcopy(test_plan_payload["cases"][0])
    rejection["case_id"] = "reject_order_below_minimum"
    rejection["request"]["items"] = [{"product_id": "rice", "quantity": 0}]
    rejection["expected"].update(
        status=422, error_code="MIN_TOTAL", contains_field_names=[], order_count_delta=0
    )
    test_plan_payload["cases"].append(rejection)
    return test_plan_payload, RecoverySpec.model_validate_json(json.dumps(recovery_spec_payload))


def test_testplan_binds_to_spec_and_covers_normal_and_rejection_cases(
    test_plan_payload: dict[str, Any], recovery_spec_payload: dict[str, Any]
) -> None:
    payload, spec = covered_test_plan(test_plan_payload, recovery_spec_payload)
    plan = ContractTestPlan.model_validate_json(json.dumps(payload))
    assert validate_test_plan_against_spec(plan, spec, "a" * 64) is None


@pytest.mark.parametrize(
    "mismatch",
    [
        "hash",
        "run",
        "unknown_requirement",
        "undeclared_field",
        "missing_positive",
        "missing_boundary",
    ],
)
def test_testplan_rejects_stale_binding_unknown_references_and_missing_coverage(
    test_plan_payload: dict[str, Any],
    recovery_spec_payload: dict[str, Any],
    mismatch: str,
) -> None:
    payload, spec = covered_test_plan(test_plan_payload, recovery_spec_payload)
    if mismatch == "hash":
        payload["recovery_spec_sha256"] = "b" * 64
    elif mismatch == "run":
        payload["run_id"] = "00000000-0000-4000-8000-000000000099"
    elif mismatch == "unknown_requirement":
        payload["cases"][0]["requirement_ids"].append("not_in_spec")
    elif mismatch == "undeclared_field":
        payload["cases"][0]["expected"]["contains_field_names"] = ["table_number"]
    elif mismatch == "missing_positive":
        payload["cases"].pop(0)
    else:
        payload["cases"].pop()
    plan = ContractTestPlan.model_validate_json(json.dumps(payload))
    with pytest.raises(ValueError):
        validate_test_plan_against_spec(plan, spec, "a" * 64)


def test_feature_positive_and_rule_rejection_coverage_are_sufficient(
    test_plan_payload: dict[str, Any], recovery_spec_payload: dict[str, Any]
) -> None:
    payload, spec = covered_test_plan(test_plan_payload, recovery_spec_payload)
    payload["cases"][1]["requirement_ids"] = ["minimum_order"]
    plan = ContractTestPlan.model_validate_json(json.dumps(payload))
    assert validate_test_plan_against_spec(plan, spec, "a" * 64) is None


@pytest.mark.parametrize("change", ["missing", "duplicate", "total_bytes"])
def test_generation_requires_exact_seven_unique_files_with_total_byte_cap(
    generation_output_payload: dict[str, Any], change: str
) -> None:
    files = generation_output_payload["files"]
    if change == "missing":
        files.pop()
    elif change == "duplicate":
        files[-1]["path"] = files[0]["path"]
    else:
        for file in files:
            file["content_utf8"] = "x" * 40000
    with pytest.raises(ValidationError):
        validate(GenerationOutput, generation_output_payload)


def test_generated_file_limit_counts_utf8_bytes(generation_output_payload: dict[str, Any]) -> None:
    text = "한" * 21845 + "x"
    assert len(text.encode("utf-8")) == 65536
    generation_output_payload["files"][0]["content_utf8"] = text
    validate(GenerationOutput, generation_output_payload)


@pytest.mark.parametrize(
    ("path", "invalid_value"),
    [
        ("method", "GET"),
        ("page_id", "index"),
        ("order.catalog_version", "another_catalog"),
        ("catalog.products.0.price_krw", 5000.0),
        ("catalog.products.0.available", 1),
    ],
)
def test_worker_request_rejects_stale_shape_and_untrusted_price_coercion(
    worker_request_payload: dict[str, Any], path: str, invalid_value: Any
) -> None:
    replace(worker_request_payload, path, invalid_value)
    with pytest.raises(ValidationError):
        validate(WorkerRequest, worker_request_payload)


@pytest.mark.parametrize("field", ["order_ref", "price_krw", "redirect", "db_command"])
def test_worker_cannot_claim_writer_owned_output(
    worker_response_payload: dict[str, Any], field: str
) -> None:
    worker_response_payload[field] = "untrusted"
    with pytest.raises(ValidationError, match="extra_forbidden"):
        validate(WorkerResponse, worker_response_payload)


def test_worker_cannot_accept_and_render_in_one_response(
    worker_response_payload: dict[str, Any],
) -> None:
    worker_response_payload["html"] = "<p>Order accepted</p>"
    worker_response_payload["implemented_route"] = "/fallback/confirmation"
    with pytest.raises(ValidationError):
        validate(WorkerResponse, worker_response_payload)


def test_worker_output_utf8_byte_cap(worker_response_payload: dict[str, Any]) -> None:
    worker_response_payload.update(
        accepted=None, html="한" * 90000, implemented_route="/fallback/index"
    )
    with pytest.raises(ValidationError):
        validate(WorkerResponse, worker_response_payload)


@pytest.mark.parametrize("status", ["fail", "error"])
def test_security_report_cannot_declare_zero_fatal_checks_when_checks_failed(
    security_report_payload: dict[str, Any], status: str
) -> None:
    security_report_payload["checks"][0]["status"] = status
    with pytest.raises(ValidationError):
        validate(SecurityReport, security_report_payload)
    security_report_payload["fatal_count"] = 1
    validate(SecurityReport, security_report_payload)


@pytest.mark.parametrize("suite", ["fixed_tests", "authored_tests", "oracle_tests"])
@pytest.mark.parametrize("failure", ["failed", "skipped", "not_executed"])
def test_declared_eligibility_cannot_hide_incomplete_tests(
    verification_report_payload: dict[str, Any], suite: str, failure: str
) -> None:
    counts = verification_report_payload[suite]
    counts["passed"] = 1
    if failure == "not_executed":
        counts["executed"] = 1
    else:
        counts[failure] = 1
    with pytest.raises(ValidationError):
        validate(VerificationReport, verification_report_payload)


@pytest.mark.parametrize("change", ["timeout", "backward_time", "zero_tests"])
def test_declared_eligibility_requires_completed_nonempty_verification(
    verification_report_payload: dict[str, Any], change: str
) -> None:
    if change == "timeout":
        verification_report_payload["timeout"] = True
    elif change == "backward_time":
        verification_report_payload["completed_at"] = "2026-11-16T00:59:59Z"
    else:
        verification_report_payload["fixed_tests"] = {
            "required": 0,
            "executed": 0,
            "passed": 0,
            "failed": 0,
            "skipped": 0,
        }
    with pytest.raises(ValidationError):
        validate(VerificationReport, verification_report_payload)


def test_activation_and_return_approvals_have_distinct_bindings(
    approval_payload: dict[str, Any],
) -> None:
    approval_payload["reconciliation_report_sha256"] = "b" * 64
    approval_payload["frozen_hwm"] = 1
    with pytest.raises(ValidationError):
        validate(ApprovalRequest, approval_payload)
    approval_payload["action"] = "FALLBACK_RETURN"
    validate(ApprovalRequest, approval_payload)
    approval_payload["reconciliation_report_sha256"] = None
    with pytest.raises(ValidationError):
        validate(ApprovalRequest, approval_payload)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("idempotency_key", "00000000-0000-4000-8000-000000000099"),
        ("request_digest", "b" * 64),
        ("order_digest", "b" * 64),
        ("fallback_order_ref", "00000000-0000-4000-8000-000000000099"),
        ("source_local_seq", 2),
    ],
)
def test_sync_event_cannot_disagree_with_stored_order(
    sync_batch_payload: dict[str, Any], field: str, value: Any
) -> None:
    sync_batch_payload["events"][0][field] = value
    with pytest.raises(ValidationError):
        validate(SyncBatch, sync_batch_payload)


def test_sync_batch_rejects_events_above_frozen_hwm(sync_batch_payload: dict[str, Any]) -> None:
    sync_batch_payload["frozen_hwm"] = 0
    with pytest.raises(ValidationError):
        validate(SyncBatch, sync_batch_payload)


def test_sync_batch_rejects_duplicate_source_events(sync_batch_payload: dict[str, Any]) -> None:
    sync_batch_payload["events"] *= 2
    with pytest.raises(ValidationError):
        validate(SyncBatch, sync_batch_payload)


@pytest.mark.parametrize("count", [50, 51])
def test_sync_batch_caps_fifty_events(sync_batch_payload: dict[str, Any], count: int) -> None:
    original = sync_batch_payload["events"][0]
    events = []
    for sequence in range(1, count + 1):
        event = copy.deepcopy(original)
        event_id = f"00000000-0000-4000-8000-{sequence + 100:012d}"
        order_id = f"00000000-0000-4000-8000-{sequence + 200:012d}"
        key_id = f"00000000-0000-4000-8000-{sequence + 300:012d}"
        event.update(
            event_id=event_id,
            fallback_order_ref=order_id,
            idempotency_key=key_id,
            source_local_seq=sequence,
        )
        event["stored_order"].update(
            order_ref=order_id, idempotency_key=key_id, source_local_seq=sequence
        )
        events.append(event)
    sync_batch_payload["events"] = events
    sync_batch_payload["frozen_hwm"] = count
    if count == 50:
        validate(SyncBatch, sync_batch_payload)
    else:
        with pytest.raises(ValidationError):
            validate(SyncBatch, sync_batch_payload)


@pytest.mark.parametrize(
    "mismatch_field",
    [
        "missing_keys",
        "unexpected_receipt_keys",
        "duplicate_keys",
        "request_digest_mismatches",
        "order_digest_mismatches",
        "orphan_outbox_refs",
        "missing_outbox_refs",
        "unresolved_unknown_primary_keys",
    ],
)
def test_exact_reconciliation_cannot_hide_identity_or_digest_mismatch(
    reconciliation_payload: dict[str, Any], mismatch_field: str
) -> None:
    reconciliation_payload[mismatch_field] = ["00000000-0000-4000-8000-000000000009"]
    with pytest.raises(ValidationError):
        validate(ReconciliationReport, reconciliation_payload)


def test_equal_counts_are_insufficient_for_reconciliation(
    reconciliation_payload: dict[str, Any],
) -> None:
    reconciliation_payload["receipt_count"] = 2
    with pytest.raises(ValidationError):
        validate(ReconciliationReport, reconciliation_payload)


def test_unmeasured_client_ack_is_preserved_as_null(reconciliation_payload: dict[str, Any]) -> None:
    report = validate(ReconciliationReport, reconciliation_payload)
    assert report.model_dump()["client_ack_missing_keys"] is None


@pytest.mark.parametrize("missing_probe", ["readiness", "catalog"])
def test_confirmed_incident_requires_both_probe_observations(
    incident_signal_payload: dict[str, Any], missing_probe: str
) -> None:
    incident_signal_payload["checks"] = [
        check for check in incident_signal_payload["checks"] if check["probe"] != missing_probe
    ]
    with pytest.raises(ValidationError):
        validate(IncidentSignal, incident_signal_payload)


def test_probe_failure_threshold_cannot_be_self_declared(
    incident_signal_payload: dict[str, Any],
) -> None:
    incident_signal_payload["consecutive_failures"] = 2
    with pytest.raises(ValidationError):
        validate(IncidentSignal, incident_signal_payload)
    incident_signal_payload["confirmed"] = False
    validate(IncidentSignal, incident_signal_payload)


def test_workflow_transition_cannot_supply_its_own_authoritative_guards(
    transition_command_payload: dict[str, Any],
) -> None:
    transition_command_payload["payload"]["guards"] = {"gateway_closed": True}
    with pytest.raises(ValidationError, match="extra_forbidden"):
        validate(WorkflowCommand, transition_command_payload)


def test_workflow_kind_must_match_typed_payload(transition_command_payload: dict[str, Any]) -> None:
    transition_command_payload["kind"] = "freeze_for_sync"
    with pytest.raises(ValidationError):
        validate(WorkflowCommand, transition_command_payload)


def test_workflow_approval_must_bind_run_and_expected_revision(
    transition_command_payload: dict[str, Any], approval_payload: dict[str, Any]
) -> None:
    transition_command_payload.update(
        kind="record_approval", payload={"approval": approval_payload, "operator_id": "operator_a"}
    )
    validate(WorkflowCommand, transition_command_payload)
    approval_payload["expected_revision"] = 1
    with pytest.raises(ValidationError):
        validate(WorkflowCommand, transition_command_payload)
    approval_payload["expected_revision"] = 2
    approval_payload["run_id"] = "00000000-0000-4000-8000-000000000099"
    with pytest.raises(ValidationError):
        validate(WorkflowCommand, transition_command_payload)


@pytest.mark.parametrize("invalid", [None, "unconfirmed", "caller_run_id"])
def test_create_run_requires_confirmed_incident_and_server_owned_run_identity(
    transition_command_payload: dict[str, Any],
    incident_signal_payload: dict[str, Any],
    invalid: str | None,
) -> None:
    transition_command_payload.update(
        expected_revision=0,
        run_id=None,
        kind="create_run",
        payload={"incident": incident_signal_payload, "epoch": 1},
    )
    if invalid == "unconfirmed":
        incident_signal_payload["confirmed"] = False
    elif invalid == "caller_run_id":
        transition_command_payload["run_id"] = "00000000-0000-4000-8000-000000000099"
    if invalid is None:
        validate(WorkflowCommand, transition_command_payload)
    else:
        with pytest.raises(ValidationError):
            validate(WorkflowCommand, transition_command_payload)


def test_incident_event_identity_matches_its_typed_signal(
    incident_signal_payload: dict[str, Any],
) -> None:
    event = {
        "schema_version": "1.0",
        "event_id": "00000000-0000-4000-8000-00000000000a",
        "run_id": None,
        "incident_id": incident_signal_payload["incident_id"],
        "event_type": "incident",
        "actor": "detector",
        "timestamp": "2026-11-16T01:00:00Z",
        "boot_id": "00000000-0000-4000-8000-00000000000d",
        "monotonic_ns": 0,
        "sequence": 1,
        "payload": {"kind": "incident", "signal": incident_signal_payload},
        "prev_hash": "0" * 64,
        "event_hash": "a" * 64,
    }
    validate(EventEnvelope, event)
    event["incident_id"] = "00000000-0000-4000-8000-000000000099"
    with pytest.raises(ValidationError):
        validate(EventEnvelope, event)


def test_model_call_ordinal_accepts_six_but_rejects_seventh_request(
    model_call_payload: dict[str, Any],
) -> None:
    validate(ModelCallRecord, model_call_payload)
    model_call_payload["attempt"] = 7
    with pytest.raises(ValidationError):
        validate(ModelCallRecord, model_call_payload)


def test_evaluation_success_requires_all_frozen_required_features(
    evaluation_payload: dict[str, Any],
) -> None:
    evaluation_payload["feature_passed"] = 3
    with pytest.raises(ValidationError):
        validate(EvaluationReport, evaluation_payload)
    evaluation_payload.update(success=False, failure_stage="verification")
    validate(EvaluationReport, evaluation_payload)
