"""Read-only Phase4 source audit, including rejected jobs; never execute a candidate."""

from __future__ import annotations

import argparse
import ast
import json
import math
import re
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any, get_args
from uuid import UUID

from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apps.control_plane.generation.client import _json, _request_snapshot  # noqa: E402
from apps.control_plane.generation.compact import (  # noqa: E402
    SUPPORTED_PROMPT_VERSIONS as COMPACT_PROMPT_VERSIONS,
)
from apps.control_plane.generation.compact import (  # noqa: E402
    make_request as make_compact_request,
)
from apps.control_plane.generation.compact import (  # noqa: E402
    parse_output as parse_compact_output,
)
from apps.control_plane.generation.ollama import (  # noqa: E402
    ORDERED_PROMPT_VERSION,
    ORDERED_TRANSPORT_POLICY,
    local_settings,
    ordered_json_bytes,
)
from apps.control_plane.generation.pipeline import FATAL_ERRORS  # noqa: E402
from apps.control_plane.generation.prompts import (  # noqa: E402
    PROMPT_VERSION,
    _field_evidence_candidates,
    build_request,
)
from apps.control_plane.generation.storage import (  # noqa: E402
    MAX_EXCHANGE_BYTES,
    ArtifactStore,
    _directory_safe,
    _read_file,
    _write_file,
)
from apps.control_plane.generation.types import (  # noqa: E402
    LOCAL_VALIDATION_CODES,
    GenerationError,
    JobReport,
    RecordedExchange,
    RoleRequest,
    digest,
    json_bytes,
)
from apps.control_plane.generation.validation import (  # noqa: E402
    _validate_spec_lexical,
    load_context,
    parse_role_output,
    validate_generated,
    validate_spec,
)
from packages.contracts.common import Mode, contract_digest  # noqa: E402
from packages.contracts.models import (  # noqa: E402
    DynamicFieldName,
    GenerationOutput,
    RecoverySpec,
    TestPlan,
    validate_test_plan_against_spec,
)

MAX_RUNS = 20
ROLES = ("planner", "test_author", "generator")
GROUNDED_REFS_PROMPT_VERSION = "phase4-v9-grounded-refs"
RAW_EVIDENCE_PROMPT_VERSIONS = frozenset(
    {
        "phase4-v3",
        "phase4-v3-abi-free",
        "phase4-v4-public-errors",
    }
)
NUMBERED_EVIDENCE_PROMPT_VERSIONS = frozenset(
    {
        "phase4-v5-typed-planner",
        ORDERED_PROMPT_VERSION,
        "phase4-v7-compact-tests",
        "phase4-v8-action-contracts",
        GROUNDED_REFS_PROMPT_VERSION,
    }
) | COMPACT_PROMPT_VERSIONS
FIELD_POLICY_PROMPT_VERSIONS = frozenset(
    {
        "phase4-v8-action-contracts",
        GROUNDED_REFS_PROMPT_VERSION,
    }
) | COMPACT_PROMPT_VERSIONS
LEGACY_LEXICAL_PROMPT_VERSIONS = RAW_EVIDENCE_PROMPT_VERSIONS | frozenset(
    {
        "phase4-v5-typed-planner",
        ORDERED_PROMPT_VERSION,
        "phase4-v7-compact-tests",
    }
)


class AuditError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise AuditError(code)


def _object(path: Path, hashes: dict[str, str], key: str, limit: int = 1_048_576) -> dict[str, Any]:
    raw = _read_file(path, limit)
    value = _json(raw.decode("utf-8"))
    _require(isinstance(value, dict), "INVALID_AUDIT_JSON")
    hashes[key] = digest(raw)
    return value  # type: ignore[no-any-return]


def _model[T: BaseModel](
    path: Path, model: type[T], hashes: dict[str, str], key: str, limit: int = 1_048_576
) -> T:
    return model.model_validate_json(json_bytes(_object(path, hashes, key, limit)))


def _decoded[T: BaseModel](exchange: RecordedExchange, canonical: type[T]) -> T:
    text = exchange.reply.content_utf8 or ""
    if exchange.request.prompt_version in COMPACT_PROMPT_VERSIONS:
        return parse_compact_output(text, canonical, exchange.request)
    return parse_role_output(text, canonical)


def _settings_policy(request: RoleRequest, expected: str) -> str:
    # Closed historical policies, not a guessed match to today's changed defaults.
    if request.prompt_version in {
        "phase4-v15-bounded-runtime", "phase4-v16-authored-contracts"
        , "phase4-v17-public-scaffold", "phase4-v18-item-abi", "phase4-v19-thinking-evidence", "phase4-v20-bounded-evidence", "phase4-v21-public-feedback", "phase4-v22-single-item-tests", "phase4-v23-calculated-tests"
    }:
        _require(
            digest(json_bytes(local_settings(request))) == expected,
            "UNKNOWN_LOCAL_SETTINGS_POLICY",
        )
        if request.prompt_version in {"phase4-v18-item-abi", "phase4-v19-thinking-evidence", "phase4-v20-bounded-evidence", "phase4-v21-public-feedback", "phase4-v22-single-item-tests", "phase4-v23-calculated-tests"} and request.model == "qwen3.5:4b-q4_K_M":
            return "bounded-thinking-fullgpu-4b-8192-v19" if request.prompt_version == "phase4-v19-thinking-evidence" else "bounded-fullgpu-4b-8192-v18"
        return "bounded-gpu20-8192-v15"
    if request.prompt_version == ORDERED_PROMPT_VERSION:
        _require(
            digest(ordered_json_bytes(local_settings(request))) == expected,
            "UNKNOWN_LOCAL_SETTINGS_POLICY",
        )
        return ORDERED_TRANSPORT_POLICY
    common = {
        "model": request.model,
        "stream": False,
        "think": False,
        "format": request.response_schema,
        "keep_alive": "5m",
    }
    for name, context, gpu, truncation in (
        ("initial-16384", 16384, False, False),
        ("gpu-8192", 8192, True, False),
        ("no-truncation-8192", 8192, True, True),
    ):
        options = {
            "temperature": 0,
            "seed": 42,
            "num_ctx": context,
            "num_predict": min(request.max_output_tokens, 6000),
        }
        if gpu:
            options.update(num_gpu=99, num_batch=128)
        settings = {**common, "options": options}
        if truncation:
            settings.update(truncate=False, shift=False)
        if digest(json_bytes(settings)) == expected:
            return name
    raise AuditError("UNKNOWN_LOCAL_SETTINGS_POLICY")


def _strings(value: Any) -> set[str]:
    if isinstance(value, str):
        return {value}
    if isinstance(value, dict):
        return set().union(*(_strings(item) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(_strings(item) for item in value))
    return set()


def _business(spec: RecoverySpec) -> str:
    return digest(
        json_bytes(
            {
                "features": sorted(feature.feature_id for feature in spec.features),
                "fields": sorted(
                    (
                        field.model_dump(mode="json", exclude={"evidence_refs"})
                        for field in spec.order_fields
                    ),
                    key=lambda value: value["name"],
                ),
                "rules": sorted(
                    (
                        rule.model_dump(mode="json", include={"kind", "target_field", "parameters"})
                        for rule in spec.business_rules
                    ),
                    key=lambda value: json_bytes(value),
                ),
            }
        )
    )


def _exchange_binding(exchange: RecordedExchange, report: JobReport, index: int) -> None:
    request, reply, record = exchange.request, exchange.reply, exchange.record
    _request_snapshot(request)
    _require(record == report.calls[index - 1], "REPORT_EXCHANGE_MISMATCH")
    _require(record.attempt == index and record.mode == report.mode, "CALL_ORDER_MISMATCH")
    _require(request.run_id == record.run_id == report.run_id, "CALL_RUN_MISMATCH")
    _require(
        request.role == record.role and request.model == record.provider_model_requested,
        "CALL_MODEL_ROLE_MISMATCH",
    )
    _require(
        request.prompt_version == record.prompt_version
        and request.request_sha256 == record.prompt_sha256
        and request.input_artifact_hashes == record.input_artifact_hashes,
        "CALL_REQUEST_HASH_MISMATCH",
    )
    _require(
        reply.response_id == record.response_id
        and reply.reported_model == record.provider_model_reported
        and reply.input_tokens == record.input_tokens
        and reply.output_tokens == record.output_tokens
        and reply.cached_tokens == record.cached_tokens
        and reply.latency_ms == record.latency_ms,
        "CALL_REPLY_MISMATCH",
    )
    locally_rejected = (
        reply.status == "completed"
        and reply.error_code is None
        and record.status == "error"
        and record.error_code in (LOCAL_VALIDATION_CODES | FATAL_ERRORS | {"USAGE_UNKNOWN"})
    )
    _require(
        (reply.status == record.status and reply.error_code == record.error_code)
        or locally_rejected,
        "CALL_STATUS_MISMATCH",
    )
    _require(report.started_at <= exchange.recorded_at <= report.finished_at, "CALL_TIME_MISMATCH")
    _require(record.cost_usd is None or math.isfinite(record.cost_usd), "INVALID_RECORDED_COST")
    if report.mode == Mode.RECORDED:
        _require(
            reply.source_call_id is not None and reply.source_exchange_sha256 is not None,
            "MISSING_REPLAY_SOURCE",
        )
        _require(
            reply.input_tokens == reply.output_tokens == reply.cached_tokens == 0,
            "REPLAY_NEW_TOKEN_MISMATCH",
        )
    else:
        _require(
            reply.source_call_id is None and reply.source_exchange_sha256 is None,
            "FRESH_CALL_HAS_REPLAY_SOURCE",
        )
    if report.mode == Mode.LIVE and record.status == "completed":
        _require(
            reply.reported_model == request.model and reply.content_utf8 is not None,
            "LIVE_COMPLETION_MISMATCH",
        )


def _audit_job(
    run_dir: Path, job_dir: Path, origin: dict[str, Any], summary: dict[str, Any]
) -> dict[str, Any]:
    hashes: dict[str, str] = {}
    result: dict[str, Any] = {
        "job_directory": str(job_dir),
        "audit_valid": False,
        "verification_status": "NOT_VERIFIED",
        "artifact_sha256": hashes,
    }
    try:
        report = _model(job_dir / "report.json", JobReport, hashes, "report.json")
        result.update(
            job_id=str(report.job_id),
            run_id=str(report.run_id),
            mode=report.mode.value,
            status=report.status,
            failure_code=report.failure_code,
            fresh_inference=report.mode == Mode.LIVE and bool(report.calls),
            external_provider_fee_usd=report.cost_usd,
        )
        _require(report.cost_usd is None or math.isfinite(report.cost_usd), "INVALID_RECORDED_COST")
        _require(
            str(report.run_id) == origin["run_id"]
            and str(report.job_id) == job_dir.name
            and report.evidence_bundle_sha256 == origin["bundle_sha256"],
            "REPORT_ORIGIN_MISMATCH",
        )
        _require(
            report.started_at <= report.finished_at
            and 0 < (report.deadline_at - report.started_at).total_seconds() <= 600,
            "REPORT_DEADLINE_MISMATCH",
        )
        _require(
            report.status != "GENERATED"
            or (report.failure_code is None and report.finished_at <= report.deadline_at),
            "GENERATED_STATUS_MISMATCH",
        )
        _require(
            report.status != "REJECTED" or report.failure_code is not None,
            "REJECTED_STATUS_MISMATCH",
        )
        cli = summary.get("cli_result")
        _require(isinstance(cli, dict), "INVALID_RUN_SUMMARY")
        assert isinstance(cli, dict)
        _require(
            summary.get("mode") == cli.get("mode") == report.mode.value
            and summary.get("run_id") == str(report.run_id)
            and cli.get("job_id") == str(report.job_id)
            and cli.get("status") == report.status
            and cli.get("failure_code") == report.failure_code
            and type(cli.get("calls")) is int
            and cli["calls"] == len(report.calls),
            "SUMMARY_REPORT_MISMATCH",
        )
        _require(
            Path(cli["report_path"]).absolute() == job_dir / "report.json"
            and summary.get("verification_status")
            == cli.get("verification_status")
            == "NOT_VERIFIED"
            and summary.get("exit_code") == (0 if report.status == "GENERATED" else 1),
            "SUMMARY_REPORT_MISMATCH",
        )
        registry = run_dir / "evidence-registry"
        _require(
            Path(origin["registry_root"]).absolute() == registry, "EVIDENCE_REGISTRY_PATH_MISMATCH"
        )
        context = load_context(
            registry,
            report.run_id,
            report.evidence_bundle_sha256,
            now=report.started_at,
            incident_id=UUID(origin["incident_id"]),
        )
        _require(context.catalog.sha256 == origin["catalog_sha256"], "CATALOG_ORIGIN_MISMATCH")
        exchanges: list[RecordedExchange] = []
        expected_files = {f"{index:02d}.json" for index in range(1, len(report.calls) + 1)}
        if report.calls or (job_dir / "exchanges").exists() or (job_dir / "exchanges").is_symlink():
            exchange_dir = _directory_safe(job_dir / "exchanges")
            _require(
                {path.name for path in exchange_dir.iterdir()} == expected_files,
                "EXCHANGE_SET_MISMATCH",
            )
        role_index, attempts = 0, Counter[str]()
        successful: dict[str, RecordedExchange] = {}
        provenance, replay_sources = [], []
        model_digests: set[str] = set()
        policies: set[str] = set()
        input_policies: set[str] = set()
        role_profiles: dict[str, list[dict[str, Any]]] = {role: [] for role in ROLES}
        observed_calls: list[dict[str, Any]] = []
        for index in range(1, len(report.calls) + 1):
            exchange = _model(
                job_dir / "exchanges" / f"{index:02d}.json",
                RecordedExchange,
                hashes,
                f"exchanges/{index:02d}.json",
                MAX_EXCHANGE_BYTES,
            )
            exchanges.append(exchange)
            _exchange_binding(exchange, report, index)
            request, reply, record = exchange.request, exchange.reply, exchange.record
            _require(
                index == len(report.calls) or record.error_code not in FATAL_ERRORS,
                "CONTINUED_AFTER_FATAL",
            )
            current = ROLES.index(record.role)
            _require(
                current in {role_index, role_index + 1}
                and (current == role_index or ROLES[role_index] in successful),
                "ROLE_SEQUENCE_MISMATCH",
            )
            _require(index != 1 or current == 0, "ROLE_SEQUENCE_MISMATCH")
            role_index = current
            attempts[record.role] += 1
            _require(
                attempts[record.role] <= 2 and record.role not in successful,
                "ROLE_ATTEMPTS_MISMATCH",
            )
            payload = _json(request.input_json)
            _require(
                isinstance(payload, dict) and payload.get("run_id") == str(report.run_id),
                "ROLE_INPUT_BINDING_MISMATCH",
            )
            _require(
                request.prompt_version in {PROMPT_VERSION} | COMPACT_PROMPT_VERSIONS
                or request.prompt_version
                in RAW_EVIDENCE_PROMPT_VERSIONS | NUMBERED_EVIDENCE_PROMPT_VERSIONS,
                "UNSUPPORTED_PROMPT_POLICY",
            )
            prior = exchanges[-2].record if len(exchanges) > 1 else None
            expected_feedback = (
                prior.error_code if prior is not None and prior.role == record.role else None
            )
            _require(payload.get("feedback_code") == expected_feedback, "RETRY_FEEDBACK_MISMATCH")
            _require(
                prior is None or prior.role != record.role or prior.error_code not in FATAL_ERRORS,
                "RETRIED_FATAL_FAILURE",
            )
            _require(
                payload.get("catalog") == context.catalog.model_dump(mode="json"),
                "ROLE_CATALOG_MISMATCH",
            )
            allowed_keys = {"run_id", "catalog", "feedback_code"} | (
                {"evidence_bundle", "untrusted_evidence"}
                if record.role == "planner"
                else {"recovery_spec", "recovery_spec_sha256", "public_contract"}
            )
            if request.prompt_version in {"phase4-v17-public-scaffold", "phase4-v18-item-abi", "phase4-v19-thinking-evidence", "phase4-v20-bounded-evidence", "phase4-v21-public-feedback", "phase4-v22-single-item-tests", "phase4-v23-calculated-tests"} and record.role == "generator":
                allowed_keys.add("public_framework")
            if request.prompt_version in {"phase4-v21-public-feedback", "phase4-v22-single-item-tests", "phase4-v23-calculated-tests"} and record.role == "test_author":
                allowed_keys.update({"public_consistency_feedback", "public_catalog_prices_krw"})
            if (
                request.prompt_version in FIELD_POLICY_PROMPT_VERSIONS
                and record.role != "planner"
            ):
                allowed_keys.add("field_policy")
                if record.role == "test_author":
                    allowed_keys.add("coverage_targets")
            if (
                request.prompt_version in {GROUNDED_REFS_PROMPT_VERSION} | COMPACT_PROMPT_VERSIONS
                and record.role == "planner"
            ):
                allowed_keys.add("field_evidence_candidates")
            _require(set(payload) == allowed_keys, "UNAPPROVED_ROLE_INPUT")
            approved_evidence: Any = None
            if request.prompt_version in {PROMPT_VERSION} | COMPACT_PROMPT_VERSIONS:
                supplied_spec = (
                    None
                    if record.role == "planner"
                    else RecoverySpec.model_validate_json(json_bytes(payload["recovery_spec"]))
                )
                rebuilt = build_request(
                    request.role, context, supplied_spec, expected_feedback, model=request.model
                )
                if request.prompt_version in COMPACT_PROMPT_VERSIONS:
                    if request.prompt_version in {"phase4-v21-public-feedback", "phase4-v22-single-item-tests", "phase4-v23-calculated-tests"} and record.role == "test_author":
                        from apps.control_plane.generation.compact import (
                            feedback_from_author_output,
                        )

                        public_feedback = []
                        if prior is not None and prior.role == "test_author" and prior.error_code == "AUTHORED_CONTRACT_INCONSISTENT":
                            previous = exchanges[-2]
                            public_feedback = feedback_from_author_output(previous.reply.content_utf8 or "", previous.request)
                        rebuilt = make_compact_request(rebuilt, prompt_version=request.prompt_version,
                            public_feedback=public_feedback)
                    else:
                        rebuilt = make_compact_request(rebuilt, prompt_version=request.prompt_version)
                _require(
                    rebuilt.request_sha256 == request.request_sha256, "UNAPPROVED_REQUEST_POLICY"
                )
                if record.role == "planner":
                    approved_evidence = _json(rebuilt.input_json)["untrusted_evidence"]
                input_policies.add("current_trusted_request")
            else:
                _require(report.status == "REJECTED", "UNSUPPORTED_PROMPT_POLICY")
                input_policies.add("historical_failed_request_structure_only")
            if record.role == "planner":
                _require(
                    request.input_artifact_hashes
                    == [report.evidence_bundle_sha256, context.catalog.sha256]
                    and payload.get("evidence_bundle") == context.bundle.model_dump(mode="json"),
                    "PLANNER_EVIDENCE_MISMATCH",
                )
                supplied = payload.get("untrusted_evidence")
                _require(
                    isinstance(supplied, list) and len(supplied) == len(context.bundle.artifacts),
                    "PLANNER_EVIDENCE_MISMATCH",
                )
                historical_evidence = [
                    {
                        "artifact_id": str(a.artifact_id),
                        "path": a.relative_path,
                        "content": context.content[a.relative_path],
                        **(
                            {
                                "numbered_lines": [
                                    {"line": number, "text": line}
                                    for number, line in enumerate(
                                        context.content[a.relative_path].splitlines(), 1
                                    )
                                ]
                            }
                            if request.prompt_version in NUMBERED_EVIDENCE_PROMPT_VERSIONS
                            and a.media_type != "image/png"
                            else {}
                        ),
                    }
                    for a in context.bundle.artifacts
                ]
                _require(
                    supplied
                    == (
                        approved_evidence
                        if request.prompt_version in {PROMPT_VERSION} | COMPACT_PROMPT_VERSIONS
                        else historical_evidence
                    ),
                    "PLANNER_EVIDENCE_MISMATCH",
                )
                if request.prompt_version in {GROUNDED_REFS_PROMPT_VERSION} | COMPACT_PROMPT_VERSIONS:
                    _require(
                        payload.get("field_evidence_candidates")
                        == _field_evidence_candidates(context),
                        "FIELD_EVIDENCE_CANDIDATE_INPUT_MISMATCH",
                    )
            else:
                _require(
                    report.spec_sha256 is not None
                    and request.input_artifact_hashes
                    == [report.spec_sha256, context.catalog.sha256]
                    and payload.get("recovery_spec_sha256") == report.spec_sha256,
                    "ROLE_SPEC_BINDING_MISMATCH",
                )
            observed_policy = None
            if reply.inference_provenance is not None:
                item = reply.inference_provenance
                _require(item.runtime_version == "0.40.16", "UNKNOWN_LOCAL_RUNTIME_POLICY")
                if item not in provenance:
                    provenance.append(item)
                model_digests.add(item.model_digest)
                observed_policy = _settings_policy(request, item.settings_sha256)
                policies.add(observed_policy)
                if report.mode == Mode.LIVE:
                    _require(
                        record.cost_usd == 0
                        and record.pricing_version == "local-provider-fee-zero-v1",
                        "LOCAL_FEE_MISMATCH",
                    )
            # Do not collapse settings into a global set: swapping planner and
            # author profiles changes the experiment despite identical sets.
            # Keep every attempt, including incomplete metadata after failures.
            role_profiles[record.role].append(
                {
                    "model_requested": request.model,
                    "model_digest": reply.inference_provenance.model_digest
                    if reply.inference_provenance is not None
                    else None,
                    "runtime_version": reply.inference_provenance.runtime_version
                    if reply.inference_provenance is not None
                    else None,
                    "prompt_version": request.prompt_version,
                    "settings_policy": observed_policy,
                }
            )
            if (
                report.mode == Mode.LIVE
                and summary.get("backend") == "ollama_local"
                and record.status == "completed"
            ):
                _require(reply.inference_provenance is not None, "MISSING_LOCAL_PROVENANCE")
            if reply.source_exchange_sha256 is not None:
                replay_sources.append(reply.source_exchange_sha256)
            if record.status == "completed":
                successful[record.role] = exchange
            observed_calls.append(
                {
                    "call_id": str(record.call_id),
                    "role": record.role,
                    "status": record.status,
                    "error_code": record.error_code,
                    "input_tokens": record.input_tokens,
                    "output_tokens": record.output_tokens,
                    "cached_tokens": record.cached_tokens,
                    "latency_ms": record.latency_ms,
                    "external_provider_fee_usd": record.cost_usd,
                    "request_sha256": request.request_sha256,
                    "exchange_sha256": exchange.exchange_sha256,
                }
            )
        result["calls"] = observed_calls
        metrics: dict[str, dict[str, Any]] = {}
        for role in ROLES:
            selected = [call for call in observed_calls if call["role"] == role]
            if selected:
                metrics[role] = {
                    "calls": len(selected),
                    "latency_ms": sum(call["latency_ms"] for call in selected),
                }
                for field in (
                    "input_tokens",
                    "output_tokens",
                    "cached_tokens",
                    "external_provider_fee_usd",
                ):
                    values = [call[field] for call in selected]
                    metrics[role][field] = (
                        None if any(value is None for value in values) else sum(values)
                    )
        result["per_role"] = metrics
        result["reported_job_wall_ms"] = int(
            (report.finished_at - report.started_at).total_seconds() * 1000
        )
        _require(
            len({record.call_id for record in report.calls}) == len(report.calls),
            "DUPLICATE_CALL_ID",
        )
        _require(
            len({record.provider_model_requested for record in report.calls}) <= 1
            and len(model_digests) <= 1,
            "MODEL_CHANGED_WITHIN_JOB",
        )
        _require(
            report.inference_provenance == provenance and report.replay_sources == replay_sources,
            "REPORT_PROVENANCE_MISMATCH",
        )
        if report.mode == Mode.LIVE and summary.get("backend") == "ollama_local":
            _require(
                report.cost_usd == 0 and origin.get("generated_response_fixture_used") is False,
                "LOCAL_ORIGIN_FEE_MISMATCH",
            )
            if (run_dir / "provenance.json").exists():
                fixture = _object(run_dir / "provenance.json", hashes, "fixture-provenance.json")
                _require(
                    fixture.get("generated_response_fixture_used") is not True,
                    "LIVE_USES_SYNTHETIC_RESPONSES",
                )
        spec = None
        if report.spec_sha256 is not None:
            spec = _model(job_dir / "spec.json", RecoverySpec, hashes, "spec.json")
            _require(
                hashes["spec.json"] == report.spec_sha256 == contract_digest(spec),
                "SPEC_HASH_MISMATCH",
            )
            legacy_field_policy = (
                report.status == "REJECTED"
                and "planner" in successful
                and successful["planner"].request.prompt_version in LEGACY_LEXICAL_PROMPT_VERSIONS
            )
            if legacy_field_policy:
                _validate_spec_lexical(spec, context)
                result["field_grounding_policy"] = "historical_lexical_only_not_current_eligibility"
            else:
                validate_spec(spec, context)
                result["field_grounding_policy"] = "p0_field_identity_and_exclusion_v8"
            _require(
                "planner" in successful and _decoded(successful["planner"], RecoverySpec) == spec,
                "SPEC_SOURCE_MISMATCH",
            )
            result.update(
                spec_sha256=report.spec_sha256,
                business_sha256=_business(spec),
                order_fields=[field.name for field in spec.order_fields],
            )
            for exchange in exchanges:
                if exchange.request.role != "planner":
                    payload = _json(exchange.request.input_json)
                    _require(
                        payload.get("recovery_spec") == spec.model_dump(mode="json"),
                        "ROLE_SPEC_BINDING_MISMATCH",
                    )
                    if exchange.request.prompt_version in FIELD_POLICY_PROMPT_VERSIONS:
                        enabled = [field.name for field in spec.order_fields]
                        _require(
                            payload.get("field_policy")
                            == {
                                "enabled": enabled,
                                "required": [
                                    field.name for field in spec.order_fields if field.required
                                ],
                                "disabled": [
                                    name
                                    for name in get_args(DynamicFieldName)
                                    if name not in enabled
                                ],
                            },
                            "FIELD_POLICY_INPUT_MISMATCH",
                        )
                        if exchange.request.role == "test_author":
                            rules = [rule.rule_id for rule in spec.business_rules]
                            _require(
                                payload.get("coverage_targets")
                                == {
                                    "positive": [feature.feature_id for feature in spec.features]
                                    + rules,
                                    "negative": rules,
                                },
                                "COVERAGE_TARGET_INPUT_MISMATCH",
                            )
        plan = None
        if report.test_plan_sha256 is not None:
            _require(spec is not None, "TEST_PLAN_WITHOUT_SPEC")
            assert spec is not None
            plan = _model(
                job_dir / "tests_generated/test_plan.json",
                TestPlan,
                hashes,
                "tests_generated/test_plan.json",
                131072,
            )
            _require(
                hashes["tests_generated/test_plan.json"]
                == report.test_plan_sha256
                == contract_digest(plan),
                "TEST_PLAN_HASH_MISMATCH",
            )
            validate_test_plan_against_spec(plan, spec, report.spec_sha256 or "")
            _require(
                "test_author" in successful
                and _decoded(successful["test_author"], TestPlan) == plan,
                "TEST_PLAN_SOURCE_MISMATCH",
            )
            baseline = json_bytes(
                {
                    "spec": spec.model_dump(mode="json"),
                    "catalog": context.catalog.model_dump(mode="json"),
                }
            ).decode()
            private = {
                text
                for text in _strings(plan.model_dump(mode="json"))
                if ("canary" in text.lower() or "private_test" in text.lower())
                and text not in baseline
            }
            for case in plan.cases:
                if len(case.case_id) >= 12 and case.case_id not in baseline:
                    private.add(case.case_id)
                if (
                    case.request is not None
                    and len(case.request.customer_alias or "") >= 12
                    and case.request.customer_alias not in baseline
                ):
                    private.add(case.request.customer_alias or "")
            for exchange in exchanges:
                if exchange.request.role == "generator":
                    text = (
                        exchange.request.system_prompt
                        + exchange.request.input_json
                        + json_bytes(exchange.request.response_schema).decode()
                    )
                    _require(
                        report.test_plan_sha256 not in text
                        and not any(marker in text for marker in private),
                        "INDEPENDENT_TEST_LEAK",
                    )
                    _require(
                        "test_plan" not in _json(exchange.request.input_json),
                        "INDEPENDENT_TEST_LEAK",
                    )
            result.update(
                test_plan_sha256=report.test_plan_sha256,
                test_case_count=len(plan.cases),
                independent_test_marker_count=len(private),
                generator_test_isolation="observed_input_only",
            )
        if report.candidate_id is not None:
            _require(
                spec is not None and plan is not None and "generator" in successful,
                "CANDIDATE_WITHOUT_SOURCE",
            )
            assert spec is not None
            store = ArtifactStore.open_existing(run_dir / "jobs", report.run_id, report.job_id)
            draft = store.verify_candidate(report.candidate_id)
            _require(
                draft.candidate_sha256 == report.candidate_sha256
                and draft.spec_sha256 == report.spec_sha256
                and draft.catalog_sha256 == context.catalog.sha256
                and draft.mode == report.mode
                and draft.model_call_id == successful["generator"].record.call_id,
                "CANDIDATE_REPORT_MISMATCH",
            )
            output = _decoded(successful["generator"], GenerationOutput)
            validate_generated(output, spec)
            _require(
                contract_digest(output) == draft.generation_output_sha256,
                "CANDIDATE_SOURCE_MISMATCH",
            )
            result.update(
                candidate_sha256=draft.candidate_sha256,
                candidate_id=str(draft.candidate_id),
                file_sha256={file.path: file.sha256 for file in draft.files},
                validation_ast_sha256=digest(
                    ast.dump(
                        ast.parse(
                            next(
                                file.content_utf8
                                for file in output.files
                                if file.path == "generated/validation.py"
                            )
                        ),
                        include_attributes=False,
                    ).encode("utf-8")
                ),
            )
        result["unreported_artifacts"] = [
            name
            for name, declared in (
                ("spec.json", report.spec_sha256 is not None),
                ("tests_generated/test_plan.json", report.test_plan_sha256 is not None),
                ("candidates", report.candidate_id is not None),
            )
            if not declared and ((job_dir / name).exists() or (job_dir / name).is_symlink())
        ]
        _require(
            report.status != "GENERATED"
            or (
                set(successful) == set(ROLES)
                and spec is not None
                and plan is not None
                and report.candidate_id is not None
            ),
            "GENERATED_ARTIFACTS_MISSING",
        )
        result.update(
            audit_valid=True,
            model_digests=sorted(model_digests),
            settings_policies=sorted(policies),
            input_policies=sorted(input_policies),
            generation_protocol={
                "backend": summary.get("backend"),
                "models_requested": sorted(
                    {call.provider_model_requested for call in report.calls}
                ),
                "model_digests": sorted(model_digests),
                "runtime_versions": sorted({item.runtime_version for item in provenance}),
                "prompt_versions": sorted({call.prompt_version for call in report.calls}),
                "settings_policies": sorted(policies),
                "role_profiles": role_profiles,
            },
        )
    except (AuditError, GenerationError) as error:
        result["audit_error"] = error.code
    except Exception:
        result["audit_error"] = "INVALID_OR_MISSING_AUDIT_ARTIFACT"
    return result


def _complete_local_protocol(protocol: dict[str, Any]) -> bool:
    profiles = protocol.get("role_profiles")
    required = {
        "model_requested",
        "model_digest",
        "runtime_version",
        "prompt_version",
        "settings_policy",
    }
    return (
        protocol.get("backend") == "ollama_local"
        and isinstance(profiles, dict)
        and set(profiles) == set(ROLES)
        and all(
            isinstance(attempts, list)
            and bool(attempts)
            and all(
                isinstance(profile, dict)
                and set(profile) == required
                and all(isinstance(value, str) and bool(value) for value in profile.values())
                for profile in attempts
            )
            for attempts in profiles.values()
        )
    )


def _protocol_configuration(protocol: dict[str, Any]) -> dict[str, Any]:
    """Compare per-role settings, preserving ordered attempts only in the ledger."""
    profiles = protocol.get("role_profiles")
    if not isinstance(profiles, dict) or any(
        not isinstance(attempts, list) for attempts in profiles.values()
    ):
        return protocol
    # A retry with identical settings is an outcome, not a new configuration.
    # Distinct profiles remain distinct, and each set stays attached to its role.
    return {
        **protocol,
        "role_profiles": {
            role: sorted({json_bytes(profile).decode("utf-8") for profile in attempts})
            for role, attempts in profiles.items()
        },
    }


def audit_runs(run_directories: Sequence[Path]) -> dict[str, Any]:
    _require(0 < len(run_directories) <= MAX_RUNS, "INVALID_RUN_COUNT")
    results: list[dict[str, Any]] = []
    seen: set[Path] = set()
    for supplied in run_directories:
        result: dict[str, Any] = {"run_directory": str(supplied), "audit_valid": False, "jobs": []}
        results.append(result)
        try:
            absolute = supplied.absolute()
            _require(
                absolute.is_relative_to(ROOT / "tmp") and ".." not in absolute.parts,
                "RUN_DIRECTORY_NOT_ALLOWED",
            )
            run_dir = _directory_safe(absolute)
            _require(run_dir.is_relative_to(ROOT / "tmp"), "RUN_DIRECTORY_NOT_ALLOWED")
            _require(run_dir not in seen, "DUPLICATE_RUN_DIRECTORY")
            seen.add(run_dir)
            hashes: dict[str, str] = {}
            origin = _object(run_dir / "evidence-origin.json", hashes, "evidence-origin.json")
            summary = _object(run_dir / "summary.json", hashes, "summary.json")
            result.update(
                artifact_sha256=hashes,
                wrapper_exit_code=summary.get("exit_code")
                if type(summary.get("exit_code")) is int
                else None,
                wrapper_process_failure="LOCAL_JOB_PROCESS_TIMEOUT"
                if summary.get("process_failure") == "LOCAL_JOB_PROCESS_TIMEOUT"
                else None,
                wrapper_cli_error="INVALID_CLI_OUTPUT"
                if summary.get("cli_error") == "INVALID_CLI_OUTPUT"
                else None,
            )
            _require(
                origin.get("source_kind") == "synthetic_development_evidence"
                and origin.get("pack") in {"dev_a", "dev_b"}
                and summary.get("pack") == origin["pack"],
                "INVALID_DEVELOPMENT_ORIGIN",
            )
            result["pack"] = origin["pack"]
            _require(
                origin.get("model_generated_evidence") is False
                and origin.get("source_documents_modified") is False,
                "INVALID_DEVELOPMENT_ORIGIN",
            )
            _require(
                str(UUID(origin["run_id"])) == origin["run_id"]
                and re.fullmatch(r"[0-9a-f]{64}", origin["bundle_sha256"]) is not None,
                "INVALID_DEVELOPMENT_ORIGIN",
            )
            expected_path = run_dir / "jobs" / origin["run_id"]
            _require(expected_path.exists() or expected_path.is_symlink(), "RUN_REPORT_MISSING")
            expected = _directory_safe(expected_path)
            job_paths = list(expected.iterdir())
            _require(0 < len(job_paths) <= 32, "RUN_REPORT_MISSING")
            _require(
                {path.name for path in (run_dir / "jobs").iterdir()} == {origin["run_id"]},
                "UNEXPECTED_RUN_DIRECTORY",
            )
            checked = [
                _audit_job(run_dir, _directory_safe(path), origin, summary)
                for path in sorted(job_paths)
            ]
            result.update(
                pack=origin["pack"],
                artifact_sha256=hashes,
                jobs=checked,
                audit_valid=all(job["audit_valid"] for job in checked),
            )
        except (AuditError, GenerationError) as error:
            result["audit_error"] = error.code
        except Exception:
            result["audit_error"] = "INVALID_OR_MISSING_RUN_ARTIFACT"
    jobs = [job for result in results for job in result["jobs"]]
    statuses = Counter(job.get("status", "UNREADABLE") for job in jobs)
    modes = Counter(job.get("mode", "UNKNOWN") for job in jobs)
    pairs = []
    a = [
        job
        for run in results
        if run.get("pack") == "dev_a"
        for job in run["jobs"]
        if job["audit_valid"] and job.get("status") == "GENERATED"
    ]
    b = [
        job
        for run in results
        if run.get("pack") == "dev_b"
        for job in run["jobs"]
        if job["audit_valid"] and job.get("status") == "GENERATED"
    ]
    for left in a:
        for right in b:
            same_protocol = _protocol_configuration(
                left["generation_protocol"]
            ) == _protocol_configuration(right["generation_protocol"])
            comparable = (
                same_protocol
                and _complete_local_protocol(left["generation_protocol"])
                and _complete_local_protocol(right["generation_protocol"])
            )
            changed = sorted(
                path
                for path, sha in left["file_sha256"].items()
                if right["file_sha256"].get(path) != sha
            )
            pairs.append(
                {
                    "dev_a_job": left["job_id"],
                    "dev_b_job": right["job_id"],
                    "spec_raw_hashes_differ": left["spec_sha256"] != right["spec_sha256"],
                    "business_rules_differ": left["business_sha256"] != right["business_sha256"],
                    "changed_source_files": changed,
                    "validation_ast_differs": left["validation_ast_sha256"]
                    != right["validation_ast_sha256"],
                    "both_fresh_live": left["mode"] == right["mode"] == "LIVE",
                    "same_generation_protocol": same_protocol,
                    "comparison_scope": "same_local_generation_protocol"
                    if comparable
                    else "descriptive_only",
                }
            )
    return {
        "schema_version": "phase4-local-audit-1",
        "audit_integrity_passed": all(run["audit_valid"] for run in results),
        "runs": results,
        "observed_job_status_counts": dict(statuses),
        "observed_mode_counts": dict(modes),
        "valid_fresh_live_jobs": sum(
            job["audit_valid"] and job.get("fresh_inference", False) for job in jobs
        ),
        "ab_comparisons": pairs,
        "ab_source_generation_observed": any(
            pair["both_fresh_live"]
            and pair["same_generation_protocol"]
            and pair["comparison_scope"] == "same_local_generation_protocol"
            and pair["business_rules_differ"]
            and "generated/validation.py" in pair["changed_source_files"]
            and pair["validation_ast_differs"]
            for pair in pairs
        ),
        "verification_status": "NOT_VERIFIED",
        "generated_code_executed": False,
        "limitation": "Local files are consistency evidence, not provider attestation, behavioral tests, or Phase5 security approval.",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run-dir", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        report = audit_runs(args.run_dir)
        encoded = json_bytes(report)
        if args.output is not None:
            output = args.output.absolute()
            _require(
                output.is_relative_to(ROOT / "tmp")
                and output.suffix == ".json"
                and ".." not in output.parts
                and len(encoded) <= 4_194_304,
                "AUDIT_OUTPUT_NOT_ALLOWED",
            )
            _directory_safe(output.parent, create=True)
            _write_file(output, encoded)
        print(json.dumps(report, ensure_ascii=True, sort_keys=True, allow_nan=False))
        return 0 if report["audit_integrity_passed"] else 1
    except (AuditError, GenerationError) as error:
        print(
            json_bytes(
                {
                    "audit_integrity_passed": False,
                    "audit_error": error.code,
                    "verification_status": "NOT_VERIFIED",
                }
            ).decode()
        )
    except Exception:
        print(
            '{"audit_integrity_passed":false,"audit_error":"AUDIT_FAILED","verification_status":"NOT_VERIFIED"}'
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
