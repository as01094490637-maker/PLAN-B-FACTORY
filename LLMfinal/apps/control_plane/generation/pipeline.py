"""Bounded three-role source generation. This module never executes candidate code."""

from __future__ import annotations

import ast
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TypeVar
from uuid import uuid4

import httpx
from pydantic import BaseModel, JsonValue

from packages.contracts.common import Mode, contract_digest
from packages.contracts.models import (
    GenerationOutput,
    ModelCallRecord,
    RecoverySpec,
    TestPlan,
)

from .client import COMPACT_PROMPT_VERSIONS, FakeAdapter, RecordedAdapter
from .ollama import OllamaAdapter
from .prompts import build_request
from .storage import ArtifactStore
from .types import (
    CandidateDraft,
    GenerationError,
    InferenceProvenance,
    JobLimits,
    JobReport,
    ModelAdapter,
    Pricing,
    RecordedExchange,
    Role,
    RoleReply,
    RoleRequest,
    json_bytes,
)
from .validation import (
    FrozenContext,
    parse_role_output,
    validate_generated,
    validate_spec,
    validate_test_plan,
)

T = TypeVar("T", bound=BaseModel)
MILLION = Decimal(1_000_000)
LOCAL_FEE_VERSION = "local-provider-fee-zero-v1"
FATAL_ERRORS = frozenset(
    {
        "BLOCKING_UNKNOWN",
        "CONFLICTING_RULES",
        "MODEL_MISMATCH",
        "USAGE_INVALID",
        "USAGE_EXCEEDS_RESERVATION",
        "COST_BUDGET_EXCEEDED",
        "DEADLINE_EXCEEDED",
        "REQUEST_BUDGET_EXHAUSTED",
        "LOCAL_PROVENANCE_MISSING",
        "LOCAL_PROVENANCE_INVALID",
        "LOCAL_MODEL_DIGEST_MISMATCH",
        "OLLAMA_USAGE_INVALID",
        "COMPACT_PROFILE_MISMATCH",
    }
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _code(value: object, fallback: str = "MODEL_ADAPTER_ERROR") -> str:
    return (
        value
        if isinstance(value, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", value)
        else fallback
    )


@dataclass(frozen=True)
class _Reservation:
    input_tokens: int
    output_tokens: int
    cost: Decimal


class _Budget:
    def __init__(
        self,
        limits: JobLimits,
        pricing: Pricing | None,
        mode: Mode,
        model: str,
        clock: Callable[[], float],
        *,
        local_no_fee: bool = False,
        expected_model_digest: str | None = None,
    ) -> None:
        self.limits, self.pricing, self.mode, self.model, self.clock = (
            limits,
            pricing,
            mode,
            model,
            clock,
        )
        self.started = clock()
        self.local_no_fee = local_no_fee
        self.expected_model_digest = expected_model_digest
        self.calls = 0
        self.committed_cost = Decimal(0)
        self.measured_cost = Decimal(0)
        self.all_costs_known = mode == Mode.LIVE

    def remaining(self) -> float:
        remaining = self.limits.deadline_seconds - (self.clock() - self.started)
        if remaining <= 0:
            raise GenerationError("DEADLINE_EXCEEDED")
        return remaining

    def reserve(self, request: RoleRequest) -> tuple[_Reservation, float]:
        remaining = self.remaining()
        if self.calls >= self.limits.max_requests:
            raise GenerationError("REQUEST_BUDGET_EXHAUSTED")
        # A byte-per-token upper bound plus schema and fixed provider framing
        # allowance avoids optimistic character/token ratios, including Korean.
        inputs = (
            len(request.system_prompt.encode("utf-8"))
            + len(request.input_json.encode("utf-8"))
            + len(json_bytes(request.response_schema))
            + 2048
        )
        reserved = Decimal(0)
        if self.mode == Mode.LIVE and not self.local_no_fee:
            if self.pricing is None:
                raise GenerationError("LIVE_PRICING_REQUIRED")
            reserved = (
                Decimal(inputs)
                * max(self.pricing.input_per_million, self.pricing.cached_per_million)
                + Decimal(request.max_output_tokens) * self.pricing.output_per_million
            ) / MILLION
            if self.committed_cost + reserved > self.limits.max_cost_usd:
                raise GenerationError("COST_BUDGET_EXCEEDED")
        self.calls += 1
        self.committed_cost += reserved
        return _Reservation(inputs, request.max_output_tokens, reserved), min(
            float(self.limits.request_timeout_seconds), remaining
        )

    def settle(
        self, reservation: _Reservation, reply: RoleReply
    ) -> tuple[float | None, str | None]:
        if self.mode != Mode.LIVE:
            return None, None
        if self.local_no_fee:
            return self._settle_local(reservation, reply)
        assert self.pricing is not None
        if reply.reported_model is not None and reply.reported_model != self.model:
            self.all_costs_known = False
            return None, "MODEL_MISMATCH"
        if reply.status == "completed" and reply.reported_model is None:
            self.all_costs_known = False
            return None, "MODEL_MISMATCH"
        if reply.error_code == "USAGE_UNKNOWN":
            # Individually present counters do not prove their joint validity:
            # the provider adapter also validates total/detail consistency.
            self.all_costs_known = False
            return None, "USAGE_UNKNOWN"
        incoming, outgoing, cached = reply.input_tokens, reply.output_tokens, reply.cached_tokens
        if incoming is None or outgoing is None or cached is None or reply.reported_model is None:
            self.all_costs_known = False
            return None, "USAGE_UNKNOWN" if reply.status == "completed" else None
        if cached > incoming:
            self.all_costs_known = False
            return None, "USAGE_INVALID"
        actual = (
            Decimal(incoming - cached) * self.pricing.input_per_million
            + Decimal(cached) * self.pricing.cached_per_million
            + Decimal(outgoing) * self.pricing.output_per_million
        ) / MILLION
        self.committed_cost += actual - reservation.cost
        self.measured_cost += actual
        if (
            incoming > reservation.input_tokens
            or outgoing > reservation.output_tokens
            or actual > reservation.cost
        ):
            return float(actual), "USAGE_EXCEEDS_RESERVATION"
        if self.committed_cost > self.limits.max_cost_usd:
            return float(actual), "COST_BUDGET_EXCEEDED"
        return float(actual), None

    def _settle_local(
        self, reservation: _Reservation, reply: RoleReply
    ) -> tuple[float, str | None]:
        # This policy is selected by trusted adapter type, never by model output.
        # Zero measures external provider fees; power and hardware are unmeasured.
        if reply.reported_model is not None and reply.reported_model != self.model:
            return 0.0, "MODEL_MISMATCH"
        if reply.status == "completed" and reply.reported_model is None:
            return 0.0, "MODEL_MISMATCH"
        provenance = reply.inference_provenance
        if provenance is None:
            if reply.status == "completed":
                return 0.0, "LOCAL_PROVENANCE_MISSING"
        else:
            try:
                checked = InferenceProvenance.model_validate(provenance.model_dump(mode="python"))
            except Exception:
                return 0.0, "LOCAL_PROVENANCE_INVALID"
            if self.expected_model_digest is None:
                self.expected_model_digest = checked.model_digest
            elif checked.model_digest != self.expected_model_digest:
                return 0.0, "LOCAL_MODEL_DIGEST_MISMATCH"
        incoming, outgoing, cached = reply.input_tokens, reply.output_tokens, reply.cached_tokens
        if any(
            value is not None and (type(value) is not int or value < 0)
            for value in (incoming, outgoing, cached)
        ):
            return 0.0, "USAGE_INVALID"
        if cached is not None and (incoming is None or cached > incoming):
            return 0.0, "USAGE_INVALID"
        if (incoming is not None and incoming > reservation.input_tokens) or (
            outgoing is not None and outgoing > reservation.output_tokens
        ):
            return 0.0, "USAGE_EXCEEDS_RESERVATION"
        return 0.0, None


class GenerationPipeline:
    def __init__(
        self,
        adapter: ModelAdapter,
        model: str,
        *,
        limits: JobLimits | None = None,
        pricing: Pricing | None = None,
        profile: str = "canonical",
        compact_prompt_version: str | None = None,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = _utcnow,
    ) -> None:
        if not isinstance(profile, str) or profile not in {"canonical", "compact-local-v1"}:
            raise GenerationError("INVALID_GENERATION_PROFILE")
        if profile == "compact-local-v1" and not self._compact_adapter_allowed(adapter):
            raise GenerationError("COMPACT_PROFILE_ADAPTER_FORBIDDEN")
        self.profile = profile
        if compact_prompt_version is not None:
            from .compact import SUPPORTED_PROMPT_VERSIONS

            if profile != "compact-local-v1" or not isinstance(compact_prompt_version, str) or compact_prompt_version not in SUPPORTED_PROMPT_VERSIONS:
                raise GenerationError("COMPACT_PROFILE_MISMATCH")
            if isinstance(adapter, RecordedAdapter) and adapter.compact_prompt_version != compact_prompt_version:
                raise GenerationError("RECORDED_PROMPT_VERSION_MISMATCH")
        self.compact_prompt_version = compact_prompt_version
        self.adapter, self.model = adapter, model
        self.limits = (limits or JobLimits()).model_copy(deep=True)
        self.pricing = pricing.model_copy(deep=True) if pricing is not None else None
        self.clock, self.now = clock, now
        # A reply-supplied provenance field cannot opt a cloud/fake adapter out
        # of pricing. Only this trusted local HTTP implementation has no fee.
        self._local_no_fee = isinstance(adapter, OllamaAdapter)
        if not self._local_no_fee and self.limits.request_timeout_seconds > 120:
            raise GenerationError("NONLOCAL_REQUEST_TIMEOUT_EXCEEDED")
        if not model or not model.strip() or len(model) > 500:
            raise GenerationError("INVALID_MODEL_CONFIGURATION")
        if isinstance(adapter, OllamaAdapter) and adapter.model != model:
            raise GenerationError("MODEL_MISMATCH")
        if adapter.mode == Mode.LIVE and pricing is None and not self._local_no_fee:
            raise GenerationError("LIVE_PRICING_REQUIRED")
        if pricing is not None and pricing.model != model:
            raise GenerationError("PRICING_MODEL_MISMATCH")

    @staticmethod
    def _compact_adapter_allowed(adapter: ModelAdapter) -> bool:
        return (
            isinstance(adapter, OllamaAdapter) and adapter.mode == Mode.LIVE
        ) or (
            isinstance(adapter, FakeAdapter) and adapter.mode == Mode.FAKE
        ) or (
            isinstance(adapter, RecordedAdapter) and adapter.mode == Mode.RECORDED
        )

    def run(self, context: FrozenContext, store: ArtifactStore) -> JobReport:
        if self.profile == "compact-local-v1" and not self._compact_adapter_allowed(self.adapter):
            raise GenerationError("COMPACT_PROFILE_ADAPTER_FORBIDDEN")
        if store.run_id != context.run_id:
            raise GenerationError("STORE_RUN_MISMATCH")
        started = self.now()
        budget = _Budget(
            self.limits,
            self.pricing,
            self.adapter.mode,
            self.model,
            self.clock,
            local_no_fee=self._local_no_fee,
            expected_model_digest=self.adapter.expected_model_digest
            if isinstance(self.adapter, OllamaAdapter)
            else None,
        )
        calls: list[ModelCallRecord] = []
        replay_sources: list[str] = []
        provenance_records: list[InferenceProvenance] = []
        spec_sha: str | None = None
        tests_sha: str | None = None
        candidate: CandidateDraft | None = None
        failure: str | None = None

        def produce(
            role: Role,
            model_type: type[T],
            validator: Callable[[T], None],
            spec: RecoverySpec | None = None,
        ) -> tuple[T, ModelCallRecord, int]:
            feedback: str | None = None
            public_feedback: list[dict[str, JsonValue]] | None = None
            for role_attempt in (1, 2):
                request = build_request(role, context, spec, feedback, model=self.model)
                if self.profile == "compact-local-v1":
                    from .compact import make_request

                    source_version = (
                        self.adapter.compact_prompt_version
                        if isinstance(self.adapter, RecordedAdapter) else self.compact_prompt_version
                    )
                    if public_feedback is not None:
                        request = make_request(request, prompt_version=source_version or "phase4-v21-public-feedback",
                            public_feedback=public_feedback)
                    else:
                        request = (
                            make_request(request, prompt_version=source_version)
                            if source_version is not None else make_request(request)
                        )
                reservation, timeout = budget.reserve(request)
                call_id, call_started = uuid4(), self.clock()
                try:
                    reply = self.adapter.complete(request, timeout)
                    if not isinstance(reply, RoleReply):
                        raise GenerationError("INVALID_ADAPTER_REPLY")
                except (TimeoutError, httpx.TimeoutException):
                    reply = self._failed_reply(
                        "timeout",
                        "MODEL_TIMEOUT",
                        max(0, int((self.clock() - call_started) * 1000)),
                    )
                except GenerationError as exc:
                    reply = self._failed_reply(
                        "error", _code(exc.code), max(0, int((self.clock() - call_started) * 1000))
                    )
                except Exception:
                    reply = self._failed_reply(
                        "error",
                        "MODEL_ADAPTER_ERROR",
                        max(0, int((self.clock() - call_started) * 1000)),
                    )
                cost, usage_error = budget.settle(reservation, reply)
                if reply.inference_provenance is not None and (
                    self._local_no_fee or self.adapter.mode == Mode.RECORDED
                ):
                    try:
                        provenance = InferenceProvenance.model_validate(
                            reply.inference_provenance.model_dump(mode="python")
                        )
                    except Exception:
                        pass  # Malformed metadata is rejected by the local budget.
                    else:
                        if provenance not in provenance_records:
                            provenance_records.append(provenance)
                error = usage_error
                parsed: T | None = None
                if error is None and reply.error_code is not None:
                    error = _code(reply.error_code, "INVALID_ADAPTER_REPLY")
                if error is None and reply.status != "completed":
                    error = _code(reply.error_code, "MODEL_" + reply.status.upper())
                if error is None:
                    try:
                        budget.remaining()
                        if reply.content_utf8 is None:
                            raise GenerationError("EMPTY_MODEL_OUTPUT")
                        if request.prompt_version in COMPACT_PROMPT_VERSIONS:
                            from .compact import parse_output

                            parsed = parse_output(reply.content_utf8, model_type, request)
                        else:
                            parsed = parse_role_output(reply.content_utf8, model_type)
                        validator(parsed)
                    except GenerationError as exc:
                        error = _code(exc.code, "INVALID_ROLE_OUTPUT")
                    except Exception:
                        error = "INVALID_ROLE_OUTPUT"
                cached = reply.cached_tokens
                if cached is not None and (
                    reply.input_tokens is None or cached > reply.input_tokens
                ):
                    cached = None
                record = ModelCallRecord(
                    call_id=call_id,
                    run_id=context.run_id,
                    role=role,
                    mode=self.adapter.mode,
                    provider_model_requested=self.model,
                    provider_model_reported=reply.reported_model,
                    prompt_version=request.prompt_version,
                    prompt_sha256=request.request_sha256,
                    input_artifact_hashes=request.input_artifact_hashes,
                    response_id=reply.response_id,
                    status=(
                        reply.status if error is None or reply.status != "completed" else "error"
                    ),
                    attempt=budget.calls,
                    input_tokens=reply.input_tokens,
                    output_tokens=reply.output_tokens,
                    cached_tokens=cached,
                    latency_ms=reply.latency_ms,
                    cost_usd=cost,
                    pricing_version=(
                        LOCAL_FEE_VERSION
                        if self._local_no_fee
                        else self.pricing.version
                        if cost is not None and self.pricing is not None
                        else None
                    ),
                    error_code=error,
                )
                calls.append(record)
                if reply.source_exchange_sha256 is not None:
                    replay_sources.append(reply.source_exchange_sha256)
                exchange = RecordedExchange(
                    request=request, reply=reply, record=record, recorded_at=self.now()
                )
                store.write_json(f"exchanges/{budget.calls:02d}.json", exchange)
                if error is None:
                    assert parsed is not None
                    return parsed, record, role_attempt
                if error in FATAL_ERRORS:
                    raise GenerationError(error)
                if (
                    role == "test_author"
                    and request.prompt_version in {"phase4-v21-public-feedback", "phase4-v22-single-item-tests", "phase4-v23-calculated-tests"}
                    and error == "AUTHORED_CONTRACT_INCONSISTENT"
                ):
                    from .compact import feedback_from_author_output

                    public_feedback = feedback_from_author_output(reply.content_utf8 or "", request)
                    if not public_feedback:
                        raise GenerationError("AUTHORED_CONTRACT_INCONSISTENT")
                feedback = error
            raise GenerationError(feedback or "ROLE_ATTEMPTS_EXHAUSTED")

        try:
            spec, _, _ = produce(
                "planner", RecoverySpec, lambda value: validate_spec(value, context)
            )
            spec_sha = store.write_json("spec.json", spec)
            if spec_sha != contract_digest(spec):
                raise GenerationError("SPEC_ARTIFACT_HASH_MISMATCH")
            tests, _, _ = produce(
                "test_author",
                TestPlan,
                lambda value: validate_test_plan(value, spec, spec_sha),
                spec,
            )
            tests_sha = store.freeze_test_plan(tests)
            if tests_sha != contract_digest(tests):
                raise GenerationError("TEST_ARTIFACT_HASH_MISMATCH")

            def source_valid(value: GenerationOutput) -> None:
                validate_generated(value, spec)
                for file in value.files:
                    if file.path.endswith(".py"):
                        try:
                            ast.parse(file.content_utf8, filename=file.path, mode="exec")
                        except (SyntaxError, ValueError, RecursionError):
                            raise GenerationError("CANDIDATE_PYTHON_SYNTAX") from None

            generated, call, attempt = produce("generator", GenerationOutput, source_valid, spec)
            budget.remaining()
            candidate = store.freeze_candidate(
                generated,
                attempt,
                spec_sha,
                context.catalog.sha256,
                call.call_id,
                self.adapter.mode,
                self.now(),
            )
            budget.remaining()
        except GenerationError as exc:
            failure = _code(exc.code, "GENERATION_FAILED")
        except Exception:
            failure = "GENERATION_FAILED"
        report = JobReport(
            job_id=store.job_id,
            run_id=context.run_id,
            mode=self.adapter.mode,
            status="GENERATED" if failure is None and candidate is not None else "REJECTED",
            failure_code=failure,
            started_at=started,
            deadline_at=started + timedelta(seconds=self.limits.deadline_seconds),
            finished_at=self.now(),
            evidence_bundle_sha256=context.bundle.bundle_sha256,
            spec_sha256=spec_sha,
            test_plan_sha256=tests_sha,
            candidate_id=candidate.candidate_id if candidate else None,
            candidate_sha256=candidate.candidate_sha256 if candidate else None,
            calls=calls,
            replay_sources=replay_sources,
            cost_usd=float(budget.measured_cost) if budget.all_costs_known else None,
            inference_provenance=provenance_records,
        )
        try:
            store.write_json("report.json", report)
        except Exception:
            raise GenerationError("REPORT_WRITE_FAILED") from None
        return report

    @staticmethod
    def _failed_reply(status: str, code: str, latency_ms: int) -> RoleReply:
        return RoleReply.model_validate_json(
            json_bytes(
                {
                    "status": status,
                    "content_utf8": None,
                    "response_id": None,
                    "reported_model": None,
                    "input_tokens": None,
                    "output_tokens": None,
                    "cached_tokens": None,
                    "latency_ms": latency_ms,
                    "error_code": code,
                }
            )
        )
