"""Compact orchestration with explicit FAKE/MockTransport data, never real inference."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest

from apps.control_plane.evidence import EvidenceCollector
from apps.control_plane.generation.client import FakeAdapter, LiveAdapter, RecordedAdapter
from apps.control_plane.generation.compact import PROMPT_VERSION as VERSION
from apps.control_plane.generation.ollama import OllamaAdapter
from apps.control_plane.generation.pipeline import GenerationPipeline
from apps.control_plane.generation.public_framework import SCAFFOLD_FILES
from apps.control_plane.generation.storage import ArtifactStore, load_recorded_exchange
from apps.control_plane.generation.types import (
    GenerationError,
    JobLimits,
    JobReport,
    RecordedExchange,
    Role,
    RoleReply,
    RoleRequest,
)
from apps.control_plane.generation.validation import FrozenContext, load_context
from packages.contracts.common import Mode, contract_digest
from packages.contracts.models import GenerationOutput, RecoverySpec, TestPlan
from scripts.phase4_fixtures import TEST_CANARY, _generated, _plan

pytestmark = pytest.mark.phase4
ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 16, 12, tzinfo=UTC)
MODEL = "synthetic-compact:model"
PROFILE = "compact-local-v1"
LEGACY_VERSION = "phase4-v10-compact-transport"
PREVIOUS_VERSION = "phase4-v11-exact-refs"
AUTHOR_COMPACT_VERSION = "phase4-v12-compact-tests"
PLATFORM_ABI_VERSION = "phase4-v13-platform-abi"
STATUS_VERSION = "phase4-v14-requirement-status"
BOUNDED_VERSION = "phase4-v15-bounded-runtime"
SCAFFOLD_VERSION = "phase4-v17-public-scaffold"
ITEM_ABI_VERSION = "phase4-v18-item-abi"
THINKING_EVIDENCE_VERSION = "phase4-v19-thinking-evidence"
NONTHINKING_EVIDENCE_VERSION = "phase4-v20-bounded-evidence"
PUBLIC_FEEDBACK_VERSION = "phase4-v21-public-feedback"
SINGLE_ITEM_TESTS_VERSION = "phase4-v22-single-item-tests"
CALCULATED_TESTS_VERSION = "phase4-v23-calculated-tests"


@pytest.fixture
def context(tmp_path: Path) -> FrozenContext:
    run, incident = uuid4(), uuid4()
    root = tmp_path / "evidence"
    bundle = EvidenceCollector().collect(ROOT / "evidence/dev_a", incident, run, root, NOW)
    return load_context(root, run, bundle.bundle_sha256, now=NOW, incident_id=incident)


@pytest.mark.parametrize("profile", ["", "compact", "COMPACT-LOCAL-V1", None, 1, []])
def test_invalid_profile_is_rejected_before_any_adapter_call(profile: Any) -> None:
    adapter = FakeAdapter([])
    with pytest.raises(GenerationError, match="^INVALID_GENERATION_PROFILE$"):
        GenerationPipeline(adapter, MODEL, profile=profile)
    assert adapter.requests == []


def test_compact_metered_live_is_rejected_before_pricing_or_http() -> None:
    def forbid(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("Paid adapter must never be called")

    adapter = LiveAdapter("synthetic-not-a-real-key", transport=httpx.MockTransport(forbid))
    with pytest.raises(GenerationError, match="^COMPACT_PROFILE_ADAPTER_FORBIDDEN$"):
        GenerationPipeline(adapter, MODEL, profile=PROFILE)


def test_fake_class_cannot_relabel_itself_as_live_for_compact() -> None:
    class SpoofFake(FakeAdapter):
        mode = Mode.LIVE

    adapter = SpoofFake([])
    with pytest.raises(GenerationError, match="^COMPACT_PROFILE_ADAPTER_FORBIDDEN$"):
        GenerationPipeline(adapter, MODEL, profile=PROFILE)
    assert adapter.requests == []


def test_profile_rechecks_adapter_mode_before_running(context: FrozenContext, tmp_path: Path) -> None:
    adapter = FakeAdapter([])
    pipeline = GenerationPipeline(adapter, MODEL, profile=PROFILE)
    adapter.mode = Mode.LIVE
    store = ArtifactStore(tmp_path / "jobs", context.run_id, uuid4())
    with pytest.raises(GenerationError, match="^COMPACT_PROFILE_ADAPTER_FORBIDDEN$"):
        pipeline.run(context, store)
    assert adapter.requests == [] and not (store.path / "report.json").exists()


def raw_planner(context: FrozenContext) -> dict[str, Any]:
    """Hand-authored source declarations, never claimed to be model inference."""
    source = next(item for item in context.bundle.artifacts if item.kind == "service_spec")

    def ref(line: int) -> dict[str, str]:
        return {
            "artifact_id": str(source.artifact_id),
            "locator": f"lines:{line}-{line}",
            "quote": context.content["service.md"].splitlines()[line - 1],
        }

    return {
        "fields": {
            "pickup_time": {"status": "required", "evidence_refs": [ref(3)], "max_length": None},
            "table_number": {"status": "excluded", "evidence_refs": [ref(4)], "max_length": None},
            "allergy_memo": {"status": "optional", "evidence_refs": [ref(4)], "max_length": None},
        },
        "features": {
            name: {"supported": True, "evidence_refs": [ref(2)]}
            for name in ("catalog_view", "cart", "order_submit", "order_confirmation")
        },
        "constraints": {
            "min_total": {"value": 5000, "evidence_refs": [ref(3)]},
            "max_quantity": None,
            "pickup_window": None,
        },
        "unknowns": [],
    }


def raw_role(request: RoleRequest, context: FrozenContext) -> dict[str, Any]:
    if request.role == "planner":
        return raw_planner(context)
    payload = json.loads(request.input_json)
    spec = RecoverySpec.model_validate_json(json.dumps(payload["recovery_spec"]))
    if request.role == "test_author":
        plan = _plan(spec, "dev_a")
        data = compact_author_data(spec, plan)
        if request.prompt_version == CALCULATED_TESTS_VERSION:
            from test_generation_compact_contracts import calculated_author_raw

            return calculated_author_raw(spec, context.catalog, data)
        return (
            data
            if request.prompt_version in {
                AUTHOR_COMPACT_VERSION, PLATFORM_ABI_VERSION, STATUS_VERSION, BOUNDED_VERSION,
                VERSION, SCAFFOLD_VERSION, ITEM_ABI_VERSION, THINKING_EVIDENCE_VERSION,
                NONTHINKING_EVIDENCE_VERSION, PUBLIC_FEEDBACK_VERSION,
                SINGLE_ITEM_TESTS_VERSION, CALCULATED_TESTS_VERSION,
            }
            else plan.model_dump(mode="json")
        )
    output = _generated(spec)
    files: dict[str, str] = {file.path: file.content_utf8 for file in output.files}
    if request.prompt_version in {
        SCAFFOLD_VERSION, ITEM_ABI_VERSION, THINKING_EVIDENCE_VERSION,
        NONTHINKING_EVIDENCE_VERSION, PUBLIC_FEEDBACK_VERSION,
        SINGLE_ITEM_TESTS_VERSION, CALCULATED_TESTS_VERSION,
    }:
        files.update(SCAFFOLD_FILES)
    if request.prompt_version in {
        STATUS_VERSION, BOUNDED_VERSION, VERSION, SCAFFOLD_VERSION, ITEM_ABI_VERSION,
        THINKING_EVIDENCE_VERSION,
        NONTHINKING_EVIDENCE_VERSION, PUBLIC_FEEDBACK_VERSION,
        SINGLE_ITEM_TESTS_VERSION, CALCULATED_TESTS_VERSION,
    }:
        return {
            "files": files,
            "requirement_status": {
                name: "implemented" for name in output.implemented_requirement_ids
            },
        }
    return {
        "files": {file.path: file.content_utf8 for file in output.files},
        "implemented_requirement_ids": output.implemented_requirement_ids,
        "unresolved_requirement_ids": [],
    }


def compact_author_data(spec: RecoverySpec, plan: TestPlan) -> dict[str, Any]:
    """Hand-written P12 assertions/requests; the fixture does not execute orders."""
    valid = plan.cases[0].model_dump(mode="json")
    rejected: dict[str, Any] = {}
    for rule in spec.business_rules:
        order = json.loads(json.dumps(valid["request"]))
        if rule.kind == "required_field":
            order["fields"][rule.target_field] = None
        elif rule.kind == "min_total":
            order["items"] = [{"product_id": "tea", "quantity": 1}]
        elif rule.kind == "max_quantity":
            order["items"] = [{"product_id": "coffee", "quantity": 5}]
        else:
            raise AssertionError("Unimplemented hand-authored synthetic rule fixture")
        rejected[rule.rule_id] = {
            "request": order,
            "expected": {
                "status": 422, "error_code": "BUSINESS_RULE_VIOLATION",
                "contains_field_names": [], "order_count_delta": 0,
            },
        }
    page: dict[str, Any] = {
        "status": 200, "error_code": None, "contains_field_names": [], "order_count_delta": 0,
    }
    return {
        "catalog": dict(page, contains_field_names=["product_id", "price_krw"]),
        "cart": dict(page, contains_field_names=["quantity"]),
        "confirmation": dict(page),
        "valid_order": {"request": valid["request"], "expected": valid["expected"]},
        "rule_rejections": rejected,
    }


Mutate = Callable[[RoleRequest, dict[str, Any]], dict[str, Any]]


class SyntheticRaw:
    """Shared hand-authored replies for FAKE and MockTransport protocol tests."""

    def __init__(self, context: FrozenContext, mutate: Mutate | None = None) -> None:
        self.context = context
        self.mutate = mutate
        self.texts: list[str] = []
        self.requests: list[RoleRequest] = []

    def reply(self, request: RoleRequest) -> RoleReply:
        value = raw_role(request, self.context)
        if self.mutate is not None:
            value = self.mutate(request, value)
        text = json.dumps(value, ensure_ascii=False, indent=1)
        self.texts.append(text)
        self.requests.append(request)
        return RoleReply(
            status="completed", content_utf8=text, response_id=None,
            reported_model=MODEL, input_tokens=None, output_tokens=None,
            cached_tokens=None, latency_ms=0, error_code=None,
        )


def exchanges(store: ArtifactStore, report: JobReport) -> list[RecordedExchange]:
    return [
        load_recorded_exchange(store.path / f"exchanges/{number:02d}.json")
        for number in range(1, len(report.calls) + 1)
    ]


def assert_compiled_artifacts(
    store: ArtifactStore, report: JobReport, scripted: SyntheticRaw,
) -> None:
    assert report.status == "GENERATED" and report.failure_code is None
    assert report.verification_status == "NOT_VERIFIED"
    assert report.candidate_id is not None
    spec = RecoverySpec.model_validate_json((store.path / "spec.json").read_bytes())
    plan = TestPlan.model_validate_json(
        (store.path / "tests_generated/test_plan.json").read_bytes()
    )
    assert report.spec_sha256 == contract_digest(spec)
    assert report.test_plan_sha256 == contract_digest(plan)
    assert {field.name: field.required for field in spec.order_fields} == {
        "pickup_time": True, "allergy_memo": False,
    }
    assert {rule.rule_id for rule in spec.business_rules} == {"required_pickup_time", "min_total"}
    sources = exchanges(store, report)
    assert [item.reply.content_utf8 for item in sources] == scripted.texts
    assert all(
        item.request.prompt_version == scripted.requests[0].prompt_version for item in sources
    )
    assert sources[1].reply.content_utf8 is not None
    assert TEST_CANARY in sources[1].reply.content_utf8
    assert TEST_CANARY not in sources[2].request.input_json
    assert report.test_plan_sha256 not in sources[2].request.input_artifact_hashes
    candidate_root = store.path / "candidates" / str(report.candidate_id)
    generated = GenerationOutput.model_validate_json((candidate_root / "output.json").read_bytes())
    raw_files = json.loads(scripted.texts[-1])["files"]
    assert {file.path: file.content_utf8 for file in generated.files} == raw_files
    for name, text in raw_files.items():
        assert (candidate_root / name).read_bytes() == text.encode("utf-8")
    assert 'raise RuntimeError("FAKE_SOURCE_MUST_NOT_EXECUTE")' in raw_files["generated/routes.py"]
    draft = store.verify_candidate(report.candidate_id)
    assert draft.generation_output_sha256 == contract_digest(generated)
    assert draft.verification_status == "NOT_VERIFIED"


def test_compact_fake_three_roles_preserve_raw_and_source_bytes_without_execution(
    context: FrozenContext, tmp_path: Path,
) -> None:
    scripted = SyntheticRaw(context)
    adapter = FakeAdapter(scripted.reply)
    store = ArtifactStore(tmp_path / "fake", context.run_id, uuid4())
    report = GenerationPipeline(adapter, MODEL, profile=PROFILE, now=lambda: NOW).run(context, store)
    assert len(report.calls) == 3 and report.mode == Mode.FAKE
    assert {call.prompt_version for call in report.calls} == {VERSION}
    assert report.cost_usd is None and report.inference_provenance == []
    assert all(call.mode == Mode.FAKE for call in report.calls)
    assert_compiled_artifacts(store, report, scripted)
    with pytest.raises(GenerationError, match="^RECORDED_BINDING_INVALID$"):
        RecordedAdapter(exchanges(store, report))


@pytest.mark.parametrize("failure", ["schema", "path", "syntax", "unresolved"])
def test_compact_failure_is_not_repaired_or_published(
    context: FrozenContext, tmp_path: Path, failure: str,
) -> None:
    def mutate(request: RoleRequest, value: dict[str, Any]) -> dict[str, Any]:
        if request.role == "planner" and failure == "schema":
            return {"fields": {}}
        if request.role != "generator":
            return value
        if failure == "path":
            value["files"]["../escape.py"] = "raise AssertionError('never execute')\n"
        elif failure == "syntax":
            value["files"]["generated/validation.py"] = "def broken(:\n"
        elif failure == "unresolved":
            if "requirement_status" in value:
                value["requirement_status"]["min_total"] = "unresolved"
            else:
                value["unresolved_requirement_ids"] = ["min_total"]
                value["implemented_requirement_ids"].remove("min_total")
        return value

    scripted = SyntheticRaw(context, mutate)
    store = ArtifactStore(tmp_path / "bad", context.run_id, uuid4())
    report = GenerationPipeline(
        FakeAdapter(scripted.reply), MODEL, profile=PROFILE, now=lambda: NOW,
    ).run(context, store)
    expected = {
        "schema": "INVALID_OUTPUT_SCHEMA", "path": "INVALID_OUTPUT_SCHEMA",
        "syntax": "CANDIDATE_PYTHON_SYNTAX", "unresolved": "UNRESOLVED_REQUIREMENTS",
    }[failure]
    assert report.status == "REJECTED" and report.failure_code == expected
    assert report.candidate_id is None and not (store.path / "candidates").exists()
    assert len(report.calls) == (2 if failure == "schema" else 4)
    assert [item.reply.content_utf8 for item in exchanges(store, report)] == scripted.texts
    assert not (tmp_path / "escape.py").exists()


def test_compact_keeps_call_budget_and_does_not_generate_after_exhaustion(
    context: FrozenContext, tmp_path: Path,
) -> None:
    scripted = SyntheticRaw(context)
    store = ArtifactStore(tmp_path / "budget", context.run_id, uuid4())
    report = GenerationPipeline(
        FakeAdapter(scripted.reply), MODEL, profile=PROFILE,
        limits=JobLimits(max_requests=2), now=lambda: NOW,
    ).run(context, store)
    assert report.failure_code == "REQUEST_BUDGET_EXHAUSTED" and len(report.calls) == 2
    assert report.spec_sha256 and report.test_plan_sha256 and report.candidate_id is None
    assert [request.role for request in scripted.requests] == ["planner", "test_author"]


def test_publicly_inconsistent_author_plan_retries_boundedly_before_generator(
    context: FrozenContext, tmp_path: Path,
) -> None:
    def inconsistent(request: RoleRequest, raw: dict[str, Any]) -> dict[str, Any]:
        if request.role == "test_author":
            raw["rule_rejections"]["min_total"]["request"]["items"] = [
                {"product_id": "rice", "quantity": 1}
            ]
        return raw

    scripted = SyntheticRaw(context, inconsistent)
    store = ArtifactStore(tmp_path / "inconsistent-author", context.run_id, uuid4())
    report = GenerationPipeline(FakeAdapter(scripted.reply), MODEL, profile=PROFILE,
        now=lambda: NOW).run(context, store)
    assert report.status == "REJECTED"
    assert report.failure_code == "AUTHORED_CONTRACT_INCONSISTENT"
    assert [request.role for request in scripted.requests] == ["planner", "test_author", "test_author"]
    assert len(report.calls) == 3 and report.candidate_id is None
    assert json.loads(scripted.requests[-1].input_json)["feedback_code"] == "AUTHORED_CONTRACT_INCONSISTENT"
    assert [exchange.reply.content_utf8 for exchange in exchanges(store, report)] == scripted.texts
    assert not (store.path / "tests_generated/test_plan.json").exists()
    assert not (store.path / "candidates").exists()


class MockLocal:
    """Synthetic HTTP protocol only; explicitly not a real model or research result."""

    def __init__(self, context: FrozenContext, mutate: Mutate | None = None) -> None:
        self.scripted = SyntheticRaw(context, mutate)
        self.calls: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.16"})
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": MODEL, "digest": "a" * 64}]})
        assert request.url.path == "/api/chat" and request.method == "POST"
        body = json.loads(request.content)
        # Recover the exact frozen request from the actual canonical builder;
        # this only authors hand-written HTTP fixture text, never provider output.
        from apps.control_plane.generation.compact import make_request
        from apps.control_plane.generation.prompts import build_request

        payload = json.loads(body["messages"][1]["content"])
        spec = (
            RecoverySpec.model_validate_json(json.dumps(payload["recovery_spec"]))
            if "recovery_spec" in payload else None
        )
        # The successful protocol fixture is exactly three calls in public order.
        roles: tuple[Role, ...] = ("planner", "test_author", "generator")
        role = roles[len(self.scripted.requests)]
        frozen = make_request(build_request(role, self.scripted.context, spec, model=MODEL))
        assert frozen.input_json == body["messages"][1]["content"]
        text = self.scripted.reply(frozen).content_utf8
        return httpx.Response(200, json={
            "model": MODEL, "done": True, "done_reason": "stop",
            "message": {"role": "assistant", "content": text},
            "prompt_eval_count": 10, "eval_count": 20,
        })


def local_source(
    context: FrozenContext, tmp_path: Path,
) -> tuple[MockLocal, ArtifactStore, JobReport, list[RecordedExchange]]:
    api = MockLocal(context)
    adapter = OllamaAdapter(
        MODEL, expected_model_digest="a" * 64, transport=httpx.MockTransport(api.handle),
    )
    store = ArtifactStore(tmp_path / "mock-live", context.run_id, uuid4())
    report = GenerationPipeline(adapter, MODEL, profile=PROFILE, now=lambda: NOW).run(context, store)
    assert_compiled_artifacts(store, report, api.scripted)
    assert report.mode == Mode.LIVE and report.cost_usd == 0.0
    return api, store, report, exchanges(store, report)


def test_exact_compact_local_recording_replays_without_http_or_new_usage(
    context: FrozenContext, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    api, _, source_report, source = local_source(context, tmp_path)
    original_hashes = [item.exchange_sha256 for item in source]
    original_count = len(api.calls)

    def forbid(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("Recorded compact replay must not create an HTTP client")

    monkeypatch.setattr(httpx, "Client", forbid)
    store = ArtifactStore(tmp_path / "replayed", context.run_id, uuid4())
    report = GenerationPipeline(
        RecordedAdapter(source), MODEL, profile=PROFILE, now=lambda: NOW,
    ).run(context, store)
    assert_compiled_artifacts(store, report, api.scripted)
    assert report.mode == Mode.RECORDED and len(report.calls) == 3
    assert report.replay_sources == original_hashes
    assert report.cost_usd is None  # No invented metered price for offline replay.
    assert report.spec_sha256 == source_report.spec_sha256
    assert report.test_plan_sha256 == source_report.test_plan_sha256
    assert report.candidate_sha256 == source_report.candidate_sha256
    assert [item.exchange_sha256 for item in source] == original_hashes
    assert len(api.calls) == original_count
    for index, item in enumerate(exchanges(store, report)):
        assert item.record.mode == Mode.RECORDED
        assert (item.record.input_tokens, item.record.output_tokens, item.record.cached_tokens) == (0, 0, 0)
        assert item.reply.source_call_id == source[index].record.call_id
        assert item.reply.source_exchange_sha256 == original_hashes[index]
        assert item.reply.content_utf8 == source[index].reply.content_utf8
        assert item.reply.inference_provenance == source[index].reply.inference_provenance


@pytest.mark.parametrize("field,value", [
    ("run_id", uuid4()), ("model", "different:model"),
    ("input_json", '{"tampered":true}'), ("prompt_version", "phase4-v9-grounded-refs"),
    ("input_artifact_hashes", ["b" * 64]),
])
def test_compact_replay_request_mismatch_does_not_consume_source(
    context: FrozenContext, tmp_path: Path, field: str, value: Any,
) -> None:
    _, _, _, source = local_source(context, tmp_path)
    adapter = RecordedAdapter(source)
    wrong = source[0].request.model_copy(update={field: value})
    assert adapter.complete(wrong, 2).error_code == "RECORDED_REQUEST_MISMATCH"
    replay = adapter.complete(source[0].request, 2)
    assert replay.status == "completed" and replay.content_utf8 == source[0].reply.content_utf8


@pytest.mark.parametrize("violation", ["metered", "fake", "recorded", "runtime", "malformed"])
def test_compact_replay_requires_valid_pinned_local_live_source(
    context: FrozenContext, tmp_path: Path, violation: str,
) -> None:
    _, _, _, source = local_source(context, tmp_path)
    item = source[0].model_copy(deep=True)
    if violation == "metered":
        item.reply.inference_provenance = None
        item.reply.response_id = "synthetic-metered-response"
        item.record.response_id = item.reply.response_id
        item.record.cost_usd = 0.001
        item.record.pricing_version = "synthetic-metered-price"
    elif violation in {"fake", "recorded"}:
        item.record.mode = Mode.FAKE if violation == "fake" else Mode.RECORDED
    elif violation == "runtime":
        assert item.reply.inference_provenance is not None
        item.reply.inference_provenance.runtime_version = "0.13.0"
    else:
        item.reply.content_utf8 = '{"fields":{}}'
    with pytest.raises(GenerationError, match="^RECORDED_BINDING_INVALID$"):
        RecordedAdapter([item])


@pytest.mark.parametrize("text,code", [
    ('{"fields":{}}', "INVALID_OUTPUT_SCHEMA"),
    ('{"fields":{},"fields":{}}', "DUPLICATE_JSON_KEY"),
    ('{"fields":NaN}', "NONFINITE_JSON"),
])
def test_compact_local_rejection_retains_raw_for_same_downstream_parser(
    context: FrozenContext, tmp_path: Path, text: str, code: str,
) -> None:
    from apps.control_plane.generation.compact import parse_output

    _, _, _, source = local_source(context, tmp_path)
    item = source[0].model_copy(deep=True)
    item.reply.content_utf8 = text
    item.record.status = "error"
    item.record.error_code = code
    reply = RecordedAdapter([item]).complete(item.request, 2)
    assert reply.status == "completed" and reply.error_code is None
    assert reply.content_utf8 == text
    assert reply.source_exchange_sha256 == item.exchange_sha256
    with pytest.raises(GenerationError, match=f"^{code}$"):
        parse_output(text, RecoverySpec, item.request)


def test_compact_profile_mismatch_is_fatal_and_raw_response_is_preserved(
    context: FrozenContext, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.control_plane.generation import compact

    def mismatch(*args: Any, **kwargs: Any) -> None:
        raise GenerationError("COMPACT_PROFILE_MISMATCH")

    monkeypatch.setattr(compact, "parse_output", mismatch)
    scripted = SyntheticRaw(context)
    store = ArtifactStore(tmp_path / "fatal", context.run_id, uuid4())
    report = GenerationPipeline(
        FakeAdapter(scripted.reply), MODEL, profile=PROFILE, now=lambda: NOW,
    ).run(context, store)
    assert report.failure_code == "COMPACT_PROFILE_MISMATCH" and len(report.calls) == 1
    assert report.candidate_id is None
    assert exchanges(store, report)[0].reply.content_utf8 == scripted.texts[0]


def legacy_local_source(
    context: FrozenContext, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    version: str = LEGACY_VERSION,
) -> tuple[MockLocal, ArtifactStore, JobReport, list[RecordedExchange]]:
    """Historical compact MockTransport fixture, never a new LIVE profile choice."""
    from apps.control_plane.generation import compact

    original = compact.make_request

    def legacy(base: RoleRequest, *, prompt_version: str = version) -> RoleRequest:
        return original(base, prompt_version=version)

    with monkeypatch.context() as scoped:
        scoped.setattr(compact, "make_request", legacy)
        return local_source(context, tmp_path)


@pytest.mark.parametrize("version", [
    LEGACY_VERSION, PREVIOUS_VERSION, AUTHOR_COMPACT_VERSION, PLATFORM_ABI_VERSION,
    STATUS_VERSION, BOUNDED_VERSION,
])
def test_historical_compact_replay_preserves_original_version_without_upgrade(
    context: FrozenContext, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str,
) -> None:
    api, _, original_report, source = legacy_local_source(context, tmp_path, monkeypatch, version)
    assert {call.prompt_version for call in original_report.calls} == {version}
    assert source[1].reply.content_utf8 is not None
    author_raw = json.loads(source[1].reply.content_utf8)
    if version in {AUTHOR_COMPACT_VERSION, PLATFORM_ABI_VERSION, STATUS_VERSION, BOUNDED_VERSION}:
        assert set(author_raw) == {
            "catalog", "cart", "confirmation", "valid_order", "rule_rejections",
        }
    else:
        assert "cases" in author_raw and "rule_rejections" not in author_raw
    assert source[2].reply.content_utf8 is not None
    generator_raw = json.loads(source[2].reply.content_utf8)
    assert set(generator_raw) == (
        {"files", "requirement_status"}
        if version in {STATUS_VERSION, BOUNDED_VERSION}
        else {"files", "implemented_requirement_ids", "unresolved_requirement_ids"}
    )
    adapter = RecordedAdapter(source)
    assert adapter.compact_prompt_version == version
    with pytest.raises(AttributeError):
        adapter.compact_prompt_version = VERSION  # type: ignore[misc]
    store = ArtifactStore(tmp_path / "p10-replay", context.run_id, uuid4())
    report = GenerationPipeline(adapter, MODEL, profile=PROFILE, now=lambda: NOW).run(context, store)
    assert_compiled_artifacts(store, report, api.scripted)
    assert report.mode == Mode.RECORDED
    assert {call.prompt_version for call in report.calls} == {version}
    assert report.replay_sources == [item.exchange_sha256 for item in source]


@pytest.mark.parametrize("other_profile", [
    "current", "canonical", "previous", "compact_tests", "platform_abi",
])
def test_recorded_compact_profile_cannot_mix_prompt_protocols(
    context: FrozenContext, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, other_profile: str,
) -> None:
    _, _, _, historical = legacy_local_source(context, tmp_path / "old", monkeypatch)
    if other_profile == "current":
        _, _, current_report, source = local_source(context, tmp_path / "current")
        assert {call.prompt_version for call in current_report.calls} == {VERSION}
        other = source[0]
    elif other_profile == "previous":
        _, _, previous_report, source = legacy_local_source(
            context, tmp_path / "previous", monkeypatch, PREVIOUS_VERSION,
        )
        assert {call.prompt_version for call in previous_report.calls} == {PREVIOUS_VERSION}
        other = source[0]
    elif other_profile == "compact_tests":
        _, _, tests_report, source = legacy_local_source(
            context, tmp_path / "tests", monkeypatch, AUTHOR_COMPACT_VERSION,
        )
        assert {call.prompt_version for call in tests_report.calls} == {AUTHOR_COMPACT_VERSION}
        other = source[0]
    elif other_profile == "platform_abi":
        _, _, abi_report, source = legacy_local_source(
            context, tmp_path / "abi", monkeypatch, PLATFORM_ABI_VERSION,
        )
        assert {call.prompt_version for call in abi_report.calls} == {PLATFORM_ABI_VERSION}
        other = source[0]
    else:
        from apps.control_plane.generation.compact import parse_output
        from apps.control_plane.generation.ollama import local_settings
        from apps.control_plane.generation.prompts import build_request
        from apps.control_plane.generation.types import digest, json_bytes

        other = historical[0].model_copy(deep=True)
        other.request = build_request("planner", context, model=MODEL)
        assert historical[0].reply.content_utf8 is not None
        spec = parse_output(historical[0].reply.content_utf8, RecoverySpec, historical[0].request)
        other.reply.content_utf8 = spec.model_dump_json()
        other.record.prompt_version = other.request.prompt_version
        other.record.prompt_sha256 = other.request.request_sha256
        assert other.reply.inference_provenance is not None
        other.reply.inference_provenance.settings_sha256 = digest(json_bytes(local_settings(other.request)))
    # Each source is valid in isolation; only mixing their protocol is rejected.
    RecordedAdapter([historical[0]])
    RecordedAdapter([other])
    with pytest.raises(GenerationError, match="^RECORDED_PROTOCOL_MIXED$"):
        RecordedAdapter([historical[0], other])


def test_compact_supported_versions_stay_in_sync_with_recorded_local_guard() -> None:
    from apps.control_plane.generation.client import COMPACT_PROMPT_VERSIONS
    from apps.control_plane.generation.compact import SUPPORTED_PROMPT_VERSIONS

    assert COMPACT_PROMPT_VERSIONS == SUPPORTED_PROMPT_VERSIONS
    assert VERSION == "phase4-v16-authored-contracts"
    assert STATUS_VERSION in SUPPORTED_PROMPT_VERSIONS


@pytest.mark.parametrize("version", [
    SCAFFOLD_VERSION, ITEM_ABI_VERSION, THINKING_EVIDENCE_VERSION,
    NONTHINKING_EVIDENCE_VERSION, PUBLIC_FEEDBACK_VERSION,
    SINGLE_ITEM_TESTS_VERSION, CALCULATED_TESTS_VERSION,
])
def test_framework_protocol_roundtrip_preserves_exact_model_modules_and_replay_version(
    context: FrozenContext, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str,
) -> None:
    """MockTransport fixture only; not new inference or generated-code execution."""
    api, _, _, source = legacy_local_source(context, tmp_path / "source", monkeypatch, version)
    original_http_count = len(api.calls)
    adapter = RecordedAdapter(source)
    store = ArtifactStore(tmp_path / "replay", context.run_id, uuid4())
    report = GenerationPipeline(adapter, MODEL, profile=PROFILE, now=lambda: NOW).run(context, store)
    assert_compiled_artifacts(store, report, api.scripted)
    assert report.mode == Mode.RECORDED
    assert adapter.compact_prompt_version == version
    assert {call.prompt_version for call in report.calls} == {version}
    assert len(api.calls) == original_http_count
    assert report.replay_sources == [item.exchange_sha256 for item in source]
    raw_files = json.loads(api.scripted.texts[-1])["files"]
    assert all(raw_files[name] == content for name, content in SCAFFOLD_FILES.items())


def test_compact_author_compilation_preserves_raw_assertions_and_requests_with_fixed_metadata(
    context: FrozenContext, tmp_path: Path,
) -> None:
    scripted = SyntheticRaw(context)
    store = ArtifactStore(tmp_path / "author", context.run_id, uuid4())
    report = GenerationPipeline(
        FakeAdapter(scripted.reply), MODEL, profile=PROFILE, now=lambda: NOW,
    ).run(context, store)
    assert_compiled_artifacts(store, report, scripted)
    raw = json.loads(scripted.texts[1])
    assert set(raw) == {"catalog", "cart", "confirmation", "valid_order", "rule_rejections"}
    assert "cases" not in raw and "run_id" not in raw
    spec = RecoverySpec.model_validate_json((store.path / "spec.json").read_bytes())
    plan = TestPlan.model_validate_json((store.path / "tests_generated/test_plan.json").read_bytes())
    assert len(plan.cases) == 4 + len(spec.business_rules) == 6
    cases = {case.case_id: case for case in plan.cases}
    for name, case_id, action, page, requirement in (
        ("catalog", "compact_catalog", "catalog_get", None, "catalog_view"),
        ("cart", "compact_cart", "page_get", "index", "cart"),
        ("confirmation", "compact_confirmation", "page_get", "confirmation", "order_confirmation"),
    ):
        case = cases[case_id]
        assert (case.action, case.page_id, case.requirement_ids) == (action, page, [requirement])
        assert case.expected.model_dump(mode="json") == raw[name]
    valid = cases["compact_valid_order"]
    assert valid.request is not None
    assert valid.request.model_dump(mode="json") == raw["valid_order"]["request"]
    assert valid.expected.model_dump(mode="json") == raw["valid_order"]["expected"]
    assert valid.requirement_ids == ["order_submit", *[rule.rule_id for rule in spec.business_rules]]
    for index, rule in enumerate(spec.business_rules, 1):
        case = cases[f"compact_rule_{index:02d}"]
        assert case.request is not None and case.requirement_ids == [rule.rule_id]
        assert case.request.model_dump(mode="json") == raw["rule_rejections"][rule.rule_id]["request"]
        assert case.expected.model_dump(mode="json") == raw["rule_rejections"][rule.rule_id]["expected"]


@pytest.mark.parametrize("violation", ["extra_tags", "missing_rule", "fake_negative", "canonical"])
def test_compact_author_rejection_does_not_repair_assertions_or_publish_candidate(
    context: FrozenContext, tmp_path: Path, violation: str,
) -> None:
    def mutate(request: RoleRequest, raw: dict[str, Any]) -> dict[str, Any]:
        if request.role != "test_author":
            return raw
        if violation == "extra_tags":
            raw["requirement_ids"] = ["invented_coverage"]
        elif violation == "missing_rule":
            raw["rule_rejections"].pop(next(iter(raw["rule_rejections"])))
        elif violation == "fake_negative":
            for rejection in raw["rule_rejections"].values():
                rejection["expected"].update(status=201, error_code=None, order_count_delta=1)
        else:
            payload = json.loads(request.input_json)
            spec = RecoverySpec.model_validate_json(json.dumps(payload["recovery_spec"]))
            return _plan(spec, "dev_a").model_dump(mode="json")
        return raw

    scripted = SyntheticRaw(context, mutate)
    store = ArtifactStore(tmp_path / "invalid-author", context.run_id, uuid4())
    report = GenerationPipeline(
        FakeAdapter(scripted.reply), MODEL, profile=PROFILE, now=lambda: NOW,
    ).run(context, store)
    assert report.status == "REJECTED" and report.failure_code in {
        "INVALID_OUTPUT_SCHEMA", "INVALID_ROLE_OUTPUT",
    }
    assert report.test_plan_sha256 is None and report.candidate_id is None
    assert [request.role for request in scripted.requests] == ["planner", "test_author", "test_author"]
    assert [item.reply.content_utf8 for item in exchanges(store, report)] == scripted.texts
    assert not (store.path / "tests_generated/test_plan.json").exists()
    assert not (store.path / "candidates").exists()


def test_requirement_status_maps_only_model_declared_claims_and_preserves_source(
    context: FrozenContext, tmp_path: Path,
) -> None:
    scripted = SyntheticRaw(context)
    store = ArtifactStore(tmp_path / "status", context.run_id, uuid4())
    report = GenerationPipeline(
        FakeAdapter(scripted.reply), MODEL, profile=PROFILE, now=lambda: NOW,
    ).run(context, store)
    assert_compiled_artifacts(store, report, scripted)
    raw = json.loads(scripted.texts[2])
    assert set(raw) == {"files", "requirement_status"}
    spec = RecoverySpec.model_validate_json((store.path / "spec.json").read_bytes())
    required = {feature.feature_id for feature in spec.features} | {
        rule.rule_id for rule in spec.business_rules
    }
    assert set(raw["requirement_status"]) == required
    assert all(state == "implemented" for state in raw["requirement_status"].values())
    assert report.candidate_id is not None
    output = GenerationOutput.model_validate_json((
        store.path / "candidates" / str(report.candidate_id) / "output.json"
    ).read_bytes())
    assert set(output.implemented_requirement_ids) == {
        name for name, state in raw["requirement_status"].items() if state == "implemented"
    }
    assert output.unresolved_requirement_ids == []


@pytest.mark.parametrize("violation", ["missing_feature", "extra_id", "unresolved", "old_arrays"])
def test_requirement_status_failure_is_preserved_without_host_claim_completion(
    context: FrozenContext, tmp_path: Path, violation: str,
) -> None:
    def mutate(request: RoleRequest, raw: dict[str, Any]) -> dict[str, Any]:
        if request.role != "generator":
            return raw
        if violation == "missing_feature":
            raw["requirement_status"].pop("catalog_view")
        elif violation == "extra_id":
            raw["requirement_status"]["invented_coupon"] = "implemented"
        elif violation == "unresolved":
            raw["requirement_status"]["catalog_view"] = "unresolved"
        else:
            statuses = raw.pop("requirement_status")
            raw["implemented_requirement_ids"] = list(statuses)
            raw["unresolved_requirement_ids"] = []
        return raw

    scripted = SyntheticRaw(context, mutate)
    store = ArtifactStore(tmp_path / "invalid-status", context.run_id, uuid4())
    report = GenerationPipeline(
        FakeAdapter(scripted.reply), MODEL, profile=PROFILE, now=lambda: NOW,
    ).run(context, store)
    assert report.status == "REJECTED" and report.failure_code in {
        "UNRESOLVED_REQUIREMENTS", "INVALID_OUTPUT_SCHEMA",
    }
    assert len(report.calls) == 4 and report.candidate_id is None
    assert [item.reply.content_utf8 for item in exchanges(store, report)] == scripted.texts
    assert not (store.path / "candidates").exists()
    if violation == "unresolved":
        assert report.failure_code == "UNRESOLVED_REQUIREMENTS"
        assert json.loads(scripted.texts[-1])["requirement_status"]["catalog_view"] == "unresolved"
