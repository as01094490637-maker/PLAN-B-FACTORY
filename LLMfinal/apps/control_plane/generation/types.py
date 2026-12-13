"""Internal job contracts; no gateway-state, approval, or verification authority."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Annotated, Any, Literal, Protocol
from uuid import UUID

from pydantic import Field

from packages.contracts.common import Hash, Mode, NonEmpty, StrictModel, Timestamp, canonical_bytes
from packages.contracts.models import ManifestFile, ModelCallRecord

Role = Literal["planner", "test_author", "generator"]
OUTPUT_LIMITS: dict[Role, int] = {"planner": 4000, "test_author": 6000, "generator": 12000}
MAX_AUTHORED_CASES_PER_JOB = 8
LOCAL_VALIDATION_CODES = frozenset(
    {
        "EMPTY_MODEL_OUTPUT",
        "INVALID_ROLE_OUTPUT",
        "DUPLICATE_JSON_KEY",
        "NONFINITE_JSON",
        "OUTPUT_TOO_LARGE",
        "INVALID_OUTPUT_SCHEMA",
        "BLOCKING_UNKNOWN",
        "INVALID_SPEC_BINDING",
        "MISSING_CORE_FEATURE",
        "UNSUPPORTED_FIELD_TYPE",
        "CONFLICTING_RULES",
        "REQUIRED_RULE_MISMATCH",
        "UNKNOWN_EVIDENCE_REF",
        "EVIDENCE_LOCATOR_RANGE",
        "EVIDENCE_LOCATOR_TYPE",
        "EVIDENCE_QUOTE_MISMATCH",
        "FIELD_EVIDENCE_MISMATCH",
        "FIELD_EXCLUDED_BY_EVIDENCE",
        "FIELD_REQUIRED_EVIDENCE_MISMATCH",
        "COMPACT_PROFILE_MISMATCH",
        "GENERATION_BINDING_MISMATCH",
        "UNRESOLVED_REQUIREMENTS",
        "EMPTY_GENERATED_FILE",
        "CANDIDATE_PYTHON_SYNTAX",
        "TEST_PLAN_JOB_CASE_LIMIT",
        "AUTHORED_CONTRACT_INCONSISTENT",
        "GENERATED_FRAMEWORK_MISMATCH",
    }
)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


class GenerationError(ValueError):
    """Public machine code only; never retain provider/document exception messages."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class RoleRequest(StrictModel):
    run_id: UUID
    role: Role
    model: NonEmpty
    prompt_version: NonEmpty
    system_prompt: Annotated[str, Field(min_length=1, max_length=16000)]
    input_json: Annotated[str, Field(min_length=1, max_length=131072)]
    response_schema: dict[str, Any]
    input_artifact_hashes: Annotated[list[Hash], Field(max_length=30)]
    max_output_tokens: Annotated[int, Field(ge=1, le=12000)]

    @property
    def request_sha256(self) -> str:
        return digest(canonical_bytes(self))


class InferenceProvenance(StrictModel):
    """Host-observed local weights and settings, never a model self-report."""

    backend: Literal["ollama_local"] = "ollama_local"
    endpoint_origin: Literal["http://127.0.0.1:11434"] = "http://127.0.0.1:11434"
    runtime_version: NonEmpty
    model_digest: Hash
    settings_sha256: Hash
    provider_fee_policy: Literal["no_provider_fee"] = "no_provider_fee"


class RoleReply(StrictModel):
    status: Literal["completed", "refused", "incomplete", "error", "timeout"]
    content_utf8: Annotated[str, Field(max_length=1048576)] | None
    response_id: NonEmpty | None
    reported_model: NonEmpty | None
    input_tokens: Annotated[int, Field(ge=0)] | None
    output_tokens: Annotated[int, Field(ge=0)] | None
    cached_tokens: Annotated[int, Field(ge=0)] | None
    latency_ms: Annotated[int, Field(ge=0)]
    error_code: NonEmpty | None
    source_call_id: UUID | None = None
    source_exchange_sha256: Hash | None = None
    inference_provenance: InferenceProvenance | None = None


class ModelAdapter(Protocol):
    mode: Mode

    def complete(self, request: RoleRequest, timeout_seconds: float) -> RoleReply: ...


class RecordedExchange(StrictModel):
    request: RoleRequest
    reply: RoleReply
    record: ModelCallRecord
    recorded_at: Timestamp

    @property
    def exchange_sha256(self) -> str:
        return digest(canonical_bytes(self))


class Pricing(StrictModel):
    model: NonEmpty
    version: NonEmpty
    input_per_million: Annotated[Decimal, Field(gt=0)]
    output_per_million: Annotated[Decimal, Field(gt=0)]
    cached_per_million: Annotated[Decimal, Field(ge=0)]


class JobLimits(StrictModel):
    deadline_seconds: Annotated[int, Field(ge=1, le=600)] = 600
    max_requests: Annotated[int, Field(ge=1, le=6)] = 6
    max_cost_usd: Annotated[Decimal, Field(gt=0, le=3)] = Decimal("1")
    request_timeout_seconds: Annotated[int, Field(ge=1, le=240)] = 90


class CandidateDraft(StrictModel):
    schema_version: Literal["phase4-source-1"] = "phase4-source-1"
    job_id: UUID
    candidate_id: UUID
    run_id: UUID
    attempt: Annotated[int, Field(ge=1, le=2)]
    spec_sha256: Hash
    catalog_sha256: Hash
    generation_output_sha256: Hash
    files: Annotated[list[ManifestFile], Field(min_length=7, max_length=7)]
    candidate_sha256: Hash
    model_call_id: UUID
    mode: Mode
    created_at: Timestamp
    verification_status: Literal["NOT_VERIFIED"] = "NOT_VERIFIED"


class JobReport(StrictModel):
    job_id: UUID
    run_id: UUID
    mode: Mode
    status: Literal["GENERATED", "REJECTED"]
    failure_code: NonEmpty | None
    started_at: Timestamp
    deadline_at: Timestamp
    finished_at: Timestamp
    evidence_bundle_sha256: Hash
    spec_sha256: Hash | None
    test_plan_sha256: Hash | None
    candidate_id: UUID | None
    candidate_sha256: Hash | None
    calls: Annotated[list[ModelCallRecord], Field(max_length=6)]
    replay_sources: Annotated[list[Hash], Field(max_length=6)]
    cost_usd: Annotated[float, Field(ge=0)] | None
    verification_status: Literal["NOT_VERIFIED"] = "NOT_VERIFIED"
    inference_provenance: Annotated[list[InferenceProvenance], Field(max_length=6)] = Field(
        default_factory=list
    )
