"""Audit synthetic ledgers, including simulated LIVE metadata; no actual inference."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from apps.control_plane.generation.client import FakeAdapter, RecordedAdapter
from apps.control_plane.generation.ollama import (
    ORDERED_PROMPT_VERSION,
    ORDERED_TRANSPORT_POLICY,
    OllamaAdapter,
    local_settings,
    ordered_json_bytes,
)
from apps.control_plane.generation.pipeline import GenerationPipeline
from apps.control_plane.generation.prompts import PROMPT_VERSION
from apps.control_plane.generation.storage import ArtifactStore, load_recorded_exchange
from apps.control_plane.generation.types import (
    GenerationError,
    JobReport,
    RecordedExchange,
    digest,
    json_bytes,
)
from apps.control_plane.generation.validation import FrozenContext, load_context
from packages.contracts.common import Mode, contract_digest
from packages.contracts.models import (
    CatalogSnapshot,
    GenerationOutput,
    RecoverySpec,
    TestPlan,
    TestRequest,
)
from scripts import audit_local_generation as audit
from scripts import generate_local
from scripts.phase4_fixtures import FIXTURE_MODEL, _generated, _plan, _spec, prepare_fixture

pytestmark = pytest.mark.phase4
NOW = datetime(2026, 11, 20, 8, tzinfo=UTC)
REPOSITORY = Path(__file__).resolve().parents[2]
MODEL = "synthetic-audit:model"


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repository"
    for pack in ("dev_a", "dev_b"):
        destination = root / "evidence" / pack
        destination.mkdir(parents=True)
        for name in ("service.md", "schema.sql", "catalog.json", "manifest.json"):
            shutil.copyfile(REPOSITORY / "evidence" / pack / name, destination / name)
    monkeypatch.setattr(audit, "ROOT", root)
    monkeypatch.setattr(generate_local, "ROOT", root)
    original_client = httpx.Client

    def client(**kwargs: Any) -> httpx.Client:
        assert isinstance(kwargs.get("transport"), httpx.MockTransport), "No actual network"
        return original_client(**kwargs)

    def forbid(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("Audit must not execute programs or use live inference")

    monkeypatch.setattr(httpx, "Client", client)
    monkeypatch.setattr(httpx, "AsyncClient", forbid)
    monkeypatch.setattr(subprocess, "run", forbid)
    monkeypatch.setattr(subprocess, "Popen", forbid)
    return root


@dataclass
class Run:
    root: Path
    store: ArtifactStore
    report: JobReport


def _finish(root: Path, store: ArtifactStore, report: JobReport, pack: str, backend: str) -> Run:
    (root / "summary.json").write_bytes(
        json_bytes(
            {
                "mode": report.mode.value,
                "backend": backend,
                "pack": pack,
                "run_id": str(report.run_id),
                "exit_code": 0 if report.status == "GENERATED" else 1,
                "external_provider_fee_usd": report.cost_usd,
                "verification_status": "NOT_VERIFIED",
                "cli_result": {
                    "job_id": str(report.job_id),
                    "run_id": str(report.run_id),
                    "mode": report.mode.value,
                    "status": report.status,
                    "failure_code": report.failure_code,
                    "calls": len(report.calls),
                    "verification_status": "NOT_VERIFIED",
                    "report_path": str(store.path / "report.json"),
                },
            }
        )
    )
    return Run(root, store, report)


def fake_run(repository: Path, pack: Any = "dev_a", scenario: Any = "valid") -> Run:
    root = repository / "tmp" / (pack + "-" + uuid4().hex)
    fixture = prepare_fixture(root, pack, NOW, scenario=scenario)
    context = load_context(
        fixture.registry_root,
        fixture.run_id,
        fixture.bundle_sha256,
        now=NOW,
        incident_id=fixture.incident_id,
    )
    replies = [load_recorded_exchange(path).reply for path in fixture.exchange_paths]
    store = ArtifactStore(root / "jobs", fixture.run_id, uuid4())
    report = GenerationPipeline(FakeAdapter(replies), FIXTURE_MODEL, now=lambda: NOW).run(
        context, store
    )
    return _finish(root, store, report, pack, "fake")


def local_run(
    repository: Path,
    pack: Any = "dev_a",
    *,
    timeout: bool = False,
    planner_timeout_once: bool = False,
    test_author_timeout: bool = False,
    model: str = MODEL,
    model_digest: str = "c" * 64,
) -> Run:
    """A MockTransport produces a LIVE-shaped test ledger, never research results."""
    root = repository / "tmp" / (pack + "-" + uuid4().hex)
    origin = generate_local.prepare_evidence(root, pack, NOW)
    context = load_context(
        Path(origin["registry_root"]),
        UUID(origin["run_id"]),
        origin["bundle_sha256"],
        now=NOW,
    )
    spec = _spec(context, pack)
    output = _generated(spec)
    field = "pickup_time" if pack == "dev_a" else "table_number"
    for file in output.files:
        if file.path == "generated/validation.py":
            file.content_utf8 += f"\nSYNTHETIC_FIELD = '{field}'\n"
    answers = [
        spec.model_dump_json(),
        _plan(spec, pack).model_dump_json(),
        output.model_dump_json(),
    ]
    chat_attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal chat_attempts
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.16"})
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": model, "model": model, "digest": model_digest}]}
            )
        assert request.url.path == "/api/chat"
        chat_attempts += 1
        if (
            timeout
            or (planner_timeout_once and chat_attempts == 1)
            or (test_author_timeout and len(answers) == 2)
        ):
            raise httpx.ReadTimeout("synthetic timeout")
        return httpx.Response(
            200,
            json={
                "model": model,
                "done": True,
                "done_reason": "stop",
                "message": {"role": "assistant", "content": answers.pop(0)},
                "prompt_eval_count": 10,
                "eval_count": 20,
            },
        )

    adapter = OllamaAdapter(model, transport=httpx.MockTransport(handler))
    store = ArtifactStore(root / "jobs", context.run_id, uuid4())
    report = GenerationPipeline(adapter, model, now=lambda: NOW).run(context, store)
    return _finish(root, store, report, pack, "ollama_local")


def _compact_planner_data(context: FrozenContext, pack: str) -> dict[str, Any]:
    """Explicit hand-authored raw fixture, never actual model generation."""
    service = next(item for item in context.bundle.artifacts if item.kind == "service_spec")

    def ref(line: int) -> dict[str, str]:
        return {
            "artifact_id": str(service.artifact_id), "locator": f"lines:{line}-{line}",
            "quote": context.content["service.md"].splitlines()[line - 1],
        }

    required, excluded = (
        ("pickup_time", "table_number") if pack == "dev_a" else ("table_number", "pickup_time")
    )
    fields = {
        required: {"status": "required", "evidence_refs": [ref(3)], "max_length": None},
        excluded: {"status": "excluded", "evidence_refs": [ref(4)], "max_length": None},
        "allergy_memo": {
            "status": "optional" if pack == "dev_a" else "not_evidenced",
            "evidence_refs": [ref(4)] if pack == "dev_a" else [], "max_length": None,
        },
    }
    return {
        "fields": fields,
        "features": {
            name: {"supported": True, "evidence_refs": [ref(2)]}
            for name in ("catalog_view", "cart", "order_submit", "order_confirmation")
        },
        "constraints": {
            "min_total": {"value": 5000, "evidence_refs": [ref(3)]} if pack == "dev_a" else None,
            "max_quantity": {"value": 4, "evidence_refs": [ref(3)]} if pack == "dev_b" else None,
            "pickup_window": None,
        },
        "unknowns": [],
    }


def _compact_author_data(spec: RecoverySpec, plan: TestPlan) -> dict[str, Any]:
    """Hand-authored P12 input assertions with one isolated rejection per rule."""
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


def _calculated_author_fixture(raw: dict[str, Any], spec: RecoverySpec, catalog: CatalogSnapshot) -> dict[str, Any]:
    """Offline calculator facts for hand-authored tests, never a runtime response."""
    from apps.runner.spec_evaluation import evaluate_test_request

    prices = {p.product_id: p.price_krw for p in catalog.products}
    result = json.loads(json.dumps(raw))

    def wrap(case: dict[str, Any]) -> dict[str, Any]:
        request = TestRequest.model_validate_json(json.dumps(case["request"]))
        assert len(request.items) == 1
        item = request.items[0]
        facts = evaluate_test_request(request, spec, catalog)
        return {"a_check": {
            "a_product_id": item.product_id,
            "b_quantity": item.quantity,
            "c_unit_price_krw": prices[item.product_id],
            "d_total_krw": facts.total_krw,
            "e_violated_rule_ids": sorted(facts.violated_rules),
        }, "b_case": case}

    result["valid_order"] = wrap(result["valid_order"])
    result["rule_rejections"] = {key: wrap(case) for key, case in result["rule_rejections"].items()}
    return result


def compact_local_run(
    repository: Path, pack: Any = "dev_a", *, invalid_raw: str | None = None,
    prompt_version: str | None = None,
    bad_author_once: bool = False,
) -> Run:
    """MockTransport-only compact ledger; these fixtures are not research results."""
    from apps.control_plane.generation.compact import PROFILE, make_request, parse_output
    from apps.control_plane.generation.prompts import build_request

    root = repository / "tmp" / (pack + "-compact-" + uuid4().hex)
    origin = generate_local.prepare_evidence(root, pack, NOW)
    context = load_context(
        Path(origin["registry_root"]), UUID(origin["run_id"]), origin["bundle_sha256"], now=NOW,
    )
    planner = _compact_planner_data(context, pack)
    base = build_request("planner", context, model=MODEL)
    request = (
        make_request(base, prompt_version=prompt_version)
        if prompt_version is not None else make_request(base)
    )
    spec = parse_output(json.dumps(planner), RecoverySpec, request)
    output = _generated(spec)
    for file in output.files:
        if file.path == "generated/validation.py":
            file.content_utf8 += f"\nSYNTHETIC_FIELD = '{spec.order_fields[0].name}'\n"
    plan = _plan(spec, pack)
    authored = (
        _compact_author_data(spec, plan)
        if request.prompt_version in {
            "phase4-v12-compact-tests", "phase4-v13-platform-abi", "phase4-v14-requirement-status",
            "phase4-v15-bounded-runtime", "phase4-v16-authored-contracts", "phase4-v17-public-scaffold",
            "phase4-v18-item-abi", "phase4-v19-thinking-evidence", "phase4-v20-bounded-evidence", "phase4-v21-public-feedback", "phase4-v22-single-item-tests", "phase4-v23-calculated-tests",
        }
        else plan.model_dump(mode="json")
    )
    generated: dict[str, Any] = {
        "files": {file.path: file.content_utf8 for file in output.files},
        "implemented_requirement_ids": output.implemented_requirement_ids,
        "unresolved_requirement_ids": [],
    }
    if request.prompt_version in {
        "phase4-v14-requirement-status", "phase4-v15-bounded-runtime",
        "phase4-v16-authored-contracts", "phase4-v17-public-scaffold",
        "phase4-v18-item-abi", "phase4-v19-thinking-evidence", "phase4-v20-bounded-evidence", "phase4-v21-public-feedback", "phase4-v22-single-item-tests", "phase4-v23-calculated-tests",
    }:
        generated = {
            "files": {file.path: file.content_utf8 for file in output.files},
            "requirement_status": {
                name: "implemented" for name in output.implemented_requirement_ids
            },
        }
    if request.prompt_version in {"phase4-v17-public-scaffold", "phase4-v18-item-abi", "phase4-v19-thinking-evidence", "phase4-v20-bounded-evidence", "phase4-v21-public-feedback", "phase4-v22-single-item-tests", "phase4-v23-calculated-tests"}:
        from apps.control_plane.generation.public_framework import SCAFFOLD_FILES

        generated["files"].update(SCAFFOLD_FILES)
    plain_authored = json.loads(json.dumps(authored))
    if request.prompt_version == "phase4-v23-calculated-tests":
        authored = _calculated_author_fixture(authored, spec, context.catalog)
    answers = [
        json.dumps(planner, ensure_ascii=False, indent=1),
        json.dumps(authored, ensure_ascii=False, indent=1),
        json.dumps(generated, ensure_ascii=False, indent=1),
    ]
    if bad_author_once:
        assert request.prompt_version in {"phase4-v21-public-feedback", "phase4-v22-single-item-tests", "phase4-v23-calculated-tests"}
        incorrect = json.loads(json.dumps(plain_authored))
        minimum = next(rule.rule_id for rule in spec.business_rules if rule.kind == "min_total")
        incorrect["rule_rejections"][minimum]["request"]["items"] = (
            [{"product_id": "rice", "quantity": 1}, {"product_id": "tea", "quantity": 1}]
            if request.prompt_version == "phase4-v21-public-feedback"
            else [{"product_id": "rice", "quantity": 1}]
        )
        if request.prompt_version == "phase4-v23-calculated-tests":
            incorrect = _calculated_author_fixture(incorrect, spec, context.catalog)
        answers.insert(1, json.dumps(incorrect))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.16"})
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": MODEL, "digest": "c" * 64}]})
        assert request.url.path == "/api/chat"
        return httpx.Response(200, json={
            "model": MODEL, "done": True, "done_reason": "stop",
            "message": {"role": "assistant", "content": invalid_raw or answers.pop(0)},
            "prompt_eval_count": 10, "eval_count": 20,
        })

    adapter = OllamaAdapter(MODEL, transport=httpx.MockTransport(handler))
    store = ArtifactStore(root / "jobs", context.run_id, uuid4())
    pipeline = GenerationPipeline(adapter, MODEL, profile=PROFILE, now=lambda: NOW,
        compact_prompt_version=prompt_version)
    report = pipeline.run(context, store)
    return _finish(root, store, report, pack, "ollama_local")


def _compact_exchange(run: Run, index: int) -> RecordedExchange:
    return load_recorded_exchange(run.store.path / "exchanges" / f"{index:02d}.json")


def test_p17_explicit_mock_transport_profile_and_framework_bytes_are_auditable(repository: Path) -> None:
    run = compact_local_run(repository, prompt_version="phase4-v17-public-scaffold")
    assert run.report.status == "GENERATED" and len(run.report.calls) == 3
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is True, first_job(result).get("audit_error")
    assert result["generated_code_executed"] is False


def test_p21_public_feedback_retry_is_reconstructible_and_cannot_reach_generator(repository: Path) -> None:
    run = compact_local_run(repository, prompt_version="phase4-v21-public-feedback", bad_author_once=True)
    assert run.report.status == "GENERATED"
    assert [call.role for call in run.report.calls] == ["planner", "test_author", "test_author", "generator"]
    failed, retried, generator = [_compact_exchange(run, index) for index in (2, 3, 4)]
    facts = json.loads(retried.request.input_json)["public_consistency_feedback"]
    assert len(facts) == 1 and facts[0]["observed_total_krw"] == 6500
    assert facts[0]["actual_violated_rule_ids"] == []
    assert "public_consistency_feedback" not in json.loads(generator.request.input_json)
    assert failed.reply.content_utf8 != retried.reply.content_utf8
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is True, first_job(result).get("audit_error")
    altered = json.loads(retried.request.input_json)
    altered["public_consistency_feedback"][0]["observed_total_krw"] = 1
    retried.request.input_json = json.dumps(altered)
    retried.record.prompt_sha256 = retried.request.request_sha256
    overwrite(run.store.path / "exchanges/03.json", retried.model_dump(mode="json"))
    mutated = audit.audit_runs([run.root])
    assert mutated["audit_integrity_passed"] is False


@pytest.mark.parametrize("version", ["phase4-v22-single-item-tests", "phase4-v23-calculated-tests"])
def test_calculated_profiles_preserve_public_feedback_and_audit_reconstruction(repository: Path, version: str) -> None:
    run = compact_local_run(repository, prompt_version=version, bad_author_once=True)
    assert run.report.status == "GENERATED"
    assert [call.role for call in run.report.calls] == ["planner", "test_author", "test_author", "generator"]
    retried, generator = [_compact_exchange(run, index) for index in (3, 4)]
    facts = json.loads(retried.request.input_json)["public_consistency_feedback"]
    assert len(facts) == 1 and facts[0]["observed_total_krw"] == 5000
    assert facts[0]["actual_violated_rule_ids"] == []
    assert "public_consistency_feedback" not in json.loads(generator.request.input_json)
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is True, first_job(result).get("audit_error")
    assert result["generated_code_executed"] is False
    altered = json.loads(retried.request.input_json)
    altered["public_consistency_feedback"][0]["observed_total_krw"] = 1
    retried.request.input_json = json.dumps(altered)
    retried.record.prompt_sha256 = retried.request.request_sha256
    overwrite(run.store.path / "exchanges/03.json", retried.model_dump(mode="json"))
    assert audit.audit_runs([run.root])["audit_integrity_passed"] is False


def _snapshot(run: Run) -> dict[str, bytes]:
    return {
        str(path.relative_to(run.root)): path.read_bytes()
        for path in run.root.rglob("*") if path.is_file()
    }


def first_job(result: dict[str, Any]) -> dict[str, Any]:
    value = result["runs"][0]["jobs"][0]
    assert isinstance(value, dict)
    return value


def overwrite(path: Path, value: object) -> None:
    path.write_bytes(json_bytes(value))


def test_rejected_local_attempt_is_preserved_with_unknown_tokens_and_no_candidate(
    repository: Path,
) -> None:
    run = local_run(repository, timeout=True)
    before = {
        str(path.relative_to(run.root)): path.read_bytes()
        for path in run.root.rglob("*")
        if path.is_file()
    }
    result = audit.audit_runs([run.root])
    job = first_job(result)
    assert result["audit_integrity_passed"] is True
    assert result["observed_job_status_counts"] == {"REJECTED": 1}
    assert result["valid_fresh_live_jobs"] == 1 and result["ab_source_generation_observed"] is False
    assert job["failure_code"] == "OLLAMA_TIMEOUT" and job["status"] == "REJECTED"
    assert job["per_role"]["planner"]["calls"] == 2
    assert job["per_role"]["planner"]["input_tokens"] is None
    assert job["external_provider_fee_usd"] == 0
    assert job["verification_status"] == "NOT_VERIFIED"
    after = {
        str(path.relative_to(run.root)): path.read_bytes()
        for path in run.root.rglob("*")
        if path.is_file()
    }
    assert before == after and result["generated_code_executed"] is False


def test_zero_call_live_configuration_is_not_counted_as_an_inference_attempt(
    repository: Path,
) -> None:
    root = repository / "tmp" / ("not-started-" + uuid4().hex)
    origin = generate_local.prepare_evidence(root, "dev_a", NOW)
    store = ArtifactStore(root / "jobs", UUID(origin["run_id"]), uuid4())
    report = JobReport(
        job_id=store.job_id,
        run_id=store.run_id,
        mode=Mode.LIVE,
        status="REJECTED",
        failure_code="REQUEST_BUDGET_EXHAUSTED",
        started_at=NOW,
        deadline_at=NOW + timedelta(seconds=600),
        finished_at=NOW,
        evidence_bundle_sha256=origin["bundle_sha256"],
        spec_sha256=None,
        test_plan_sha256=None,
        candidate_id=None,
        candidate_sha256=None,
        calls=[],
        replay_sources=[],
        cost_usd=0,
    )
    store.write_json("report.json", report)
    _finish(root, store, report, "dev_a", "ollama_local")
    result = audit.audit_runs([root])
    assert result["audit_integrity_passed"]
    assert first_job(result)["fresh_inference"] is False
    assert result["valid_fresh_live_jobs"] == 0
    extra = store.path / "exchanges"
    extra.mkdir()
    (extra / "01.json").write_bytes(b"{}")
    assert first_job(audit.audit_runs([root]))["audit_error"] == "EXCHANGE_SET_MISMATCH"


def test_fake_ab_source_differences_are_not_fresh_model_generation(repository: Path) -> None:
    left, right = fake_run(repository), fake_run(repository, "dev_b")
    result = audit.audit_runs([left.root, right.root])
    assert result["audit_integrity_passed"] is True
    assert result["observed_mode_counts"] == {"FAKE": 2} and result["valid_fresh_live_jobs"] == 0
    pair = result["ab_comparisons"][0]
    assert (
        pair["business_rules_differ"]
        and "generated/templates/checkout.html" in pair["changed_source_files"]
    )
    assert pair["both_fresh_live"] is False and result["ab_source_generation_observed"] is False


def test_simulated_live_ledger_ab_audit_is_source_only_and_retains_raw_hashes(
    repository: Path,
) -> None:
    left, right = local_run(repository), local_run(repository, "dev_b")
    result = audit.audit_runs([left.root, right.root])
    assert result["audit_integrity_passed"] and result["ab_source_generation_observed"]
    job = first_job(result)
    assert job["generator_test_isolation"] == "observed_input_only"
    assert job["input_policies"] == ["current_trusted_request"]
    assert (
        job["artifact_sha256"]["report.json"]
        == hashlib.sha256((left.store.path / "report.json").read_bytes()).hexdigest()
    )
    assert job["file_sha256"] and job["test_case_count"] == 2
    assert (
        result["verification_status"] == "NOT_VERIFIED"
        and result["generated_code_executed"] is False
    )


def test_recorded_local_source_keeps_provenance_but_counts_no_new_inference(
    repository: Path,
) -> None:
    original = local_run(repository)
    root = repository / "tmp" / ("replay-" + uuid4().hex)
    root.mkdir()
    shutil.copytree(original.root / "evidence-registry", root / "evidence-registry")
    origin = json.loads((original.root / "evidence-origin.json").read_bytes())
    origin["registry_root"] = str(root / "evidence-registry")
    overwrite(root / "evidence-origin.json", origin)
    context = load_context(
        Path(origin["registry_root"]), UUID(origin["run_id"]), origin["bundle_sha256"], now=NOW
    )
    exchanges = [
        load_recorded_exchange(original.store.path / "exchanges" / f"{index:02d}.json")
        for index in range(1, len(original.report.calls) + 1)
    ]
    store = ArtifactStore(root / "jobs", context.run_id, uuid4())
    report = GenerationPipeline(RecordedAdapter(exchanges), MODEL, now=lambda: NOW).run(
        context, store
    )
    replay = _finish(root, store, report, "dev_a", "recorded")
    result = audit.audit_runs([replay.root])
    job = first_job(result)
    assert result["audit_integrity_passed"] and job["status"] == "GENERATED"
    assert result["observed_mode_counts"] == {"RECORDED": 1}
    assert result["valid_fresh_live_jobs"] == 0 and job["fresh_inference"] is False
    assert job["model_digests"] == ["c" * 64]
    assert job["per_role"]["generator"]["input_tokens"] == 0
    assert job["external_provider_fee_usd"] is None


@pytest.mark.parametrize("change", ["model", "digest"])
def test_different_generation_protocol_is_descriptive_and_cannot_pass_ab_gate(
    repository: Path, change: str
) -> None:
    left = local_run(repository)
    right = local_run(
        repository,
        "dev_b",
        model="synthetic-audit:other" if change == "model" else MODEL,
        model_digest="f" * 64 if change == "digest" else "c" * 64,
    )
    result = audit.audit_runs([left.root, right.root])
    assert result["audit_integrity_passed"] is True
    pair = result["ab_comparisons"][0]
    assert pair["business_rules_differ"] and pair["validation_ast_differs"]
    assert pair["same_generation_protocol"] is False
    assert pair["comparison_scope"] == "descriptive_only"
    assert result["ab_source_generation_observed"] is False


def _historical_frame(exchange: RecordedExchange, version: str) -> None:
    """Restore a historical request shape, not merely its version label."""
    payload = json.loads(exchange.request.input_json)
    if version not in audit.FIELD_POLICY_PROMPT_VERSIONS:
        payload.pop("field_policy", None)
        payload.pop("coverage_targets", None)
    if version != audit.GROUNDED_REFS_PROMPT_VERSION:
        payload.pop("field_evidence_candidates", None)
    if version in audit.RAW_EVIDENCE_PROMPT_VERSIONS:
        for artifact in payload.get("untrusted_evidence", []):
            artifact.pop("numbered_lines", None)
    exchange.request.input_json = json.dumps(payload)
    exchange.request.prompt_version = version
    exchange.record.prompt_version = version
    exchange.record.prompt_sha256 = exchange.request.request_sha256


def _replace_settings_profiles(
    run: Run, policies: list[tuple[int, bool, bool]], legacy_version: str | None = None
) -> None:
    report = run.report.model_copy(deep=True)
    provenance = []
    for index, (context, gpu, truncation) in enumerate(policies, 1):
        path = run.store.path / "exchanges" / f"{index:02d}.json"
        exchange = load_recorded_exchange(path)
        request = exchange.request
        if legacy_version is not None:
            _historical_frame(exchange, legacy_version)
            report.calls[index - 1] = exchange.record
        options = {
            "temperature": 0,
            "seed": 42,
            "num_ctx": context,
            "num_predict": min(request.max_output_tokens, 6000),
        }
        if gpu:
            options.update(num_gpu=99, num_batch=128)
        settings = {
            "model": request.model,
            "stream": False,
            "think": False,
            "format": request.response_schema,
            "keep_alive": "5m",
            "options": options,
        }
        if truncation:
            settings.update(truncate=False, shift=False)
        item = exchange.reply.inference_provenance
        assert item is not None
        item.settings_sha256 = digest(json_bytes(settings))
        if item not in provenance:
            provenance.append(item)
        overwrite(path, exchange.model_dump(mode="json"))
    report.inference_provenance = provenance
    overwrite(run.store.path / "report.json", report.model_dump(mode="json"))


def test_swapped_role_settings_do_not_share_a_generation_protocol(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    left, right = local_run(repository), local_run(repository, "dev_b")
    original = audit._audit_job

    def profile_summary(*args: Any, **kwargs: Any) -> dict[str, Any]:
        value = original(*args, **kwargs)
        assert value["audit_valid"]
        profiles = value["generation_protocol"]["role_profiles"]
        labels = ["initial-16384", "gpu-8192"]
        if args[0] == right.root:
            labels.reverse()
        for role, label in zip(("planner", "test_author"), labels, strict=True):
            profiles[role][0]["settings_policy"] = label
        value["settings_policies"] = sorted(
            {"initial-16384", "gpu-8192", ORDERED_TRANSPORT_POLICY}
        )
        value["generation_protocol"]["settings_policies"] = value["settings_policies"]
        return value

    # Test the comparison boundary independently of the stricter v6 transport,
    # which rejects fabricated legacy settings before producing a valid summary.
    monkeypatch.setattr(audit, "_audit_job", profile_summary)
    result = audit.audit_runs([left.root, right.root])
    assert result["audit_integrity_passed"] is True
    jobs = [run["jobs"][0] for run in result["runs"]]
    assert jobs[0]["settings_policies"] == jobs[1]["settings_policies"]
    pair = result["ab_comparisons"][0]
    assert pair["same_generation_protocol"] is False
    assert pair["comparison_scope"] == "descriptive_only"
    assert result["ab_source_generation_observed"] is False


def test_every_retry_attempt_remains_in_its_role_profile(repository: Path) -> None:
    run = local_run(repository, planner_timeout_once=True)
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is True
    job = first_job(result)
    profiles = job["generation_protocol"]["role_profiles"]
    assert [call["role"] for call in job["calls"]] == [
        "planner",
        "planner",
        "test_author",
        "generator",
    ]
    assert len(profiles["planner"]) == 2
    assert profiles["planner"][0] == profiles["planner"][1]
    assert len(profiles["test_author"]) == len(profiles["generator"]) == 1
    assert audit._complete_local_protocol(job["generation_protocol"]) is True


def test_identical_settings_with_different_retry_counts_share_a_protocol(repository: Path) -> None:
    left = local_run(repository)
    right = local_run(repository, "dev_b", planner_timeout_once=True)
    result = audit.audit_runs([left.root, right.root])
    assert result["audit_integrity_passed"] is True
    left_profiles = result["runs"][0]["jobs"][0]["generation_protocol"]["role_profiles"]
    right_profiles = result["runs"][1]["jobs"][0]["generation_protocol"]["role_profiles"]
    assert len(left_profiles["planner"]) == 1 and len(right_profiles["planner"]) == 2
    assert (
        left_profiles["planner"][0] == right_profiles["planner"][0] == right_profiles["planner"][1]
    )
    pair = result["ab_comparisons"][0]
    assert pair["same_generation_protocol"] is True
    assert pair["comparison_scope"] == "same_local_generation_protocol"


def test_current_numbered_evidence_is_audited_and_cannot_be_modified(repository: Path) -> None:
    run = local_run(repository)
    assert audit.audit_runs([run.root])["audit_integrity_passed"] is True
    path = run.store.path / "exchanges/01.json"
    exchange = load_recorded_exchange(path)
    payload = json.loads(exchange.request.input_json)
    evidence = payload["untrusted_evidence"]
    assert any("numbered_lines" in artifact for artifact in evidence)
    artifact = next(artifact for artifact in evidence if artifact.get("numbered_lines"))
    artifact["numbered_lines"][0]["text"] = "SYNTHETIC_ALTERED_LINE"
    exchange.request.input_json = json.dumps(payload)
    exchange.record.prompt_sha256 = exchange.request.request_sha256
    report = run.report.model_copy(deep=True)
    report.calls[0] = exchange.record
    overwrite(path, exchange.model_dump(mode="json"))
    overwrite(run.store.path / "report.json", report.model_dump(mode="json"))
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False
    assert first_job(result)["audit_error"] == "UNAPPROVED_REQUEST_POLICY"


def test_retry_with_distinct_settings_changes_the_protocol(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    left = local_run(repository)
    right = local_run(repository, "dev_b", planner_timeout_once=True)
    original = audit._audit_job

    def profile_summary(*args: Any, **kwargs: Any) -> dict[str, Any]:
        value = original(*args, **kwargs)
        assert value["audit_valid"]
        if args[0] == right.root:
            value["generation_protocol"]["role_profiles"]["planner"][0]["settings_policy"] = (
                "initial-16384"
            )
        return value

    monkeypatch.setattr(audit, "_audit_job", profile_summary)
    result = audit.audit_runs([left.root, right.root])
    assert result["audit_integrity_passed"] is True
    pair = result["ab_comparisons"][0]
    assert pair["same_generation_protocol"] is False
    assert pair["comparison_scope"] == "descriptive_only"
    assert result["ab_source_generation_observed"] is False


def test_v6_rejects_legacy_canonical_settings_even_with_valid_schema(repository: Path) -> None:
    run = local_run(repository, timeout=True)
    _replace_settings_profiles(
        run, [(8192, True, True), (8192, True, True)], legacy_version=ORDERED_PROMPT_VERSION
    )
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False
    assert first_job(result)["audit_error"] == "UNKNOWN_LOCAL_SETTINGS_POLICY"


def test_v5_numbered_failed_record_keeps_legacy_settings_policy(repository: Path) -> None:
    run = local_run(repository, timeout=True)
    _replace_settings_profiles(
        run, [(8192, True, True), (8192, True, True)], legacy_version="phase4-v5-typed-planner"
    )
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is True
    job = first_job(result)
    assert job["settings_policies"] == ["no-truncation-8192"]
    assert job["input_policies"] == ["historical_failed_request_structure_only"]
    assert job["status"] == "REJECTED" and result["ab_source_generation_observed"] is False


def _retag_history(run: Run, version: str) -> None:
    report = run.report.model_copy(deep=True)
    provenance = []
    for index in range(1, len(report.calls) + 1):
        path = run.store.path / "exchanges" / f"{index:02d}.json"
        exchange = load_recorded_exchange(path)
        _historical_frame(exchange, version)
        item = exchange.reply.inference_provenance
        assert item is not None
        encode = ordered_json_bytes if version == ORDERED_PROMPT_VERSION else json_bytes
        item.settings_sha256 = digest(encode(local_settings(exchange.request)))
        if item not in provenance:
            provenance.append(item)
        report.calls[index - 1] = exchange.record
        overwrite(path, exchange.model_dump(mode="json"))
    report.inference_provenance = provenance
    overwrite(run.store.path / "report.json", report.model_dump(mode="json"))


def _rebind_payload(run: Run, index: int, payload: dict[str, Any]) -> None:
    path = run.store.path / "exchanges" / f"{index:02d}.json"
    exchange = load_recorded_exchange(path)
    exchange.request.input_json = json.dumps(payload)
    exchange.record.prompt_sha256 = exchange.request.request_sha256
    report = JobReport.model_validate_json((run.store.path / "report.json").read_bytes())
    report.calls[index - 1] = exchange.record
    overwrite(path, exchange.model_dump(mode="json"))
    overwrite(run.store.path / "report.json", report.model_dump(mode="json"))


def test_v6_rejected_history_keeps_passed_planner_and_numbered_evidence(repository: Path) -> None:
    run = local_run(repository, test_author_timeout=True)
    assert run.report.status == "REJECTED" and run.report.spec_sha256 is not None
    assert run.report.test_plan_sha256 is None and run.report.candidate_id is None
    _retag_history(run, ORDERED_PROMPT_VERSION)
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is True
    job = first_job(result)
    assert [call["status"] for call in job["calls"]] == ["completed", "timeout", "timeout"]
    assert job["settings_policies"] == [ORDERED_TRANSPORT_POLICY]
    assert job["input_policies"] == ["historical_failed_request_structure_only"]
    assert job["spec_sha256"] == run.report.spec_sha256 and job["status"] == "REJECTED"
    assert job["field_grounding_policy"] == "historical_lexical_only_not_current_eligibility"
    assert result["ab_source_generation_observed"] is False


@pytest.mark.parametrize(
    ("index", "key"),
    [(2, "field_policy"), (2, "coverage_targets"), (1, "field_evidence_candidates")],
)
def test_v6_frame_cannot_smuggle_newer_policy_keys(repository: Path, index: int, key: str) -> None:
    run = local_run(repository, test_author_timeout=True)
    _retag_history(run, ORDERED_PROMPT_VERSION)
    exchange = load_recorded_exchange(run.store.path / "exchanges" / f"{index:02d}.json")
    payload = json.loads(exchange.request.input_json)
    payload[key] = {}
    _rebind_payload(run, index, payload)
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False
    assert first_job(result)["audit_error"] == "UNAPPROVED_ROLE_INPUT"


@pytest.mark.parametrize(
    ("key", "error"),
    [
        ("field_policy", "FIELD_POLICY_INPUT_MISMATCH"),
        ("coverage_targets", "COVERAGE_TARGET_INPUT_MISMATCH"),
    ],
)
def test_historical_v8_metadata_is_bound_to_frozen_spec(
    repository: Path, key: str, error: str
) -> None:
    run = local_run(repository, test_author_timeout=True)
    _retag_history(run, "phase4-v8-action-contracts")
    assert audit.audit_runs([run.root])["audit_integrity_passed"] is True
    exchange = load_recorded_exchange(run.store.path / "exchanges/02.json")
    payload = json.loads(exchange.request.input_json)
    payload[key] = {}
    _rebind_payload(run, 2, payload)
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False
    assert first_job(result)["audit_error"] == error


def test_unknown_historical_version_is_not_an_input_policy(repository: Path) -> None:
    run = local_run(repository, test_author_timeout=True)
    _retag_history(run, "phase4-v99-unreviewed")
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False
    assert first_job(result)["audit_error"] == "UNSUPPORTED_PROMPT_POLICY"


@pytest.mark.parametrize("version", ["phase4-v7-compact-tests", "phase4-v8-action-contracts"])
def test_legacy_generated_source_cannot_gain_current_eligibility(
    repository: Path, version: str
) -> None:
    run = local_run(repository)
    _retag_history(run, version)
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False
    assert first_job(result)["audit_error"] == "UNSUPPORTED_PROMPT_POLICY"
    assert result["ab_source_generation_observed"] is False


def test_historical_v9_candidates_are_exact_frozen_source_data(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = local_run(repository, test_author_timeout=True)
    assert PROMPT_VERSION == audit.GROUNDED_REFS_PROMPT_VERSION
    monkeypatch.setattr(audit, "PROMPT_VERSION", "phase4-v10-test-current")
    assert audit.audit_runs([run.root])["audit_integrity_passed"] is True
    exchange = load_recorded_exchange(run.store.path / "exchanges/01.json")
    payload = json.loads(exchange.request.input_json)
    payload["field_evidence_candidates"]["pickup_time"][0]["quote"] = "SYNTHETIC_FORGED_QUOTE"
    _rebind_payload(run, 1, payload)
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False
    assert first_job(result)["audit_error"] == "FIELD_EVIDENCE_CANDIDATE_INPUT_MISMATCH"


def test_current_source_audit_cannot_fall_back_to_legacy_grounding(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = local_run(repository)

    def reject(_spec: Any, _context: Any) -> None:
        raise GenerationError("FIELD_EVIDENCE_MISMATCH")

    def forbidden(_spec: Any, _context: Any) -> None:
        raise AssertionError("Current eligibility must never use historical lexical-only checks")

    monkeypatch.setattr(audit, "validate_spec", reject)
    monkeypatch.setattr(audit, "_validate_spec_lexical", forbidden)
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False
    assert first_job(result)["audit_error"] == "FIELD_EVIDENCE_MISMATCH"
    assert result["ab_source_generation_observed"] is False


@pytest.mark.parametrize("role", ["planner", "test_author", "generator"])
def test_all_three_roles_are_required_for_a_comparable_protocol(
    repository: Path,
    role: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    left, right = local_run(repository), local_run(repository, "dev_b")
    original = audit._audit_job

    def omit_profile(*args: Any, **kwargs: Any) -> dict[str, Any]:
        result = original(*args, **kwargs)
        assert result["audit_valid"]
        # Exercise the aggregation boundary even if a future audit producer
        # accidentally publishes an otherwise valid but incomplete profile.
        result["generation_protocol"]["role_profiles"].pop(role)
        return result

    monkeypatch.setattr(audit, "_audit_job", omit_profile)
    result = audit.audit_runs([left.root, right.root])
    assert result["audit_integrity_passed"] is True
    pair = result["ab_comparisons"][0]
    assert pair["same_generation_protocol"] is True
    assert pair["comparison_scope"] == "descriptive_only"
    assert result["ab_source_generation_observed"] is False


def test_fatal_failure_cannot_be_followed_by_a_later_success(repository: Path) -> None:
    run = fake_run(repository)
    first = load_recorded_exchange(run.store.path / "exchanges/01.json")
    inserted = first.model_copy(deep=True)
    inserted.record.call_id = uuid4()
    inserted.record.status = "error"
    inserted.record.error_code = "BLOCKING_UNKNOWN"
    exchanges = [inserted] + [
        load_recorded_exchange(run.store.path / "exchanges" / f"{index:02d}.json")
        for index in (1, 2, 3)
    ]
    report = run.report.model_copy(deep=True)
    report.calls = []
    for index, value in enumerate(exchanges, start=1):
        value.record.attempt = index
        report.calls.append(value.record)
        overwrite(run.store.path / "exchanges" / f"{index:02d}.json", value.model_dump(mode="json"))
    overwrite(run.store.path / "report.json", report.model_dump(mode="json"))
    _finish(run.root, run.store, report, "dev_a", "fake")
    result = audit.audit_runs([run.root])
    assert first_job(result)["audit_error"] == "CONTINUED_AFTER_FATAL"
    assert result["audit_integrity_passed"] is False


def test_readonly_existing_store_rehashes_candidate_without_creating_files(
    repository: Path,
) -> None:
    run = fake_run(repository)
    reader = ArtifactStore.open_existing(run.store.root, run.report.run_id, run.report.job_id)
    assert run.report.candidate_id is not None
    assert (
        reader.verify_candidate(run.report.candidate_id).candidate_sha256
        == run.report.candidate_sha256
    )


def test_missing_existing_store_never_creates_a_directory(repository: Path) -> None:
    target = repository / "tmp" / "missing"
    with pytest.raises(GenerationError):
        ArtifactStore.open_existing(target, uuid4(), uuid4())
    assert not target.exists()


def test_readonly_store_rejects_all_mutators_before_side_effects(repository: Path) -> None:
    run = fake_run(repository)
    reader = ArtifactStore.open_existing(run.store.root, run.report.run_id, run.report.job_id)
    plan = TestPlan.model_validate_json(
        (run.store.path / "tests_generated/test_plan.json").read_bytes()
    )
    assert run.report.candidate_id is not None
    output = GenerationOutput.model_validate_json(
        (run.store.path / "candidates" / str(run.report.candidate_id) / "output.json").read_bytes()
    )
    before = sorted(str(path) for path in run.root.rglob("*"))
    for operation in (
        lambda: reader.write_json("spec.json", {}),
        lambda: reader.freeze_test_plan(plan),
        lambda: reader.freeze_candidate(
            output, 1, run.report.spec_sha256 or "", "f" * 64, uuid4(), Mode.FAKE, NOW
        ),
    ):
        with pytest.raises(GenerationError, match="^ARTIFACT_READ_ONLY$"):
            operation()
    assert before == sorted(str(path) for path in run.root.rglob("*"))


def test_changed_candidate_is_rejected_by_reader_and_audit(repository: Path) -> None:
    run = fake_run(repository)
    assert run.report.candidate_id is not None
    file = run.store.path / "candidates" / str(run.report.candidate_id) / "generated/validation.py"
    file.write_text("# tampered", encoding="utf-8")
    reader = ArtifactStore.open_existing(run.store.root, run.report.run_id, run.report.job_id)
    with pytest.raises(GenerationError, match="CANDIDATE_HASH_MISMATCH"):
        reader.verify_candidate(run.report.candidate_id)
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False
    assert (
        first_job(result)["status"] == "GENERATED"
        and first_job(result)["audit_error"] == "CANDIDATE_HASH_MISMATCH"
    )


@pytest.mark.parametrize("mutation", ["record", "order", "request", "missing", "extra"])
def test_broken_exchange_bindings_are_visible_failures(repository: Path, mutation: str) -> None:
    run = fake_run(repository)
    path = run.store.path / "exchanges/01.json"
    value = json.loads(path.read_bytes())
    if mutation == "record":
        value["record"]["latency_ms"] += 1
        overwrite(path, value)
    elif mutation == "order":
        value["record"]["attempt"] = 2
        overwrite(path, value)
    elif mutation == "request":
        value["request"]["input_json"] = "{}"
        overwrite(path, value)
    elif mutation == "missing":
        path.unlink()
    else:
        (run.store.path / "exchanges/07.json").write_bytes(path.read_bytes())
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False
    assert first_job(result)["status"] == "GENERATED" and first_job(result).get("audit_error")


def test_duplicate_json_property_is_rejected_instead_of_last_value_wins(repository: Path) -> None:
    run = fake_run(repository)
    path = run.store.path / "report.json"
    path.write_bytes(
        path.read_bytes().replace(
            b'"status":"GENERATED"', b'"status":"REJECTED","status":"GENERATED"'
        )
    )
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False and first_job(result).get("audit_error")


@pytest.mark.parametrize("field", ["oracle_copy", "public_contract", "system_prompt"])
def test_generator_cannot_receive_hidden_tests_under_an_alternative_name(
    repository: Path, field: str
) -> None:
    run = fake_run(repository)
    path = run.store.path / "exchanges/03.json"
    exchange = load_recorded_exchange(path)
    payload = json.loads(exchange.request.input_json)
    # Short values evade naive canary-length scans; the approved request must match.
    if field == "oracle_copy":
        payload[field] = {"case_id": "x", "customer_alias": "y", "expected": 422}
        exchange.request.input_json = json.dumps(payload)
    elif field == "public_contract":
        payload[field]["hidden_oracle"] = {"case_id": "x", "expected": 422}
        exchange.request.input_json = json.dumps(payload)
    else:
        exchange.request.system_prompt += "\nPrivate expected result x=422."
    exchange.record.prompt_sha256 = exchange.request.request_sha256
    report = run.report.model_copy(deep=True)
    report.calls[2] = exchange.record
    overwrite(path, exchange.model_dump(mode="json"))
    overwrite(run.store.path / "report.json", report.model_dump(mode="json"))
    result = audit.audit_runs([run.root])
    assert first_job(result)["audit_error"] in {
        "UNAPPROVED_ROLE_INPUT",
        "UNAPPROVED_REQUEST_POLICY",
    }
    assert result["audit_integrity_passed"] is False


def test_unknown_settings_hash_fails_without_losing_rejected_job(repository: Path) -> None:
    run = local_run(repository, timeout=True)
    path = run.store.path / "exchanges/01.json"
    value = load_recorded_exchange(path)
    assert value.reply.inference_provenance is not None
    value.reply.inference_provenance.settings_sha256 = "f" * 64
    overwrite(path, value.model_dump(mode="json"))
    result = audit.audit_runs([run.root])
    assert result["observed_job_status_counts"] == {"REJECTED": 1}
    assert first_job(result)["audit_error"] == "UNKNOWN_LOCAL_SETTINGS_POLICY"


def test_run_directory_duplicates_and_missing_records_are_not_silently_skipped(
    repository: Path,
) -> None:
    run = fake_run(repository)
    result = audit.audit_runs([run.root, run.root, repository / "tmp" / "missing"])
    assert len(result["runs"]) == 3 and result["audit_integrity_passed"] is False
    assert result["runs"][1]["audit_error"] == "DUPLICATE_RUN_DIRECTORY"
    assert result["runs"][2].get("audit_error")
    assert result["observed_job_status_counts"] == {"GENERATED": 1}


def test_wrapper_timeout_without_a_child_report_remains_visible_as_failed_audit(
    repository: Path,
) -> None:
    root = repository / "tmp" / ("wrapper-timeout-" + uuid4().hex)
    origin = generate_local.prepare_evidence(root, "dev_a", NOW)
    overwrite(
        root / "summary.json",
        {
            "mode": "LIVE",
            "backend": "ollama_local",
            "pack": "dev_a",
            "run_id": origin["run_id"],
            "exit_code": 124,
            "process_failure": "LOCAL_JOB_PROCESS_TIMEOUT",
            "cli_error": "INVALID_CLI_OUTPUT",
            "verification_status": "NOT_VERIFIED",
        },
    )
    result = audit.audit_runs([root])
    entry = result["runs"][0]
    assert result["audit_integrity_passed"] is False
    assert entry["audit_error"] == "RUN_REPORT_MISSING"
    assert (
        entry["wrapper_exit_code"] == 124
        and entry["wrapper_process_failure"] == "LOCAL_JOB_PROCESS_TIMEOUT"
    )
    assert "summary.json" in entry["artifact_sha256"]
    assert result["valid_fresh_live_jobs"] == 0


def test_cli_output_is_exclusive_tmp_json_and_preserves_unverified_status(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = fake_run(repository)
    destination = repository / "tmp" / "audit.json"
    assert audit.main(["--run-dir", str(run.root), "--output", str(destination)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["verification_status"] == "NOT_VERIFIED" and destination.is_file()
    before = destination.read_bytes()
    assert audit.main(["--run-dir", str(run.root), "--output", str(destination)]) == 1
    capsys.readouterr()
    assert destination.read_bytes() == before
    assert (
        audit.main(["--run-dir", str(run.root), "--output", str(repository / "outside.json")]) == 1
    )
    assert json.loads(capsys.readouterr().out)["audit_error"] == "AUDIT_OUTPUT_NOT_ALLOWED"
    assert not (repository / "outside.json").exists()


@pytest.mark.parametrize("prompt_version", [
    "phase4-v10-compact-transport", "phase4-v11-exact-refs", "phase4-v12-compact-tests",
    "phase4-v13-platform-abi", "phase4-v14-requirement-status",
])
def test_compact_audit_binds_raw_responses_to_canonical_artifacts_without_execution(
    repository: Path, prompt_version: str,
) -> None:
    left = compact_local_run(repository, prompt_version=prompt_version)
    right = compact_local_run(repository, "dev_b", prompt_version=prompt_version)
    before = [_snapshot(run) for run in (left, right)]
    result = audit.audit_runs([left.root, right.root])
    assert result["audit_integrity_passed"] and result["ab_source_generation_observed"]
    assert result["generated_code_executed"] is False
    assert result["verification_status"] == "NOT_VERIFIED"
    assert before == [_snapshot(run) for run in (left, right)]
    for run, item in zip((left, right), result["runs"], strict=True):
        job = item["jobs"][0]
        assert job["generation_protocol"]["prompt_versions"] == [prompt_version]
        assert job["input_policies"] == ["current_trusted_request"]
        assert job["field_grounding_policy"] == "p0_field_identity_and_exclusion_v8"
        assert job["generator_test_isolation"] == "observed_input_only"
        planner = _compact_exchange(run, 1)
        generator = _compact_exchange(run, 3)
        assert planner.reply.content_utf8 is not None and generator.reply.content_utf8 is not None
        raw_spec = json.loads(planner.reply.content_utf8)
        assert "fields" in raw_spec and "run_id" not in raw_spec
        spec = RecoverySpec.model_validate_json((run.store.path / "spec.json").read_bytes())
        assert audit._decoded(planner, RecoverySpec) == spec
        assert contract_digest(spec) == job["spec_sha256"]
        assert run.report.candidate_id is not None
        output = GenerationOutput.model_validate_json((
            run.store.path / "candidates" / str(run.report.candidate_id) / "output.json"
        ).read_bytes())
        assert audit._decoded(generator, GenerationOutput) == output
        assert {file.path: file.content_utf8 for file in output.files} == json.loads(
            generator.reply.content_utf8
        )["files"]
        assert any("FAKE_SOURCE_MUST_NOT_EXECUTE" in file.content_utf8 for file in output.files)
        assert job["calls"][2]["exchange_sha256"] == generator.exchange_sha256


@pytest.mark.parametrize("mutation", ["prompt", "schema", "candidates", "oracle"])
def test_compact_request_policy_rebuilt_even_when_ledger_hashes_are_rebound(
    repository: Path, mutation: str,
) -> None:
    run = compact_local_run(repository)
    index = 3 if mutation == "oracle" else 1
    exchange = _compact_exchange(run, index)
    payload = json.loads(exchange.request.input_json)
    if mutation == "prompt":
        exchange.request.system_prompt += "\nSynthetic unapproved instruction."
    elif mutation == "schema":
        exchange.request.response_schema["additionalProperties"] = True
    elif mutation == "candidates":
        payload["field_evidence_candidates"]["pickup_time"][0]["quote"] = "SYNTHETIC_FORGED_QUOTE"
        exchange.request.input_json = json.dumps(payload)
    else:
        payload["public_contract"]["hidden_oracle"] = {"case_id": "x", "expected": 422}
        exchange.request.input_json = json.dumps(payload)
    exchange.record.prompt_sha256 = exchange.request.request_sha256
    report = run.report.model_copy(deep=True)
    report.calls[index - 1] = exchange.record
    overwrite(run.store.path / "exchanges" / f"{index:02d}.json", exchange.model_dump(mode="json"))
    overwrite(run.store.path / "report.json", report.model_dump(mode="json"))
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False
    assert first_job(result)["audit_error"] == "UNAPPROVED_REQUEST_POLICY"


@pytest.mark.parametrize("role", ["planner", "generator"])
def test_compact_raw_business_or_code_change_cannot_match_original_canonical_artifact(
    repository: Path, role: str,
) -> None:
    run = compact_local_run(repository)
    index = 1 if role == "planner" else 3
    exchange = _compact_exchange(run, index)
    raw = json.loads(exchange.reply.content_utf8 or "")
    if role == "planner":
        raw["constraints"]["min_total"]["value"] = 6000
    else:
        raw["files"]["generated/validation.py"] += "\n# Synthetic unapproved replacement.\n"
    exchange.reply.content_utf8 = json.dumps(raw)
    overwrite(run.store.path / "exchanges" / f"{index:02d}.json", exchange.model_dump(mode="json"))
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False
    assert first_job(result)["audit_error"] == (
        "SPEC_SOURCE_MISMATCH" if role == "planner" else "CANDIDATE_SOURCE_MISMATCH"
    )


def test_compact_candidate_disk_code_is_rehashed_against_preserved_raw_source(repository: Path) -> None:
    run = compact_local_run(repository)
    assert run.report.candidate_id is not None
    destination = run.store.path / "candidates" / str(run.report.candidate_id)
    (destination / "generated/validation.py").write_bytes(b"# synthetic disk-only tamper\n")
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False
    assert first_job(result)["audit_error"] == "CANDIDATE_HASH_MISMATCH"


@pytest.mark.parametrize("raw,error", [
    ('{"fields":{}}', "INVALID_OUTPUT_SCHEMA"),
])
def test_compact_failed_raw_attempts_are_retained_without_canonical_success(
    repository: Path, raw: str, error: str,
) -> None:
    run = compact_local_run(repository, invalid_raw=raw)
    assert run.report.status == "REJECTED" and run.report.failure_code == error
    assert len(run.report.calls) == 2 and run.report.spec_sha256 is None
    before = _snapshot(run)
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is True
    assert first_job(result)["status"] == "REJECTED"
    assert first_job(result)["failure_code"] == error
    assert result["ab_source_generation_observed"] is False
    assert before == _snapshot(run)
    for index in (1, 2):
        exchange = _compact_exchange(run, index)
        assert exchange.reply.content_utf8 == raw
        assert exchange.record.error_code == error
    assert not (run.store.path / "spec.json").exists()
    assert not (run.store.path / "candidates").exists()


@pytest.mark.parametrize("raw", ['{"fields":{},"fields":{}}', '{"fields":NaN}'])
def test_compact_audit_keeps_transport_json_failure_without_inventing_raw_content(
    repository: Path, raw: str,
) -> None:
    run = compact_local_run(repository, invalid_raw=raw)
    assert run.report.failure_code == "INVALID_OUTPUT_JSON"
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is True
    assert first_job(result)["failure_code"] == "INVALID_OUTPUT_JSON"
    assert result["ab_source_generation_observed"] is False
    for index in (1, 2):
        exchange = _compact_exchange(run, index)
        assert exchange.reply.content_utf8 is None
        assert exchange.record.status == "error"
        assert exchange.record.error_code == "INVALID_OUTPUT_JSON"


def test_compact_cannot_relabel_raw_outputs_as_current_canonical_protocol(repository: Path) -> None:
    run = compact_local_run(repository)
    _retag_history(run, PROMPT_VERSION)
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False
    assert first_job(result)["audit_error"] == "UNAPPROVED_REQUEST_POLICY"
    assert result["ab_source_generation_observed"] is False


@pytest.mark.parametrize("other_profile", [
    "canonical", "historical_p10", "historical_p11", "historical_p12", "historical_p13",
])
def test_different_profiles_are_distinct_generation_protocols(
    repository: Path, other_profile: str,
) -> None:
    left = (
        local_run(repository) if other_profile == "canonical"
        else compact_local_run(
            repository, prompt_version=(
                {
                    "historical_p10": "phase4-v10-compact-transport",
                    "historical_p11": "phase4-v11-exact-refs",
                    "historical_p12": "phase4-v12-compact-tests",
                    "historical_p13": "phase4-v13-platform-abi",
                }[other_profile]
            ),
        )
    )
    right = compact_local_run(repository, "dev_b")
    result = audit.audit_runs([left.root, right.root])
    assert result["audit_integrity_passed"] is True
    pair = result["ab_comparisons"][0]
    assert pair["business_rules_differ"] and pair["validation_ast_differs"]
    assert pair["same_generation_protocol"] is False
    assert pair["comparison_scope"] == "descriptive_only"
    assert result["ab_source_generation_observed"] is False


def test_current_compact_does_not_fall_back_to_historical_field_validation(
    repository: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = compact_local_run(repository)

    def reject(_spec: Any, _context: Any) -> None:
        raise GenerationError("FIELD_EVIDENCE_MISMATCH")

    def forbid(_spec: Any, _context: Any) -> None:
        raise AssertionError("Compact current eligibility must not use historical validation")

    monkeypatch.setattr(audit, "validate_spec", reject)
    monkeypatch.setattr(audit, "_validate_spec_lexical", forbid)
    result = audit.audit_runs([run.root])
    assert result["audit_integrity_passed"] is False
    assert first_job(result)["audit_error"] == "FIELD_EVIDENCE_MISMATCH"


@pytest.mark.parametrize("version", [
    "phase4-v10-compact-transport", "phase4-v11-exact-refs", "phase4-v12-compact-tests",
    "phase4-v13-platform-abi", "phase4-v14-requirement-status",
    "phase4-v15-bounded-runtime", "phase4-v16-authored-contracts", "phase4-v17-public-scaffold",
])
def test_compact_recorded_audit_keeps_raw_source_links_without_new_inference(
    repository: Path, version: str,
) -> None:
    from apps.control_plane.generation.compact import PROFILE

    original = compact_local_run(repository, prompt_version=version)
    root = repository / "tmp" / ("compact-replay-" + uuid4().hex)
    root.mkdir()
    shutil.copytree(original.root / "evidence-registry", root / "evidence-registry")
    origin = json.loads((original.root / "evidence-origin.json").read_bytes())
    origin["registry_root"] = str(root / "evidence-registry")
    overwrite(root / "evidence-origin.json", origin)
    context = load_context(
        Path(origin["registry_root"]), UUID(origin["run_id"]), origin["bundle_sha256"], now=NOW,
    )
    source = [_compact_exchange(original, index) for index in (1, 2, 3)]
    source_hashes = [exchange.exchange_sha256 for exchange in source]
    store = ArtifactStore(root / "jobs", context.run_id, uuid4())
    report = GenerationPipeline(
        RecordedAdapter(source), MODEL, profile=PROFILE, now=lambda: NOW,
    ).run(context, store)
    replay = _finish(root, store, report, "dev_a", "recorded")
    result = audit.audit_runs([replay.root])
    assert result["audit_integrity_passed"] is True
    assert result["valid_fresh_live_jobs"] == 0
    assert result["ab_source_generation_observed"] is False
    job = first_job(result)
    assert job["fresh_inference"] is False and job["status"] == "GENERATED"
    assert job["mode"] == "RECORDED" and job["external_provider_fee_usd"] is None
    assert report.replay_sources == source_hashes
    for index, source_exchange in enumerate(source, 1):
        exchange = _compact_exchange(replay, index)
        assert exchange.reply.content_utf8 == source_exchange.reply.content_utf8
        assert exchange.reply.source_exchange_sha256 == source_hashes[index - 1]
        assert job["per_role"][exchange.record.role]["input_tokens"] == 0
        assert job["per_role"][exchange.record.role]["output_tokens"] == 0
    report.replay_sources[0] = "f" * 64
    overwrite(store.path / "report.json", report.model_dump(mode="json"))
    changed = audit.audit_runs([replay.root])
    assert changed["audit_integrity_passed"] is False
    assert first_job(changed)["audit_error"] == "REPORT_PROVENANCE_MISMATCH"
