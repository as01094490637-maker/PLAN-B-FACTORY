"""Hand-authored local replay contracts; no inference or model server is contacted."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import pytest

from apps.control_plane.generation.client import RecordedAdapter
from apps.control_plane.generation.types import (
    GenerationError,
    InferenceProvenance,
    RecordedExchange,
    RoleReply,
    RoleRequest,
)
from packages.contracts.common import Mode
from packages.contracts.models import ModelCallRecord

pytestmark = pytest.mark.phase4
LOCAL_POLICY = "local-provider-fee-zero-v1"


def source(
    usage: tuple[int | None, int | None, int | None] = (12, 5, None),
) -> RecordedExchange:
    request = RoleRequest(
        run_id=uuid4(), role="planner", model="qwen3:4b",
        prompt_version="local-replay-contract-v1", system_prompt="Return the supplied JSON only.",
        input_json='{"synthetic":true}', response_schema={"type": "object"},
        input_artifact_hashes=["a" * 64], max_output_tokens=4000,
    )
    provenance = InferenceProvenance(
        runtime_version="0.13.0", model_digest="b" * 64, settings_sha256="c" * 64,
    )
    reply = RoleReply(
        status="completed", content_utf8='{"ok":true}', response_id=None,
        reported_model=request.model, input_tokens=usage[0], output_tokens=usage[1],
        cached_tokens=usage[2], latency_ms=8, error_code=None,
        inference_provenance=provenance,
    )
    record = ModelCallRecord(
        call_id=uuid4(), run_id=request.run_id, role=request.role, mode=Mode.LIVE,
        provider_model_requested=request.model, provider_model_reported=reply.reported_model,
        prompt_version=request.prompt_version, prompt_sha256=request.request_sha256,
        input_artifact_hashes=request.input_artifact_hashes, response_id=None,
        status=reply.status, attempt=1, input_tokens=usage[0], output_tokens=usage[1],
        cached_tokens=usage[2], latency_ms=reply.latency_ms, cost_usd=0.0,
        pricing_version=LOCAL_POLICY, error_code=None,
    )
    return RecordedExchange(
        request=request, reply=reply, record=record,
        recorded_at=datetime(2026, 11, 20, tzinfo=UTC),
    )


@pytest.fixture(autouse=True)
def forbid_http(monkeypatch: pytest.MonkeyPatch) -> None:
    def blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("Recorded local exchanges must not configure HTTP clients")

    monkeypatch.setattr(httpx, "Client", blocked)
    monkeypatch.setattr(httpx, "AsyncClient", blocked)


@pytest.mark.parametrize("usage", [
    (None, None, None), (12, 5, None), (12, None, None),
    (None, 5, None), (12, 5, 0), (12, 5, 2),
])
def test_local_replay_preserves_nullable_original_usage_and_weight_provenance(
    usage: tuple[int | None, int | None, int | None],
) -> None:
    exchange = source(usage)
    original_hash = exchange.exchange_sha256
    reply = RecordedAdapter([exchange]).complete(exchange.request, 2.0)
    assert reply.status == "completed" and reply.error_code is None
    assert reply.inference_provenance == exchange.reply.inference_provenance
    assert reply.response_id is None
    assert reply.source_call_id == exchange.record.call_id
    assert reply.source_exchange_sha256 == original_hash
    assert (reply.input_tokens, reply.output_tokens, reply.cached_tokens) == (0, 0, 0)
    assert (exchange.reply.input_tokens, exchange.reply.output_tokens, exchange.reply.cached_tokens) == usage
    assert (exchange.record.input_tokens, exchange.record.output_tokens, exchange.record.cached_tokens) == usage
    assert exchange.record.cost_usd == 0.0
    assert exchange.record.pricing_version == LOCAL_POLICY
    assert exchange.exchange_sha256 == original_hash


@pytest.mark.parametrize("field,value", [
    ("backend", "openai"),
    ("endpoint_origin", "http://localhost:11434"),
    ("endpoint_origin", "http://127.0.0.1:9999"),
    ("endpoint_origin", "https://api.example.invalid"),
    ("runtime_version", ""), ("runtime_version", " 0.13.0"),
    ("runtime_version", "0.13.0\nprivate"),
    ("model_digest", "sha256:" + "b" * 64),
    ("model_digest", "B" * 64), ("settings_sha256", "not-a-hash"),
    ("provider_fee_policy", "paid"),
])
def test_local_provenance_is_strictly_revalidated_before_snapshot(
    field: str, value: str,
) -> None:
    exchange = source()
    assert exchange.reply.inference_provenance is not None
    exchange.reply.inference_provenance = exchange.reply.inference_provenance.model_copy(
        update={field: value}
    )
    with pytest.raises(GenerationError, match="^RECORDED_BINDING_INVALID$"):
        RecordedAdapter([exchange])


@pytest.mark.parametrize("changes", [
    {"mode": Mode.FAKE}, {"mode": Mode.RECORDED},
    {"run_id": uuid4()}, {"role": "generator"},
    {"provider_model_requested": "different-model"},
    {"prompt_sha256": "d" * 64}, {"input_artifact_hashes": ["d" * 64]},
    {"cost_usd": None}, {"cost_usd": 0.001},
    {"cost_usd": float("inf")}, {"pricing_version": None},
    {"pricing_version": "unverified-free-claim"},
    {"input_tokens": 13}, {"output_tokens": 6}, {"cached_tokens": 0},
    {"latency_ms": 9}, {"response_id": "fabricated-response"},
])
def test_local_source_call_identity_usage_and_zero_provider_fee_must_match(
    changes: dict[str, Any],
) -> None:
    exchange = source()
    exchange.record = exchange.record.model_copy(update=changes)
    with pytest.raises(GenerationError, match="^RECORDED_BINDING_INVALID$"):
        RecordedAdapter([exchange])


def test_completed_local_source_cannot_change_the_requested_model() -> None:
    exchange = source()
    exchange.reply.reported_model = "other-model:latest"
    exchange.record.provider_model_reported = exchange.reply.reported_model
    with pytest.raises(GenerationError, match="^RECORDED_BINDING_INVALID$"):
        RecordedAdapter([exchange])


@pytest.mark.parametrize("usage", [(12, 5, 13), (None, 5, 1), (-1, 5, None)])
def test_invalid_local_usage_cannot_be_hidden_by_nullable_cache(
    usage: tuple[int | None, int | None, int | None],
) -> None:
    exchange = source()
    changes = dict(zip(("input_tokens", "output_tokens", "cached_tokens"), usage, strict=True))
    exchange.reply = exchange.reply.model_copy(update=changes)
    exchange.record = exchange.record.model_copy(update=changes)
    with pytest.raises(GenerationError, match="^RECORDED_BINDING_INVALID$"):
        RecordedAdapter([exchange])


def test_provenance_is_required_to_relax_openai_response_id_and_usage_rules() -> None:
    exchange = source((None, None, None))
    exchange.reply.inference_provenance = None
    with pytest.raises(GenerationError, match="^RECORDED_BINDING_INVALID$"):
        RecordedAdapter([exchange])


@pytest.mark.parametrize("text,code", [
    ("{", "INVALID_OUTPUT_SCHEMA"),
    ('{"ok":true,"ok":false}', "DUPLICATE_JSON_KEY"),
    ('{"ok":NaN}', "NONFINITE_JSON"),
    ('{"ok":true}', "EVIDENCE_QUOTE_MISMATCH"),
])
def test_local_schema_or_grounding_rejection_replays_original_for_same_validation(
    text: str, code: str,
) -> None:
    exchange = source((None, None, None))
    exchange.reply.content_utf8 = text
    exchange.record.status, exchange.record.error_code = "error", code
    reply = RecordedAdapter([exchange]).complete(exchange.request, 2.0)
    assert reply.status == "completed" and reply.error_code is None
    assert reply.content_utf8 == text
    assert reply.inference_provenance == exchange.reply.inference_provenance


@pytest.mark.parametrize("text,code", [
    ("{", "EVIDENCE_QUOTE_MISMATCH"),
    ('{"ok":true}', "ARBITRARY_ERROR"),
    ('{"ok":true}', "USAGE_UNKNOWN"),
    ('{"ok":true}', "COST_BUDGET_EXCEEDED"),
])
def test_local_provenance_cannot_expand_local_rejection_exemptions(
    text: str, code: str,
) -> None:
    exchange = source()
    exchange.reply.content_utf8 = text
    exchange.record.status, exchange.record.error_code = "error", code
    with pytest.raises(GenerationError, match="^RECORDED_BINDING_INVALID$"):
        RecordedAdapter([exchange])


def test_local_exact_request_mismatch_does_not_consume_source() -> None:
    exchange = source()
    adapter = RecordedAdapter([exchange])
    wrong = exchange.request.model_copy(update={"run_id": uuid4()})
    assert adapter.complete(wrong, 2.0).error_code == "RECORDED_REQUEST_MISMATCH"
    assert adapter.complete(exchange.request, 2.0).status == "completed"
    assert adapter.complete(exchange.request, 2.0).error_code == "RECORDED_RESPONSES_EXHAUSTED"


def test_local_snapshot_owns_provenance_even_if_caller_mutates_original() -> None:
    exchange = source()
    before = exchange.exchange_sha256
    adapter = RecordedAdapter([exchange])
    assert exchange.reply.inference_provenance is not None
    exchange.reply.inference_provenance.model_digest = "d" * 64
    changed = exchange.exchange_sha256
    assert changed != before
    reply = adapter.complete(exchange.request, 2.0)
    assert reply.inference_provenance is not None
    assert reply.inference_provenance.model_digest == "b" * 64
    assert reply.source_exchange_sha256 == before


def test_local_provider_failure_stays_failed_in_recorded_mode() -> None:
    exchange = source((None, None, None))
    exchange.reply.status = "timeout"
    exchange.reply.content_utf8 = None
    exchange.reply.reported_model = None
    exchange.reply.error_code = "OLLAMA_TIMEOUT"
    exchange.record.status = exchange.reply.status
    exchange.record.provider_model_reported = None
    exchange.record.error_code = exchange.reply.error_code
    reply = RecordedAdapter([exchange]).complete(exchange.request, 2.0)
    assert reply.status == "timeout" and reply.error_code == "OLLAMA_TIMEOUT"
    assert reply.content_utf8 is None
    assert reply.inference_provenance == exchange.reply.inference_provenance
