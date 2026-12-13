"""New-job authored-test budget preserves coverage and historical wire contracts."""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from apps.control_plane.evidence import EvidenceCollector
from apps.control_plane.generation.client import FakeAdapter, RecordedAdapter
from apps.control_plane.generation.pipeline import GenerationPipeline
from apps.control_plane.generation.prompts import PROMPT_VERSION, PUBLIC_DSL, build_request
from apps.control_plane.generation.storage import ArtifactStore, load_recorded_exchange
from apps.control_plane.generation.types import (
    LOCAL_VALIDATION_CODES,
    MAX_AUTHORED_CASES_PER_JOB,
    GenerationError,
    RecordedExchange,
    RoleReply,
)
from apps.control_plane.generation.validation import FrozenContext, load_context, validate_test_plan
from packages.contracts.common import Mode, contract_digest
from packages.contracts.models import (
    ModelCallRecord,
    RecoverySpec,
    TestPlan,
    validate_test_plan_against_spec,
)

pytestmark = pytest.mark.phase4
ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 16, 12, tzinfo=UTC)
MODEL = "synthetic-budget-model"


@pytest.fixture
def context(tmp_path: Path) -> FrozenContext:
    run, incident, registry = uuid4(), uuid4(), tmp_path / "registry"
    bundle = EvidenceCollector().collect(ROOT / "evidence/dev_a", incident, run, registry, NOW)
    return load_context(registry, run, bundle.bundle_sha256, now=NOW, incident_id=incident)


@pytest.fixture
def spec(context: FrozenContext) -> RecoverySpec:
    artifact = next(a for a in context.bundle.artifacts if a.kind == "service_spec")
    evidence = {
        "artifact_id": str(artifact.artifact_id),
        "locator": "lines:2-3",
        "quote": context.content[artifact.relative_path].splitlines()[2],
    }
    return RecoverySpec.model_validate_json(
        json.dumps(
            {
                "schema_version": "1.0",
                "run_id": str(context.run_id),
                "domain": "food_ordering",
                "catalog_version": context.catalog.catalog_version,
                "evidence_bundle_sha256": context.bundle.bundle_sha256,
                "features": [
                    {"feature_id": name, "evidence_refs": [evidence]}
                    for name in (
                        "catalog_view",
                        "cart",
                        "order_submit",
                        "order_confirmation",
                    )
                ],
                "order_fields": [],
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
                        "statement": "Minimum order total is 5000 KRW.",
                        "evidence_refs": [evidence],
                    }
                ],
                "source_evidence_ids": [str(artifact.artifact_id)],
                "unknowns": [],
            }
        )
    )


def plan_data(spec: RecoverySpec, count: int) -> dict[str, Any]:
    required = [feature.feature_id for feature in spec.features] + [
        rule.rule_id for rule in spec.business_rules
    ]
    cases = []
    for index in range(count):
        positive = index % 2 == 0
        cases.append(
            {
                "case_id": f"synthetic_case_{index}",
                "requirement_ids": required[:],
                "action": "order_submit",
                "page_id": None,
                "request": {
                    "items": [{"product_id": "rice", "quantity": 2 if positive else 0}],
                    "customer_alias": "Synthetic",
                    "key_label": f"key_{index}",
                    "fields": {"pickup_time": None, "table_number": None, "allergy_memo": None},
                },
                "expected": {
                    "status": 201 if positive else 422,
                    "error_code": None if positive else "INVALID_REQUEST",
                    "contains_field_names": ["order_ref"] if positive else [],
                    "order_count_delta": 1 if positive else 0,
                },
            }
        )
    return {
        "schema_version": "1.0",
        "run_id": str(spec.run_id),
        "recovery_spec_sha256": contract_digest(spec),
        "cases": cases,
    }


def parsed_plan(spec: RecoverySpec, count: int) -> TestPlan:
    return TestPlan.model_validate_json(json.dumps(plan_data(spec, count)))


def reply(data: Any) -> RoleReply:
    return RoleReply(
        status="completed",
        content_utf8=json.dumps(data),
        response_id="synthetic-response",
        reported_model=MODEL,
        input_tokens=0,
        output_tokens=0,
        cached_tokens=0,
        latency_ms=1,
        error_code=None,
    )


def test_eight_case_job_cap_matches_public_contract_and_decoder_schema(
    context: FrozenContext,
    spec: RecoverySpec,
) -> None:
    request = build_request("test_author", context, spec, model=MODEL)
    assert request.prompt_version == PROMPT_VERSION
    assert MAX_AUTHORED_CASES_PER_JOB == PUBLIC_DSL["max_cases"] == 8
    assert json.loads(request.input_json)["public_contract"]["max_cases"] == 8
    assert request.response_schema["properties"]["cases"]["minItems"] == 1
    assert request.response_schema["properties"]["cases"]["maxItems"] == 8
    assert "1 to 8 meaningful cases" in request.system_prompt
    assert json.loads(request.input_json)["coverage_targets"] == {
        "positive": [feature.feature_id for feature in spec.features]
        + [rule.rule_id for rule in spec.business_rules],
        "negative": [rule.rule_id for rule in spec.business_rules],
    }
    assert "exactly one action" in request.system_prompt
    for variant in request.response_schema["$defs"]["TestCase"]["anyOf"]:
        assert variant["properties"]["requirement_ids"]["items"]["enum"] == [
            feature.feature_id for feature in spec.features
        ] + [rule.rule_id for rule in spec.business_rules]


@pytest.mark.parametrize("count", [2, 8])
def test_compact_sufficient_plan_retains_all_positive_and_negative_coverage(
    spec: RecoverySpec,
    count: int,
) -> None:
    plan = parsed_plan(spec, count)
    validate_test_plan(plan, spec, contract_digest(spec))
    validate_test_plan_against_spec(plan, spec, contract_digest(spec))


@pytest.mark.parametrize("count", [9, 100])
def test_new_jobs_reject_over_budget_but_historical_wire_validation_still_accepts(
    spec: RecoverySpec,
    count: int,
) -> None:
    before = TestPlan.model_json_schema()
    plan = parsed_plan(spec, count)
    validate_test_plan_against_spec(plan, spec, contract_digest(spec))
    with pytest.raises(GenerationError, match="^TEST_PLAN_JOB_CASE_LIMIT$"):
        validate_test_plan(plan, spec, contract_digest(spec))
    assert TestPlan.model_json_schema() == before
    assert before["properties"]["cases"]["maxItems"] == 100


@pytest.mark.parametrize("positive", [True, False])
def test_compact_cap_does_not_relax_any_required_coverage(
    spec: RecoverySpec, positive: bool
) -> None:
    raw = plan_data(spec, 8)
    required = (
        raw["cases"][0]["requirement_ids"]
        if positive
        else [rule.rule_id for rule in spec.business_rules]
    )
    for requirement in required:
        changed = deepcopy(raw)
        for case in changed["cases"]:
            if (case["expected"]["status"] < 400) is positive:
                case["requirement_ids"].remove(requirement)
        plan = TestPlan.model_validate_json(json.dumps(changed))
        expected = (
            "positive requirement coverage missing"
            if positive
            else "requirement rejection/boundary coverage missing"
        )
        with pytest.raises(ValueError, match=expected):
            validate_test_plan(plan, spec, contract_digest(spec))


def test_new_job_pipeline_retries_budget_failure_and_never_freezes_oversize_plan(
    context: FrozenContext,
    spec: RecoverySpec,
    tmp_path: Path,
) -> None:
    over_budget = plan_data(spec, 9)
    adapter = FakeAdapter(
        [reply(spec.model_dump(mode="json")), reply(over_budget), reply(over_budget)]
    )
    store = ArtifactStore(tmp_path / "generation", context.run_id, uuid4())
    report = GenerationPipeline(adapter, MODEL, now=lambda: NOW).run(context, store)
    assert report.status == "REJECTED" and report.failure_code == "TEST_PLAN_JOB_CASE_LIMIT"
    assert [request.role for request in adapter.requests] == [
        "planner",
        "test_author",
        "test_author",
    ]
    assert report.test_plan_sha256 is None and report.candidate_id is None
    assert not (store.path / "tests_generated/test_plan.json").exists()
    assert (
        json.loads(adapter.requests[-1].input_json)["feedback_code"] == "TEST_PLAN_JOB_CASE_LIMIT"
    )
    assert [call.error_code for call in report.calls] == [
        None,
        "TEST_PLAN_JOB_CASE_LIMIT",
        "TEST_PLAN_JOB_CASE_LIMIT",
    ]


@pytest.mark.parametrize(
    "version",
    [
        "phase4-v3",
        "phase4-v4-public-errors",
        "phase4-v5-typed-planner",
        "phase4-v6-field-first",
    ],
)
def test_historical_recorded_plan_keeps_original_case_budget(
    context: FrozenContext,
    spec: RecoverySpec,
    tmp_path: Path,
    version: str,
) -> None:
    request = build_request("test_author", context, spec, model=MODEL).model_copy(deep=True)
    request.prompt_version = version
    request.response_schema["properties"]["cases"]["maxItems"] = 100
    payload = json.loads(request.input_json)
    payload["public_contract"]["max_cases"] = 100
    request.input_json = json.dumps(payload)
    original_reply = reply(plan_data(spec, 9))
    record = ModelCallRecord(
        call_id=uuid4(),
        run_id=context.run_id,
        role=request.role,
        mode=Mode.LIVE,
        provider_model_requested=MODEL,
        provider_model_reported=MODEL,
        prompt_version=version,
        prompt_sha256=request.request_sha256,
        input_artifact_hashes=request.input_artifact_hashes,
        response_id=original_reply.response_id,
        status="completed",
        attempt=2,
        input_tokens=0,
        output_tokens=0,
        cached_tokens=0,
        latency_ms=1,
        cost_usd=None,
        pricing_version=None,
        error_code=None,
    )
    exchange = RecordedExchange(
        request=request, reply=original_reply, record=record, recorded_at=NOW
    )
    store = ArtifactStore(tmp_path / "historical", context.run_id, uuid4())
    store.write_json("exchanges/01.json", exchange)
    restored = load_recorded_exchange(store.path / "exchanges/01.json")
    replayed = RecordedAdapter([restored]).complete(restored.request, 2.0)
    assert replayed.content_utf8 == original_reply.content_utf8
    plan = TestPlan.model_validate_json(replayed.content_utf8 or "")
    assert len(plan.cases) == 9
    validate_test_plan_against_spec(plan, spec, contract_digest(spec))


def test_budget_failure_is_a_supported_recorded_local_validation_code() -> None:
    assert "TEST_PLAN_JOB_CASE_LIMIT" in LOCAL_VALIDATION_CODES
