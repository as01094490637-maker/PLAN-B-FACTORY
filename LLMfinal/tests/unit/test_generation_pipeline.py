"""Offline orchestration, accounting and role isolation; no provider or code execution."""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest

from apps.control_plane.evidence import EvidenceCollector
from apps.control_plane.generation.pipeline import GenerationPipeline
from apps.control_plane.generation.storage import ArtifactStore, load_recorded_exchange
from apps.control_plane.generation.types import (
    GenerationError,
    InferenceProvenance,
    JobLimits,
    Pricing,
    RoleReply,
    RoleRequest,
)
from apps.control_plane.generation.validation import FrozenContext, load_context
from packages.contracts.common import Mode, contract_digest
from packages.contracts.models import GENERATED_PATHS, RecoverySpec

pytestmark = pytest.mark.phase4
ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 16, 12, tzinfo=UTC)
MODEL = "synthetic-exact-model-for-unit-tests"
TEST_CANARY = "authored_private_test_canary"


@pytest.fixture
def context(tmp_path: Path) -> FrozenContext:
    run, incident, registry = uuid4(), uuid4(), tmp_path / "evidence"
    bundle = EvidenceCollector().collect(ROOT / "evidence/dev_a", incident, run, registry, NOW)
    return load_context(registry, run, bundle.bundle_sha256, now=NOW, incident_id=incident)


@pytest.fixture
def store(tmp_path: Path, context: FrozenContext) -> ArtifactStore:
    return ArtifactStore(tmp_path / "generation", context.run_id, uuid4())


def spec_data(context: FrozenContext) -> dict[str, Any]:
    artifact = next(a for a in context.bundle.artifacts if a.kind == "service_spec")

    def ref(line: int) -> dict[str, Any]:
        return {
            "artifact_id": str(artifact.artifact_id),
            "locator": f"lines:{line}-{line}",
            "quote": context.content["service.md"].splitlines()[line - 1],
        }

    parameters = {"min_total_krw": None, "max_per_item": None, "time_start": None, "time_end": None}
    return {
        "schema_version": "1.0",
        "run_id": str(context.run_id),
        "domain": "food_ordering",
        "catalog_version": context.catalog.catalog_version,
        "evidence_bundle_sha256": context.bundle.bundle_sha256,
        "features": [
            {"feature_id": name, "evidence_refs": [ref(2)]}
            for name in ("catalog_view", "cart", "order_submit", "order_confirmation")
        ],
        "order_fields": [
            {
                "name": "pickup_time",
                "value_type": "local_time",
                "required": True,
                "enum_values": None,
                "max_length": None,
                "evidence_refs": [ref(3)],
            }
        ],
        "business_rules": [
            {
                "rule_id": "pickup_required",
                "kind": "required_field",
                "target_field": "pickup_time",
                "parameters": parameters,
                "statement": "Pickup required",
                "evidence_refs": [ref(3)],
            },
            {
                "rule_id": "minimum",
                "kind": "min_total",
                "target_field": None,
                "parameters": dict(parameters, min_total_krw=5000),
                "statement": "Minimum 5000",
                "evidence_refs": [ref(3)],
            },
        ],
        "source_evidence_ids": [str(artifact.artifact_id)],
        "unknowns": [],
    }


def plan_data(spec: dict[str, Any]) -> dict[str, Any]:
    parsed = RecoverySpec.model_validate_json(json.dumps(spec))
    requirements = [f["feature_id"] for f in spec["features"]] + [
        r["rule_id"] for r in spec["business_rules"]
    ]
    order = {
        "items": [{"product_id": "rice", "quantity": 1}],
        "customer_alias": TEST_CANARY,
        "fields": {"pickup_time": "12:30", "table_number": None, "allergy_memo": None},
        "key_label": "first_key",
    }
    rejected = dict(order, fields={"pickup_time": None, "table_number": None, "allergy_memo": None})
    return {
        "schema_version": "1.0",
        "run_id": spec["run_id"],
        "recovery_spec_sha256": contract_digest(parsed),
        "cases": [
            {
                "case_id": "accepted_order",
                "requirement_ids": requirements,
                "action": "order_submit",
                "page_id": None,
                "request": order,
                "expected": {
                    "status": 201,
                    "error_code": None,
                    "contains_field_names": ["order_ref"],
                    "order_count_delta": 1,
                },
            },
            {
                "case_id": "rejected_order",
                "requirement_ids": requirements,
                "action": "order_submit",
                "page_id": None,
                "request": rejected,
                "expected": {
                    "status": 422,
                    "error_code": "REQUIRED_FIELD",
                    "contains_field_names": [],
                    "order_count_delta": 0,
                },
            },
        ],
    }


def generation_data(spec: dict[str, Any]) -> dict[str, Any]:
    parsed = RecoverySpec.model_validate_json(json.dumps(spec))
    contents = {
        "generated/routes.py": "# Explicit FAKE fixture, not research evidence\ndef handle(request):\n    return {'template_id': 'index', 'context': {}}\n",
        "generated/validation.py": "# Explicit FAKE fixture\ndef validate_order(order, catalog):\n    return {'accepted': True, 'errors': []}\n",
        "generated/mapping.json": '{"index":"index.html","checkout":"checkout.html","confirmation":"confirmation.html"}',
        "generated/templates/index.html": "<p>Synthetic catalog</p>",
        "generated/templates/checkout.html": '<input name="pickup_time">',
        "generated/templates/confirmation.html": "<p>Synthetic receipt</p>",
        "generated/static/generated.css": "p { color: black; }",
    }
    return {
        "schema_version": "1.0",
        "run_id": spec["run_id"],
        "recovery_spec_sha256": contract_digest(parsed),
        "files": [{"path": path, "content_utf8": contents[path]} for path in GENERATED_PATHS],
        "implemented_requirement_ids": [f["feature_id"] for f in spec["features"]]
        + [r["rule_id"] for r in spec["business_rules"]],
        "unresolved_requirement_ids": [],
    }


def reply(data: object, **changes: Any) -> RoleReply:
    values = {
        "status": "completed",
        "content_utf8": json.dumps(data),
        "response_id": "synthetic-response",
        "reported_model": MODEL,
        "input_tokens": 10,
        "output_tokens": 20,
        "cached_tokens": 2,
        "latency_ms": 1,
        "error_code": None,
    }
    values.update(changes)
    return RoleReply.model_validate_json(json.dumps(values))


class ScriptedAdapter:
    """Synthetic provider replies, including simulated LIVE accounting; no network."""

    def __init__(self, context: FrozenContext, *, mode: Mode = Mode.FAKE) -> None:
        self.mode, self.context = mode, context
        self.requests: list[RoleRequest] = []
        self.timeouts: list[float] = []
        self.scripts: dict[str, list[object]] = {}
        self.spec = spec_data(context)
        self.plan = plan_data(self.spec)
        self.generated = generation_data(self.spec)

    def complete(self, request: RoleRequest, timeout_seconds: float) -> RoleReply:
        self.requests.append(request)
        self.timeouts.append(timeout_seconds)
        scripted = self.scripts.get(request.role)
        item = (
            scripted.pop(0)
            if scripted
            else {"planner": self.spec, "test_author": self.plan, "generator": self.generated}[
                request.role
            ]
        )
        if isinstance(item, Exception):
            raise item
        return item if isinstance(item, RoleReply) else reply(item)


def pipeline(adapter: ScriptedAdapter, **kwargs: Any) -> GenerationPipeline:
    return GenerationPipeline(adapter, MODEL, now=lambda: NOW, **kwargs)


def rates(**changes: Any) -> Pricing:
    values: dict[str, Any] = {
        "model": MODEL,
        "version": "synthetic-unit-test-rates",
        "input_per_million": Decimal("1"),
        "output_per_million": Decimal("2"),
        "cached_per_million": Decimal("0.5"),
    }
    values.update(changes)
    return Pricing(**values)


def test_three_roles_produce_inert_unverified_artifacts_and_all_exchanges(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context)
    report = pipeline(adapter).run(context, store)
    assert report.status == "GENERATED" and report.failure_code is None
    assert [r.role for r in adapter.requests] == ["planner", "test_author", "generator"]
    assert [c.attempt for c in report.calls] == [1, 2, 3]
    assert report.verification_status == "NOT_VERIFIED" and report.cost_usd is None
    assert report.candidate_id is not None
    draft = store.verify_candidate(report.candidate_id)
    assert draft.verification_status == "NOT_VERIFIED" and draft.attempt == 1
    assert (store.path / "report.json").exists()
    for ordinal, request in enumerate(adapter.requests, 1):
        exchange = load_recorded_exchange(store.path / f"exchanges/{ordinal:02d}.json")
        assert exchange.request.request_sha256 == request.request_sha256
        assert exchange.record.prompt_sha256 == request.request_sha256


def test_authored_cases_and_hash_never_enter_generator_context(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context)
    report = pipeline(adapter).run(context, store)
    generator = adapter.requests[-1]
    assert TEST_CANARY not in generator.model_dump_json()
    assert report.test_plan_sha256 is not None
    assert report.test_plan_sha256 not in generator.input_artifact_hashes
    assert report.test_plan_sha256 not in generator.input_json
    assert "untrusted_evidence" not in generator.input_json
    assert "public_contract" in generator.input_json


def test_generated_top_level_code_is_not_executed(
    context: FrozenContext, store: ArtifactStore, tmp_path: Path
) -> None:
    adapter = ScriptedAdapter(context)
    marker = tmp_path / "must-not-exist"
    adapter.generated["files"][0]["content_utf8"] = (
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('forbidden')\n"
    )
    report = pipeline(adapter).run(context, store)
    assert report.status == "GENERATED" and not marker.exists()
    assert report.verification_status == "NOT_VERIFIED"


def test_bad_json_retry_has_only_generic_feedback_and_failure_provenance(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context)
    adapter.scripts["planner"] = [reply(None, content_utf8="not-json-private-marker"), adapter.spec]
    report = pipeline(adapter).run(context, store)
    assert report.status == "GENERATED" and len(report.calls) == 4
    assert (
        report.calls[0].status == "error" and report.calls[0].error_code == "INVALID_OUTPUT_SCHEMA"
    )
    assert "not-json-private-marker" not in adapter.requests[1].input_json
    assert json.loads(adapter.requests[1].input_json)["feedback_code"] == "INVALID_OUTPUT_SCHEMA"
    assert (
        load_recorded_exchange(store.path / "exchanges/01.json").reply.content_utf8
        == "not-json-private-marker"
    )


def test_planner_two_failures_stop_before_other_roles(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context)
    adapter.scripts["planner"] = [reply(None, content_utf8="{"), reply(None, content_utf8="{")]
    report = pipeline(adapter).run(context, store)
    assert report.status == "REJECTED" and len(report.calls) == 2
    assert {r.role for r in adapter.requests} == {"planner"}
    assert not (store.path / "tests_generated/test_plan.json").exists()


def test_blocking_unknown_never_gets_retried_away(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context)
    adapter.spec["unknowns"] = [
        {
            "subject": "minimum",
            "reason": "unresolved evidence",
            "severity": "blocking",
            "evidence_refs": [],
        }
    ]
    report = pipeline(adapter).run(context, store)
    assert report.status == "REJECTED" and report.failure_code == "BLOCKING_UNKNOWN"
    assert len(report.calls) == 1


def test_conflicting_rules_do_not_allow_a_model_retry_to_drop_one_side(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context)
    conflicting = json.loads(json.dumps(adapter.spec["business_rules"][-1]))
    conflicting["rule_id"] = "another_minimum"
    conflicting["parameters"]["min_total_krw"] = 9000
    adapter.spec["business_rules"].append(conflicting)
    report = pipeline(adapter).run(context, store)
    assert report.status == "REJECTED" and report.failure_code == "CONFLICTING_RULES"
    assert len(report.calls) == 1 and adapter.requests[0].role == "planner"


@pytest.mark.parametrize("role", ["test_author", "generator"])
def test_later_role_binding_errors_retry_without_restarting_completed_roles(
    context: FrozenContext, store: ArtifactStore, role: str
) -> None:
    adapter = ScriptedAdapter(context)
    original = adapter.plan if role == "test_author" else adapter.generated
    bad = dict(original, run_id=str(uuid4()))
    adapter.scripts[role] = [bad, original]
    report = pipeline(adapter).run(context, store)
    assert report.status == "GENERATED" and len(report.calls) == 4
    assert Counter(r.role for r in adapter.requests) == Counter(
        {
            "planner": 1,
            "test_author": 2 if role == "test_author" else 1,
            "generator": 2 if role == "generator" else 1,
        }
    )


def test_syntax_error_can_use_second_candidate_without_execution(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context)
    invalid = json.loads(json.dumps(adapter.generated))
    invalid["files"][0]["content_utf8"] = "def broken(:"
    adapter.scripts["generator"] = [invalid, adapter.generated]
    report = pipeline(adapter).run(context, store)
    assert report.status == "GENERATED" and len(report.calls) == 4
    assert report.calls[-2].error_code == "CANDIDATE_PYTHON_SYNTAX"
    assert report.candidate_id is not None
    assert store.verify_candidate(report.candidate_id).attempt == 2


def test_six_request_ceiling_includes_all_role_retries(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context)
    for role, valid in (
        ("planner", adapter.spec),
        ("test_author", adapter.plan),
        ("generator", adapter.generated),
    ):
        adapter.scripts[role] = [reply(None, content_utf8="invalid-json"), valid]
    report = pipeline(adapter).run(context, store)
    assert report.status == "GENERATED" and len(report.calls) == 6
    assert [r.attempt for r in report.calls] == [1, 2, 3, 4, 5, 6]


def test_global_request_budget_stops_before_an_extra_call(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context)
    report = pipeline(adapter, limits=JobLimits(max_requests=2)).run(context, store)
    assert report.status == "REJECTED" and report.failure_code == "REQUEST_BUDGET_EXHAUSTED"
    assert len(adapter.requests) == len(report.calls) == 2


def test_deadline_rejects_late_completed_response(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context)
    tick = [0.0]
    complete = adapter.complete

    def late(request: RoleRequest, timeout_seconds: float) -> RoleReply:
        result = complete(request, timeout_seconds)
        tick[0] += 6
        return result

    adapter.complete = late  # type: ignore[method-assign]
    report = pipeline(adapter, limits=JobLimits(deadline_seconds=5), clock=lambda: tick[0]).run(
        context, store
    )
    assert report.failure_code == "DEADLINE_EXCEEDED" and len(report.calls) == 1


def test_adapter_timeouts_use_remaining_job_deadline(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context)
    tick = [0.0]
    complete = adapter.complete

    def advancing(request: RoleRequest, timeout_seconds: float) -> RoleReply:
        result = complete(request, timeout_seconds)
        tick[0] += 1
        return result

    adapter.complete = advancing  # type: ignore[method-assign]
    report = pipeline(adapter, limits=JobLimits(deadline_seconds=10), clock=lambda: tick[0]).run(
        context, store
    )
    assert report.status == "GENERATED" and adapter.timeouts == [10, 9, 8]


def test_live_requires_model_specific_pricing_before_any_call(context: FrozenContext) -> None:
    adapter = ScriptedAdapter(context, mode=Mode.LIVE)
    with pytest.raises(GenerationError, match="LIVE_PRICING_REQUIRED"):
        pipeline(adapter)
    with pytest.raises(GenerationError, match="PRICING_MODEL_MISMATCH"):
        pipeline(adapter, pricing=rates(model="another-model"))
    assert not adapter.requests


def test_expensive_reservation_blocks_before_first_provider_call(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context, mode=Mode.LIVE)
    report = pipeline(adapter, pricing=rates(output_per_million=Decimal("1000"))).run(
        context, store
    )
    assert report.failure_code == "COST_BUDGET_EXCEEDED" and not report.calls
    assert not adapter.requests and report.cost_usd == 0


def test_live_cost_uses_reported_uncached_cached_and_output_counts(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context, mode=Mode.LIVE)
    report = pipeline(adapter, pricing=rates()).run(context, store)
    assert report.status == "GENERATED"
    assert report.cost_usd == pytest.approx(3 * 49 / 1_000_000)
    assert all(
        call.cost_usd == pytest.approx(49 / 1_000_000)
        and call.pricing_version == "synthetic-unit-test-rates"
        for call in report.calls
    )


def test_unknown_usage_keeps_full_reservation_and_cost_unknown(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context, mode=Mode.LIVE)
    adapter.scripts["planner"] = [
        reply(
            None,
            status="error",
            content_utf8=None,
            reported_model=None,
            input_tokens=None,
            output_tokens=None,
            cached_tokens=None,
            error_code="PROVIDER_UNAVAILABLE",
        )
    ]
    report = pipeline(
        adapter,
        pricing=rates(
            input_per_million=Decimal("0.01"),
            output_per_million=Decimal("200"),
            cached_per_million=Decimal("0"),
        ),
    ).run(context, store)
    assert report.failure_code == "COST_BUDGET_EXCEEDED"
    assert len(report.calls) == 1 and report.cost_usd is None and report.calls[0].cost_usd is None


def test_explicit_usage_unknown_keeps_reservation_even_when_three_counters_are_present(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context, mode=Mode.LIVE)
    adapter.scripts["planner"] = [
        reply(None, status="error", content_utf8=None, error_code="USAGE_UNKNOWN")
    ]
    report = pipeline(
        adapter,
        pricing=rates(
            input_per_million=Decimal("0.01"),
            output_per_million=Decimal("200"),
            cached_per_million=Decimal("0"),
        ),
    ).run(context, store)
    assert report.failure_code == "COST_BUDGET_EXCEEDED"
    assert len(report.calls) == 1 and report.cost_usd is None
    assert report.calls[0].input_tokens == 10 and report.calls[0].cost_usd is None


def test_completed_status_cannot_override_an_explicit_unknown_usage_error(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context, mode=Mode.LIVE)
    uncertain = reply(adapter.spec, error_code="USAGE_UNKNOWN")
    adapter.scripts["planner"] = [uncertain, uncertain]
    report = pipeline(adapter, pricing=rates()).run(context, store)
    assert report.status == "REJECTED" and report.failure_code == "USAGE_UNKNOWN"
    assert len(report.calls) == 2 and {call.role for call in report.calls} == {"planner"}
    assert report.cost_usd is None and report.candidate_id is None


def test_known_usage_releases_unused_reservation_for_later_roles(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context, mode=Mode.LIVE)
    report = pipeline(
        adapter,
        limits=JobLimits(max_cost_usd=Decimal("1.3")),
        pricing=rates(
            input_per_million=Decimal("0.01"),
            output_per_million=Decimal("100"),
            cached_per_million=Decimal("0"),
        ),
    ).run(context, store)
    assert report.status == "GENERATED" and len(report.calls) == 3
    assert report.cost_usd is not None and report.cost_usd < 0.01


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"reported_model": "different-reported-model"}, "MODEL_MISMATCH"),
        ({"cached_tokens": 11}, "USAGE_INVALID"),
        ({"output_tokens": 4001}, "USAGE_EXCEEDS_RESERVATION"),
    ],
)
def test_untrusted_usage_or_model_changes_stop_automatic_calls(
    context: FrozenContext, store: ArtifactStore, change: dict[str, Any], code: str
) -> None:
    adapter = ScriptedAdapter(context, mode=Mode.LIVE)
    adapter.scripts["planner"] = [reply(adapter.spec, **change)]
    report = pipeline(adapter, pricing=rates()).run(context, store)
    assert report.failure_code == code and len(report.calls) == 1
    assert report.candidate_id is None


def test_adapter_exception_text_is_never_persisted(
    context: FrozenContext, store: ArtifactStore
) -> None:
    adapter = ScriptedAdapter(context)
    private = "PRIVATE_EXCEPTION_WITH_AUTHORIZATION_SECRET"
    adapter.scripts["planner"] = [RuntimeError(private), TimeoutError(private)]
    report = pipeline(adapter).run(context, store)
    assert report.status == "REJECTED" and len(report.calls) == 2
    assert [c.status for c in report.calls] == ["error", "timeout"]
    assert private not in report.model_dump_json()
    assert all(
        private not in p.read_text("utf-8") for p in (store.path / "exchanges").glob("*.json")
    )


def test_recorded_exact_context_has_visible_lineage_without_new_live_cost(
    context: FrozenContext, store: ArtifactStore, tmp_path: Path
) -> None:
    from apps.control_plane.generation.client import RecordedAdapter

    original = pipeline(ScriptedAdapter(context, mode=Mode.LIVE), pricing=rates()).run(
        context, store
    )
    assert original.status == "GENERATED"
    exchanges = [
        load_recorded_exchange(store.path / f"exchanges/{i:02d}.json") for i in range(1, 4)
    ]
    replay_store = ArtifactStore(tmp_path / "replay", context.run_id, uuid4())
    replay = GenerationPipeline(RecordedAdapter(exchanges), MODEL, now=lambda: NOW).run(
        context, replay_store
    )
    assert replay.status == "GENERATED" and replay.mode == Mode.RECORDED
    assert replay.replay_sources == [e.exchange_sha256 for e in exchanges]
    assert all(call.mode == Mode.RECORDED for call in replay.calls)
    assert replay.cost_usd is None


def test_recorded_replays_local_schema_failure_and_rechecks_the_same_raw_output(
    context: FrozenContext, store: ArtifactStore, tmp_path: Path
) -> None:
    from apps.control_plane.generation.client import RecordedAdapter

    adapter = ScriptedAdapter(context, mode=Mode.LIVE)
    adapter.scripts["planner"] = [{}, adapter.spec]
    original = pipeline(adapter, pricing=rates()).run(context, store)
    assert original.status == "GENERATED" and len(original.calls) == 4
    exchanges = [
        load_recorded_exchange(store.path / f"exchanges/{i:02d}.json") for i in range(1, 5)
    ]
    replay_store = ArtifactStore(tmp_path / "replay", context.run_id, uuid4())
    replay = GenerationPipeline(RecordedAdapter(exchanges), MODEL, now=lambda: NOW).run(
        context, replay_store
    )
    assert replay.status == "GENERATED" and len(replay.calls) == 4
    assert replay.calls[0].error_code == "INVALID_OUTPUT_SCHEMA"
    first = load_recorded_exchange(replay_store.path / "exchanges/01.json")
    assert first.reply.content_utf8 == "{}"


def test_recorded_preserves_json_syntax_failure_before_a_successful_retry(
    context: FrozenContext, store: ArtifactStore, tmp_path: Path
) -> None:
    from apps.control_plane.generation.client import RecordedAdapter

    adapter = ScriptedAdapter(context, mode=Mode.LIVE)
    adapter.scripts["planner"] = [reply(None, content_utf8="{"), adapter.spec]
    original = pipeline(adapter, pricing=rates()).run(context, store)
    assert original.status == "GENERATED" and len(original.calls) == 4
    exchanges = [
        load_recorded_exchange(store.path / f"exchanges/{i:02d}.json") for i in range(1, 5)
    ]
    replay_store = ArtifactStore(tmp_path / "syntax-replay", context.run_id, uuid4())
    replay = GenerationPipeline(RecordedAdapter(exchanges), MODEL, now=lambda: NOW).run(
        context, replay_store
    )
    assert replay.status == "GENERATED" and len(replay.calls) == 4
    assert [call.role for call in replay.calls] == [call.role for call in original.calls]
    assert replay.calls[0].status == "error"
    assert replay.calls[0].error_code == "INVALID_OUTPUT_SCHEMA"
    first = load_recorded_exchange(replay_store.path / "exchanges/01.json")
    assert first.reply.content_utf8 == "{"
    assert replay.replay_sources == [exchange.exchange_sha256 for exchange in exchanges]


def test_storage_failure_does_not_spend_another_model_call(
    context: FrozenContext, store: ArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = ScriptedAdapter(context)
    write = store.write_json

    def failed_spec(name: str, value: object) -> str:
        if name == "spec.json":
            raise GenerationError("ARTIFACT_STORAGE_ERROR")
        return write(name, value)  # type: ignore[arg-type]

    monkeypatch.setattr(store, "write_json", failed_spec)
    report = pipeline(adapter).run(context, store)
    assert report.failure_code == "ARTIFACT_STORAGE_ERROR" and len(report.calls) == 1
    assert (store.path / "report.json").exists()


def test_report_failure_is_not_returned_as_success(
    context: FrozenContext, store: ArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = store.write_json

    def failed_report(name: str, value: object) -> str:
        if name == "report.json":
            raise OSError("synthetic disk failure")
        return write(name, value)  # type: ignore[arg-type]

    monkeypatch.setattr(store, "write_json", failed_report)
    with pytest.raises(GenerationError, match="REPORT_WRITE_FAILED"):
        pipeline(ScriptedAdapter(context)).run(context, store)


LOCAL_MODEL = "qwen2.5-coder:3b"
LOCAL_DIGEST = "a" * 64


def local_transport(
    context: FrozenContext,
    *,
    changes: dict[str, Any] | None = None,
    fail: bool = False,
) -> tuple[httpx.MockTransport, list[dict[str, Any]]]:
    """Synthetic loopback HTTP responses, not real local inference or model output."""
    spec = spec_data(context)
    outputs = [spec, plan_data(spec), generation_data(spec)]
    chats: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "127.0.0.1" and request.url.port == 11434
        if request.method == "GET" and request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.16"})
        if request.method == "GET" and request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": LOCAL_MODEL,
                            "model": LOCAL_MODEL,
                            "digest": "sha256:" + LOCAL_DIGEST,
                        }
                    ]
                },
            )
        assert request.method == "POST" and request.url.path == "/api/chat"
        chats.append(json.loads(request.content))
        if fail:
            raise httpx.ReadTimeout("synthetic timeout", request=request)
        value = {
            "model": LOCAL_MODEL,
            "done": True,
            "done_reason": "stop",
            "message": {
                "role": "assistant",
                "content": json.dumps(outputs[min(len(chats) - 1, 2)]),
            },
            "prompt_eval_count": 10,
            "eval_count": 20,
        }
        value.update(changes or {})
        return httpx.Response(200, json=value)

    return httpx.MockTransport(handler), chats


def test_real_local_adapter_type_uses_zero_provider_fee_without_cloud_pricing(
    context: FrozenContext,
    store: ArtifactStore,
) -> None:
    from apps.control_plane.generation.ollama import OllamaAdapter

    transport, chats = local_transport(context)
    adapter = OllamaAdapter(LOCAL_MODEL, transport=transport)
    report = GenerationPipeline(adapter, LOCAL_MODEL, now=lambda: NOW).run(context, store)
    assert report.status == "GENERATED" and len(chats) == len(report.calls) == 3
    assert report.mode == Mode.LIVE and report.verification_status == "NOT_VERIFIED"
    assert report.cost_usd == 0
    assert {call.cost_usd for call in report.calls} == {0}
    assert {call.pricing_version for call in report.calls} == {"local-provider-fee-zero-v1"}
    assert all(call.input_tokens == 10 and call.output_tokens == 20 for call in report.calls)
    assert all(call.cached_tokens is None for call in report.calls)
    assert report.inference_provenance
    assert {item.model_digest for item in report.inference_provenance} == {LOCAL_DIGEST}
    assert all(item.backend == "ollama_local" for item in report.inference_provenance)
    assert len(report.inference_provenance) == len(
        {item.model_dump_json() for item in report.inference_provenance}
    )
    exchange = load_recorded_exchange(store.path / "exchanges/01.json")
    assert exchange.reply.inference_provenance is not None
    assert exchange.reply.inference_provenance.model_digest == LOCAL_DIGEST
    assert exchange.reply.response_id is None


def test_local_missing_usage_stays_null_while_only_provider_fee_is_known_zero(
    context: FrozenContext,
    store: ArtifactStore,
) -> None:
    from apps.control_plane.generation.ollama import OllamaAdapter

    transport, _ = local_transport(context, changes={"prompt_eval_count": None, "eval_count": None})
    report = GenerationPipeline(
        OllamaAdapter(LOCAL_MODEL, transport=transport), LOCAL_MODEL, now=lambda: NOW
    ).run(context, store)
    assert report.status == "GENERATED" and len(report.calls) == 3
    assert report.cost_usd == 0
    assert all(
        call.input_tokens is call.output_tokens is call.cached_tokens is None
        for call in report.calls
    )
    exchange = load_recorded_exchange(store.path / "exchanges/01.json")
    assert exchange.reply.input_tokens is exchange.reply.output_tokens is None


@pytest.mark.parametrize("metadata_mode", [Mode.LIVE, Mode.FAKE])
def test_reply_claiming_local_provenance_cannot_select_local_pricing_policy(
    context: FrozenContext,
    store: ArtifactStore,
    metadata_mode: Mode,
) -> None:
    adapter = ScriptedAdapter(context, mode=metadata_mode)
    metadata = InferenceProvenance(
        runtime_version="synthetic-test", model_digest=LOCAL_DIGEST, settings_sha256="b" * 64
    )
    adapter.scripts["planner"] = [
        reply(adapter.spec, inference_provenance=metadata.model_dump(mode="json"))
    ]
    if metadata_mode == Mode.LIVE:
        with pytest.raises(GenerationError, match="LIVE_PRICING_REQUIRED"):
            pipeline(adapter)
        assert not adapter.requests
    else:
        report = pipeline(adapter).run(context, store)
        assert report.status == "GENERATED" and report.cost_usd is None
        assert report.inference_provenance == []
        assert all(call.pricing_version is None for call in report.calls)


def test_local_provenance_does_not_relax_cloud_live_usage_requirements(
    context: FrozenContext,
    store: ArtifactStore,
) -> None:
    adapter = ScriptedAdapter(context, mode=Mode.LIVE)
    metadata = InferenceProvenance(
        runtime_version="synthetic-test", model_digest=LOCAL_DIGEST, settings_sha256="b" * 64
    )
    uncertain = reply(
        adapter.spec, cached_tokens=None, inference_provenance=metadata.model_dump(mode="json")
    )
    adapter.scripts["planner"] = [uncertain, uncertain]
    report = pipeline(adapter, pricing=rates()).run(context, store)
    assert report.status == "REJECTED" and report.failure_code == "USAGE_UNKNOWN"
    assert len(report.calls) == 2 and report.cost_usd is None
    assert report.inference_provenance == []


@pytest.mark.parametrize(
    ("change", "expected_error"),
    [
        ({"inference_provenance": None}, "LOCAL_PROVENANCE_MISSING"),
        ({"reported_model": "some-other-local-model"}, "MODEL_MISMATCH"),
        ({"reported_model": None}, "MODEL_MISMATCH"),
        ({"cached_tokens": 11}, "USAGE_INVALID"),
        ({"output_tokens": 4001}, "USAGE_EXCEEDS_RESERVATION"),
    ],
)
def test_local_central_gate_blocks_bad_completed_metadata_and_usage_without_retry(
    context: FrozenContext,
    store: ArtifactStore,
    monkeypatch: pytest.MonkeyPatch,
    change: dict[str, Any],
    expected_error: str,
) -> None:
    from apps.control_plane.generation.ollama import OllamaAdapter

    transport, chats = local_transport(context)
    adapter = OllamaAdapter(LOCAL_MODEL, transport=transport)
    complete = adapter.complete

    def mutated(request: RoleRequest, timeout_seconds: float) -> RoleReply:
        return complete(request, timeout_seconds).model_copy(update=change)

    monkeypatch.setattr(adapter, "complete", mutated)
    report = GenerationPipeline(adapter, LOCAL_MODEL, now=lambda: NOW).run(context, store)
    assert report.status == "REJECTED" and report.failure_code == expected_error
    assert len(chats) == len(report.calls) == 1 and report.candidate_id is None
    assert report.cost_usd == 0 and report.calls[0].cost_usd == 0


def test_local_digest_is_bound_to_trusted_adapter_before_first_completion(
    context: FrozenContext,
    store: ArtifactStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.control_plane.generation.ollama import OllamaAdapter

    transport, chats = local_transport(context)
    adapter = OllamaAdapter(LOCAL_MODEL, transport=transport)
    complete = adapter.complete

    def changed_weights(request: RoleRequest, timeout_seconds: float) -> RoleReply:
        result = complete(request, timeout_seconds)
        assert result.inference_provenance is not None
        return result.model_copy(
            update={
                "inference_provenance": result.inference_provenance.model_copy(
                    update={"model_digest": "b" * 64}
                )
            }
        )

    monkeypatch.setattr(adapter, "complete", changed_weights)
    report = GenerationPipeline(adapter, LOCAL_MODEL, now=lambda: NOW).run(context, store)
    assert report.failure_code == "LOCAL_MODEL_DIGEST_MISMATCH"
    assert len(chats) == len(report.calls) == 1 and report.candidate_id is None
    assert report.cost_usd == 0


def test_local_request_budget_is_enforced_with_free_provider_fees(
    context: FrozenContext,
    store: ArtifactStore,
) -> None:
    from apps.control_plane.generation.ollama import OllamaAdapter

    transport, chats = local_transport(context)
    report = GenerationPipeline(
        OllamaAdapter(LOCAL_MODEL, transport=transport),
        LOCAL_MODEL,
        limits=JobLimits(max_requests=2),
        now=lambda: NOW,
    ).run(context, store)
    assert report.failure_code == "REQUEST_BUDGET_EXHAUSTED"
    assert len(chats) == len(report.calls) == 2 and report.candidate_id is None
    assert report.cost_usd == 0


def test_local_timeout_failures_record_zero_provider_fees_without_provenance_bypass(
    context: FrozenContext,
    store: ArtifactStore,
) -> None:
    from apps.control_plane.generation.ollama import OllamaAdapter

    transport, chats = local_transport(context, fail=True)
    report = GenerationPipeline(
        OllamaAdapter(LOCAL_MODEL, transport=transport), LOCAL_MODEL, now=lambda: NOW
    ).run(context, store)
    assert report.status == "REJECTED" and report.candidate_id is None
    assert len(chats) == len(report.calls) == 2
    assert all(call.status == "timeout" and call.error_code for call in report.calls)
    assert all(call.input_tokens is None and call.output_tokens is None for call in report.calls)
    assert report.cost_usd == 0


def test_local_no_fee_policy_preserves_the_global_deadline(
    context: FrozenContext,
    store: ArtifactStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.control_plane.generation.ollama import OllamaAdapter

    transport, chats = local_transport(context)
    adapter = OllamaAdapter(LOCAL_MODEL, transport=transport)
    complete = adapter.complete
    observed_time = [0.0]

    def late(request: RoleRequest, timeout_seconds: float) -> RoleReply:
        result = complete(request, timeout_seconds)
        observed_time[0] = 601.0
        return result

    monkeypatch.setattr(adapter, "complete", late)
    report = GenerationPipeline(
        adapter,
        LOCAL_MODEL,
        clock=lambda: observed_time[0],
        now=lambda: NOW,
    ).run(context, store)
    assert report.failure_code == "DEADLINE_EXCEEDED"
    assert len(chats) == len(report.calls) == 1 and report.candidate_id is None
    assert report.cost_usd == 0


def test_extended_local_request_profile_still_uses_remaining_600_second_job_budget(
    context: FrozenContext,
    store: ArtifactStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.control_plane.generation.ollama import OllamaAdapter

    transport, _chats = local_transport(context)
    adapter = OllamaAdapter(LOCAL_MODEL, transport=transport)
    original = adapter.complete
    elapsed = [0.0]
    timeouts: list[float] = []

    def simulated_slow(request: RoleRequest, timeout_seconds: float) -> RoleReply:
        timeouts.append(timeout_seconds)
        reply = original(request, timeout_seconds)
        elapsed[0] += 230.0
        return reply

    monkeypatch.setattr(adapter, "complete", simulated_slow)
    report = GenerationPipeline(
        adapter, LOCAL_MODEL, limits=JobLimits(request_timeout_seconds=240),
        clock=lambda: elapsed[0], now=lambda: NOW,
    ).run(context, store)
    assert timeouts == [240.0, 240.0, 140.0]
    assert report.failure_code == "DEADLINE_EXCEEDED"
    assert report.candidate_id is None and len(report.calls) == 3


def test_extended_request_timeout_cannot_be_used_by_a_nonlocal_adapter() -> None:
    from apps.control_plane.generation.client import FakeAdapter

    with pytest.raises(GenerationError, match="^NONLOCAL_REQUEST_TIMEOUT_EXCEEDED$"):
        GenerationPipeline(FakeAdapter([]), MODEL, limits=JobLimits(request_timeout_seconds=121))
