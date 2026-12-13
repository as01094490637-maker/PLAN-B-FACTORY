"""Bounded model adapters; no model tools, service authority or implicit replay rebinding."""

from __future__ import annotations

import hmac
import json
import math
import re
import threading
from collections.abc import Callable, Sequence
from time import monotonic
from typing import Any

import httpx
from pydantic import BaseModel

from packages.contracts.common import Mode

from .types import (
    LOCAL_VALIDATION_CODES,
    OUTPUT_LIMITS,
    GenerationError,
    InferenceProvenance,
    RecordedExchange,
    RoleReply,
    RoleRequest,
    json_bytes,
)

RESPONSES_URL = "https://api.openai.com/v1/responses"
MAX_RESPONSE_BYTES = 1_048_576
MAX_REQUEST_BYTES = 1_048_576
COMPACT_PROMPT_VERSIONS = frozenset(
    {
        "phase4-v10-compact-transport", "phase4-v11-exact-refs",
        "phase4-v12-compact-tests", "phase4-v13-platform-abi",
        "phase4-v14-requirement-status",
        "phase4-v15-bounded-runtime",
        "phase4-v16-authored-contracts",
        "phase4-v17-public-scaffold",
        "phase4-v18-item-abi",
        "phase4-v19-thinking-evidence",
        "phase4-v20-bounded-evidence",
        "phase4-v21-public-feedback",
        "phase4-v22-single-item-tests", "phase4-v23-calculated-tests",
    }
)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON property")
        value[key] = item
    return value


def _nonfinite(_value: str) -> None:
    raise ValueError("nonfinite JSON value")


def _finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("nonfinite JSON value")
    return result


def _json(value: bytes | str) -> Any:
    return json.loads(
        value,
        object_pairs_hook=_unique_object,
        parse_constant=_nonfinite,
        parse_float=_finite_float,
    )


def _timeout_valid(value: float) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
        and 0 < value <= 120
    )


def _latency(started: float) -> int:
    return max(0, int((monotonic() - started) * 1000))


def _failure(
    code: str, started: float, *, timeout: bool = False, offline: bool = False
) -> RoleReply:
    return RoleReply(
        status="timeout" if timeout else "error",
        content_utf8=None,
        response_id=None,
        reported_model=None,
        input_tokens=0 if offline else None,
        output_tokens=0 if offline else None,
        cached_tokens=0 if offline else None,
        latency_ms=_latency(started),
        error_code=code,
    )


def _request_snapshot(request: RoleRequest) -> RoleRequest:
    # Caller-held mutable dicts cannot change the bound request during a call.
    # Check the Any-valued schema before Pydantic can normalize infinity to null.
    json_bytes(request.response_schema)
    validated = RoleRequest.model_validate(request.model_dump(mode="python"))
    if validated.max_output_tokens > OUTPUT_LIMITS[validated.role]:
        raise GenerationError("ROLE_OUTPUT_LIMIT")
    if len(validated.input_json.encode("utf-8")) > 131_072:
        raise GenerationError("MODEL_INPUT_TOO_LARGE")
    _json(validated.input_json)
    if not validated.model.strip() or validated.model != validated.model.strip():
        raise GenerationError("INVALID_MODEL_REQUEST")
    return validated


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _identifier(value: object) -> str | None:
    if (
        isinstance(value, str)
        and 0 < len(value) <= 500
        and value == value.strip()
        and value.isascii()
        and not any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        return value
    return None


def _usage(value: object) -> tuple[int | None, int | None, int | None, bool]:
    if not isinstance(value, dict):
        return None, None, None, False
    incoming, outgoing = _count(value.get("input_tokens")), _count(value.get("output_tokens"))
    details = value.get("input_tokens_details")
    cached = _count(details.get("cached_tokens")) if isinstance(details, dict) else None
    if incoming is None or (cached is not None and cached > incoming):
        cached = None
    complete = incoming is not None and outgoing is not None and cached is not None
    if "total_tokens" in value:
        total = _count(value["total_tokens"])
        complete = (
            complete
            and total is not None
            and incoming is not None
            and outgoing is not None
            and total == incoming + outgoing
        )
    return incoming, outgoing, cached, complete


def _provider_reply(payload: object, started: float) -> RoleReply:
    if not isinstance(payload, dict):
        return _failure("INVALID_PROVIDER_RESPONSE", started)
    response_id, model = _identifier(payload.get("id")), _identifier(payload.get("model"))
    incoming, outgoing, cached, measured = _usage(payload.get("usage"))

    def reply(status: str, error_code: str | None, content: str | None = None) -> RoleReply:
        return RoleReply.model_validate(
            {
                "status": status,
                "content_utf8": content,
                "response_id": response_id,
                "reported_model": model,
                "input_tokens": incoming,
                "output_tokens": outgoing,
                "cached_tokens": cached,
                "latency_ms": _latency(started),
                "error_code": error_code,
            }
        )

    status = payload.get("status")
    if not isinstance(status, str):
        return reply("error", "INVALID_PROVIDER_RESPONSE")
    if status == "incomplete":
        return reply("incomplete", "MODEL_INCOMPLETE")
    if status in {"queued", "in_progress", "cancelled"}:
        return reply("incomplete", "MODEL_INCOMPLETE")
    if status == "failed":
        return reply("error", "PROVIDER_FAILED")
    if status != "completed" or response_id is None or model is None:
        return reply("error", "INVALID_PROVIDER_RESPONSE")
    output = payload.get("output")
    if not isinstance(output, list):
        return reply("error", "INVALID_PROVIDER_RESPONSE")
    messages: list[dict[str, Any]] = []
    for item in output:
        if not isinstance(item, dict):
            return reply("error", "INVALID_PROVIDER_RESPONSE")
        item_type = item.get("type")
        if item_type == "reasoning":
            # Reasoning metadata is never returned, logged, or recorded as content.
            continue
        if item_type != "message":
            return reply(
                "error",
                "UNEXPECTED_TOOL_OUTPUT"
                if isinstance(item_type, str) and "call" in item_type
                else "UNEXPECTED_OUTPUT_TYPE",
            )
        if item.get("role") != "assistant":
            return reply("error", "INVALID_PROVIDER_RESPONSE")
        item_status = item.get("status")
        if item_status is not None and item_status != "completed":
            return reply("incomplete", "MODEL_INCOMPLETE")
        messages.append(item)
    if len(messages) != 1:
        return reply("error", "AMBIGUOUS_MODEL_OUTPUT")
    parts = messages[0].get("content")
    if not isinstance(parts, list) or not parts:
        return reply("error", "INVALID_PROVIDER_RESPONSE")
    text_parts: list[str] = []
    for part in parts:
        if not isinstance(part, dict):
            return reply("error", "INVALID_PROVIDER_RESPONSE")
        if part.get("type") == "refusal":
            return reply("refused", "MODEL_REFUSAL")
        if part.get("type") != "output_text" or not isinstance(part.get("text"), str):
            return reply("error", "UNEXPECTED_OUTPUT_CONTENT")
        text_parts.append(part["text"])
    if len(text_parts) != 1:
        return reply("error", "AMBIGUOUS_MODEL_OUTPUT")
    content = text_parts[0]
    try:
        if len(content.encode("utf-8")) > MAX_RESPONSE_BYTES:
            return reply("error", "MODEL_OUTPUT_TOO_LARGE")
        _json(content)
    except (ValueError, UnicodeError, RecursionError):
        return reply("error", "INVALID_OUTPUT_JSON")
    if not measured:
        return reply("error", "USAGE_UNKNOWN")
    return reply("completed", None, content)


class LiveAdapter:
    """One HTTPS Responses request; orchestration owns all retry/cost policy."""

    mode = Mode.LIVE

    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        if (
            not isinstance(api_key, str)
            or not api_key
            or not api_key.isascii()
            or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in api_key)
        ):
            raise GenerationError("API_KEY_REQUIRED")
        self._api_key = api_key
        self._transport = transport

    def __repr__(self) -> str:
        return "LiveAdapter(mode=LIVE)"

    def complete(self, request: RoleRequest, timeout_seconds: float) -> RoleReply:
        started = monotonic()
        if not _timeout_valid(timeout_seconds):
            return _failure("INVALID_MODEL_TIMEOUT", started)
        try:
            current = _request_snapshot(request)
            body = json_bytes(
                {
                    "model": current.model,
                    "store": False,
                    "stream": False,
                    "tools": [],
                    "tool_choice": "none",
                    "max_output_tokens": current.max_output_tokens,
                    "input": [
                        {
                            "role": "system",
                            "content": [{"type": "input_text", "text": current.system_prompt}],
                        },
                        {
                            "role": "user",
                            "content": [{"type": "input_text", "text": current.input_json}],
                        },
                    ],
                    "text": {
                        "format": {
                            "type": "json_schema",
                            "name": "pbf_" + current.role,
                            "schema": current.response_schema,
                            "strict": True,
                        }
                    },
                }
            )
            if len(body) > MAX_REQUEST_BYTES:
                return _failure("MODEL_REQUEST_TOO_LARGE", started)
        except GenerationError as error:
            return _failure(error.code, started)
        except Exception:
            return _failure("INVALID_MODEL_REQUEST", started)
        deadline = started + timeout_seconds
        remaining = deadline - monotonic()
        if remaining <= 0:
            return _failure("PROVIDER_TIMEOUT", started, timeout=True)
        try:
            with httpx.Client(
                transport=self._transport,
                timeout=remaining,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                with client.stream(
                    "POST",
                    RESPONSES_URL,
                    content=body,
                    headers={
                        "Authorization": "Bearer " + self._api_key,
                        "Content-Type": "application/json",
                        "Accept-Encoding": "identity",
                    },
                ) as response:
                    if monotonic() >= deadline:
                        return _failure("PROVIDER_TIMEOUT", started, timeout=True)
                    if response.status_code != 200:
                        return _failure("HTTP_" + str(response.status_code), started)
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        return _failure("ENCODED_PROVIDER_RESPONSE", started)
                    raw = bytearray()
                    if response.is_stream_consumed:
                        if len(response.content) > MAX_RESPONSE_BYTES:
                            return _failure("PROVIDER_RESPONSE_TOO_LARGE", started)
                        raw.extend(response.content)
                    else:
                        for chunk in response.iter_raw():
                            if monotonic() >= deadline:
                                return _failure("PROVIDER_TIMEOUT", started, timeout=True)
                            if len(chunk) > MAX_RESPONSE_BYTES - len(raw):
                                return _failure("PROVIDER_RESPONSE_TOO_LARGE", started)
                            raw.extend(chunk)
                    if len(raw) > MAX_RESPONSE_BYTES:
                        return _failure("PROVIDER_RESPONSE_TOO_LARGE", started)
                    if monotonic() >= deadline:
                        return _failure("PROVIDER_TIMEOUT", started, timeout=True)
                    try:
                        payload = _json(bytes(raw))
                    except (ValueError, UnicodeError, RecursionError):
                        return _failure("INVALID_PROVIDER_JSON", started)
                    return _provider_reply(payload, started)
        except httpx.TimeoutException:
            return _failure("PROVIDER_TIMEOUT", started, timeout=True)
        except Exception:
            # Third-party transport exception messages can contain request headers.
            return _failure("PROVIDER_UNAVAILABLE", started)


class FakeAdapter:
    """Explicit synthetic replies with request snapshots; never reads keys or networks."""

    mode = Mode.FAKE

    def __init__(self, replies: Sequence[RoleReply] | Callable[[RoleRequest], RoleReply]) -> None:
        self.requests: list[RoleRequest] = []
        self._callback = replies if callable(replies) else None
        try:
            self._replies = (
                tuple(RoleReply.model_validate(item.model_dump(mode="python")) for item in replies)
                if not callable(replies)
                else ()
            )
        except Exception:
            raise GenerationError("INVALID_FAKE_REPLY") from None
        self._index = 0
        self._lock = threading.Lock()

    def complete(self, request: RoleRequest, timeout_seconds: float) -> RoleReply:
        started = monotonic()
        if not _timeout_valid(timeout_seconds):
            return _failure("INVALID_MODEL_TIMEOUT", started, offline=True)
        try:
            current = _request_snapshot(request)
            with self._lock:
                self.requests.append(current)
                if self._callback is None:
                    if self._index >= len(self._replies):
                        return _failure("FAKE_RESPONSES_EXHAUSTED", started, offline=True)
                    reply = self._replies[self._index].model_copy(deep=True)
                    self._index += 1
                else:
                    reply = self._callback(current.model_copy(deep=True))
            if not isinstance(reply, RoleReply):
                return _failure("INVALID_FAKE_REPLY", started, offline=True)
            if reply.source_call_id is not None or reply.source_exchange_sha256 is not None:
                return _failure("INVALID_FAKE_PROVENANCE", started, offline=True)
            return RoleReply.model_validate(reply.model_dump(mode="python"))
        except GenerationError as error:
            return _failure(error.code, started, offline=True)
        except Exception:
            return _failure("FAKE_ADAPTER_ERROR", started, offline=True)


def _validate_exchange(exchange: RecordedExchange) -> None:
    request, reply, record = exchange.request, exchange.reply, exchange.record
    _request_snapshot(request)
    local_source = reply.inference_provenance is not None
    if request.prompt_version in COMPACT_PROMPT_VERSIONS and not local_source:
        raise GenerationError("RECORDED_BINDING_INVALID")
    if local_source:
        # This validates the saved host-observed metadata, not a cryptographic
        # attestation by Ollama or proof about the machine's electricity costs.
        assert reply.inference_provenance is not None
        provenance = InferenceProvenance.model_validate(
            reply.inference_provenance.model_dump(mode="python", warnings="error")
        )
        if (
            _identifier(provenance.runtime_version) is None
            or (
                request.prompt_version in COMPACT_PROMPT_VERSIONS
                and provenance.runtime_version != "0.40.16"
            )
            or record.cost_usd != 0.0
            or record.pricing_version != "local-provider-fee-zero-v1"
        ):
            raise GenerationError("RECORDED_BINDING_INVALID")
    locally_rejected = (
        reply.status == "completed"
        and reply.error_code is None
        and record.status == "error"
        and record.error_code in LOCAL_VALIDATION_CODES
    )
    if (
        record.mode != Mode.LIVE
        or record.run_id != request.run_id
        or record.role != request.role
        or record.provider_model_requested != request.model
        or record.prompt_version != request.prompt_version
        or not hmac.compare_digest(record.prompt_sha256, request.request_sha256)
        or record.input_artifact_hashes != request.input_artifact_hashes
        or record.response_id != reply.response_id
        or record.provider_model_reported != reply.reported_model
        or (record.status != reply.status and not locally_rejected)
        or record.input_tokens != reply.input_tokens
        or record.output_tokens != reply.output_tokens
        or record.cached_tokens != reply.cached_tokens
        or record.latency_ms != reply.latency_ms
        or (record.error_code != reply.error_code and not locally_rejected)
        or reply.source_call_id is not None
        or reply.source_exchange_sha256 is not None
        or (record.cost_usd is not None and not math.isfinite(record.cost_usd))
        or (
            reply.cached_tokens is not None
            and (reply.input_tokens is None or reply.cached_tokens > reply.input_tokens)
        )
        or (
            reply.error_code is not None
            and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", reply.error_code) is None
        )
    ):
        raise GenerationError("RECORDED_BINDING_INVALID")
    if reply.status == "completed":
        if (
            reply.content_utf8 is None
            or reply.error_code is not None
            or (reply.response_id is None and not local_source)
            or reply.reported_model is None
            or (local_source and reply.reported_model != request.model)
        ):
            raise GenerationError("RECORDED_BINDING_INVALID")
        if (
            len(reply.content_utf8.encode("utf-8")) > MAX_RESPONSE_BYTES
            or (reply.response_id is not None and _identifier(reply.response_id) is None)
            or _identifier(reply.reported_model) is None
        ):
            raise GenerationError("RECORDED_BINDING_INVALID")
        if not local_source and any(
            value is None
            for value in (reply.input_tokens, reply.output_tokens, reply.cached_tokens)
        ):
            raise GenerationError("RECORDED_USAGE_UNKNOWN")
        # These precise local parse failures must reach the same parser again.
        # All other source outputs still have to be unambiguous native JSON.
        if not (
            locally_rejected
            and record.error_code
            in {"INVALID_OUTPUT_SCHEMA", "DUPLICATE_JSON_KEY", "NONFINITE_JSON"}
        ):
            _json(reply.content_utf8)
        if request.prompt_version in COMPACT_PROMPT_VERSIONS and not locally_rejected:
            from packages.contracts.models import GenerationOutput, RecoverySpec, TestPlan

            from .compact import parse_output

            canonical_types: dict[str, type[BaseModel]] = {
                "planner": RecoverySpec, "test_author": TestPlan, "generator": GenerationOutput,
            }
            parse_output(reply.content_utf8, canonical_types[request.role], request)
    elif reply.content_utf8 is not None:
        raise GenerationError("RECORDED_BINDING_INVALID")


class RecordedAdapter:
    """Replay exact original requests only, with visible LIVE source provenance."""

    mode = Mode.RECORDED

    def __init__(self, exchanges: Sequence[RecordedExchange]) -> None:
        self.requests: list[RoleRequest] = []
        self._lock = threading.Lock()
        try:
            for original in exchanges:
                _validate_exchange(original)
            self._exchanges = tuple(
                RecordedExchange.model_validate(item.model_dump(mode="python"))
                for item in exchanges
            )
            for exchange in self._exchanges:
                _validate_exchange(exchange)
        except Exception:
            raise GenerationError("RECORDED_BINDING_INVALID") from None
        versions = {exchange.request.prompt_version for exchange in self._exchanges}
        compact_versions = versions & COMPACT_PROMPT_VERSIONS
        if compact_versions and len(versions) != 1:
            raise GenerationError("RECORDED_PROTOCOL_MIXED")
        self._compact_prompt_version = next(iter(compact_versions), None)
        self._index = 0

    @property
    def compact_prompt_version(self) -> str | None:
        """The unanimous validated source version, never an upgrade to today's prompt."""
        return self._compact_prompt_version

    def complete(self, request: RoleRequest, timeout_seconds: float) -> RoleReply:
        started = monotonic()
        if not _timeout_valid(timeout_seconds):
            return _failure("INVALID_MODEL_TIMEOUT", started, offline=True)
        try:
            current = _request_snapshot(request)
            with self._lock:
                self.requests.append(current)
                if self._index >= len(self._exchanges):
                    return _failure("RECORDED_RESPONSES_EXHAUSTED", started, offline=True)
                exchange = self._exchanges[self._index]
                if not hmac.compare_digest(current.request_sha256, exchange.request.request_sha256):
                    return _failure("RECORDED_REQUEST_MISMATCH", started, offline=True)
                self._index += 1
                return exchange.reply.model_copy(
                    update={
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "cached_tokens": 0,
                        "latency_ms": _latency(started),
                        "source_call_id": exchange.record.call_id,
                        "source_exchange_sha256": exchange.exchange_sha256,
                    },
                    deep=True,
                )
        except GenerationError as error:
            return _failure(error.code, started, offline=True)
        except Exception:
            return _failure("RECORDED_BINDING_INVALID", started, offline=True)
