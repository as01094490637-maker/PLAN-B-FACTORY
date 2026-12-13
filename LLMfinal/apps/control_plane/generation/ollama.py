"""Pinned, credential-free local Ollama inference with bounded inert JSON output."""

from __future__ import annotations

import hmac
import json
import math
import re
from time import monotonic
from typing import Any

import httpx

from packages.contracts.common import Mode

from .client import (
    MAX_REQUEST_BYTES,
    MAX_RESPONSE_BYTES,
    _count,
    _json,
    _request_snapshot,
)
from .types import (
    GenerationError,
    InferenceProvenance,
    RoleReply,
    RoleRequest,
    digest,
    json_bytes,
)

OLLAMA_ORIGIN = "http://127.0.0.1:11434"
INITIALIZATION_TIMEOUT_SECONDS = 10.0
SUPPORTED_RUNTIME_VERSION = "0.40.16"
NUM_CTX = 8192
MAX_LOCAL_OUTPUT_TOKENS = 6000
MAX_LOCAL_REQUEST_SECONDS = 240
ORDERED_PROMPT_VERSION = "phase4-v6-field-first"
ORDERED_TRANSPORT_POLICY = "field-first-ordered-8192-v6"
BOUNDED_RUNTIME_PROMPT_VERSION = "phase4-v15-bounded-runtime"
BOUNDED_RUNTIME_PROMPT_VERSIONS = frozenset(
    {BOUNDED_RUNTIME_PROMPT_VERSION, "phase4-v16-authored-contracts", "phase4-v17-public-scaffold", "phase4-v18-item-abi", "phase4-v19-thinking-evidence", "phase4-v20-bounded-evidence", "phase4-v21-public-feedback", "phase4-v22-single-item-tests", "phase4-v23-calculated-tests"}
)
_MODEL = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9_.-]*(?:/[A-Za-z0-9][A-Za-z0-9_.-]*)*:[A-Za-z0-9][A-Za-z0-9_.-]*"
)
_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:[+.-][A-Za-z0-9][A-Za-z0-9.+-]*)?")


def ordered_json_bytes(value: Any) -> bytes:
    """Preserve the actual deterministic wire order in the transport fingerprint."""
    return json.dumps(
        value, ensure_ascii=False, sort_keys=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _property_order(properties: dict[str, Any]) -> list[str]:
    families = (
        (
            {"order_fields", "business_rules"},
            (
                "schema_version",
                "run_id",
                "domain",
                "catalog_version",
                "evidence_bundle_sha256",
                "features",
                "order_fields",
                "business_rules",
                "source_evidence_ids",
                "unknowns",
            ),
        ),
        (
            {"name", "value_type", "required"},
            (
                "name",
                "value_type",
                "required",
                "enum_values",
                "max_length",
                "evidence_refs",
            ),
        ),
        (
            {"rule_id", "kind", "parameters"},
            (
                "rule_id",
                "kind",
                "target_field",
                "parameters",
                "statement",
                "evidence_refs",
            ),
        ),
        ({"artifact_id", "locator", "quote"}, ("artifact_id", "locator", "quote")),
        ({"path", "content_utf8"}, ("path", "content_utf8")),
        (
            {"files", "implemented_requirement_ids"},
            (
                "schema_version",
                "run_id",
                "recovery_spec_sha256",
                "implemented_requirement_ids",
                "unresolved_requirement_ids",
                "files",
            ),
        ),
        (
            {"cases", "recovery_spec_sha256"},
            (
                "schema_version",
                "run_id",
                "recovery_spec_sha256",
                "cases",
            ),
        ),
        (
            {"case_id", "expected"},
            (
                "case_id",
                "requirement_ids",
                "action",
                "page_id",
                "request",
                "expected",
            ),
        ),
    )
    priority: tuple[str, ...] = ("schema_version", "run_id", "recovery_spec_sha256", "feature_id")
    for identifiers, ordering in families:
        if identifiers.issubset(properties):
            priority = ordering
            break
    first = [name for name in priority if name in properties]
    return first + sorted(set(properties) - set(first))


def ordered_response_schema(value: Any) -> Any:
    """Order schema keys only; retain every constraint and all business-independent values."""
    if isinstance(value, list):
        return [ordered_response_schema(item) for item in value]
    if isinstance(value, dict):
        return {
            key: {
                name: ordered_response_schema(value[key][name])
                for name in _property_order(value[key])
            }
            if key == "properties" and isinstance(value[key], dict)
            else ordered_response_schema(value[key])
            for key in sorted(value)
        }
    return value


def local_settings(request: RoleRequest) -> dict[str, Any]:
    """The supported request settings, shared by transport and read-only provenance audit."""
    bounded = request.prompt_version in BOUNDED_RUNTIME_PROMPT_VERSIONS
    full_gpu_4b = (
        request.prompt_version in {"phase4-v18-item-abi", "phase4-v19-thinking-evidence", "phase4-v20-bounded-evidence", "phase4-v21-public-feedback", "phase4-v22-single-item-tests", "phase4-v23-calculated-tests"}
        and request.model == "qwen3.5:4b-q4_K_M"
    )
    return {
        "model": request.model,
        "stream": False,
        "think": full_gpu_4b and request.prompt_version == "phase4-v19-thinking-evidence",
        "truncate": False,
        "shift": False,
        "format": ordered_response_schema(request.response_schema)
        if request.prompt_version == ORDERED_PROMPT_VERSION
        else request.response_schema,
        "options": {
            "temperature": 0,
            "seed": 42,
            "num_ctx": NUM_CTX,
            "num_predict": min(request.max_output_tokens, MAX_LOCAL_OUTPUT_TOKENS),
            # The P15 profile leaves VRAM headroom on the local 4GiB GPU.
            # Historical requests retain their exact settings for replay/audit.
            "num_gpu": 20 if bounded and not full_gpu_4b else 99,
            "num_batch": 128,
        },
        "keep_alive": "5m",
    }


def _model_name(value: object) -> str:
    if not isinstance(value, str) or len(value) > 500 or _MODEL.fullmatch(value) is None:
        raise GenerationError("OLLAMA_INVALID_MODEL")
    if value.lower().endswith((":cloud", "-cloud")):
        raise GenerationError("OLLAMA_REMOTE_MODEL_FORBIDDEN")
    return value


def _model_digest(value: object) -> str:
    if not isinstance(value, str):
        raise GenerationError("OLLAMA_INVALID_MODEL_DIGEST")
    normalized = value.removeprefix("sha256:").lower()
    if re.fullmatch(r"[0-9a-f]{64}", normalized) is None:
        raise GenerationError("OLLAMA_INVALID_MODEL_DIGEST")
    return normalized


def _reject_remote(value: dict[str, Any]) -> None:
    for name in ("remote_host", "remote_model"):
        if name in value and value[name] is not None and value[name] != "":
            raise GenerationError("OLLAMA_REMOTE_MODEL_FORBIDDEN")
    if value.get("is_remote") is not None and value["is_remote"] is not False:
        raise GenerationError("OLLAMA_REMOTE_MODEL_FORBIDDEN")


def _tag_digest(payload: object, model: str) -> str:
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        raise GenerationError("OLLAMA_INVALID_METADATA")
    _reject_remote(payload)
    matching: list[dict[str, Any]] = []
    for entry in payload["models"]:
        if not isinstance(entry, dict):
            raise GenerationError("OLLAMA_INVALID_METADATA")
        if entry.get("name") == model:
            matching.append(entry)
    if not matching:
        raise GenerationError("OLLAMA_MODEL_NOT_FOUND")
    if len(matching) != 1:
        raise GenerationError("OLLAMA_AMBIGUOUS_MODEL")
    item = matching[0]
    if "model" in item and item["model"] != model:
        raise GenerationError("OLLAMA_INVALID_METADATA")
    _reject_remote(item)
    details = item.get("details")
    if details is not None:
        if not isinstance(details, dict):
            raise GenerationError("OLLAMA_INVALID_METADATA")
        _reject_remote(details)
    return _model_digest(item.get("digest"))


def _error_code(payload: object, status: int, *, chat: bool) -> str:
    # Inspect only a bounded provider error for classification, never return it.
    message = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(message, str):
        text = message.lower()
        if "memory" in text and any(
            phrase in text
            for phrase in (
                "requires more",
                "not enough",
                "out of memory",
                "insufficient",
                "allocate",
            )
        ):
            return "OLLAMA_INSUFFICIENT_MEMORY"
        if "model" in text and ("not found" in text or "does not exist" in text):
            return "OLLAMA_MODEL_NOT_FOUND"
        if "cloud" in text or "remote host" in text:
            return "OLLAMA_REMOTE_MODEL_FORBIDDEN"
    if status == 404 and chat:
        return "OLLAMA_MODEL_NOT_FOUND"
    return "OLLAMA_HTTP_" + str(status) if status != 200 else "OLLAMA_PROVIDER_ERROR"


def _remaining(deadline: float) -> float:
    value = deadline - monotonic()
    if value <= 0:
        raise GenerationError("OLLAMA_TIMEOUT")
    return value


def _read_json(
    client: httpx.Client,
    method: str,
    path: str,
    deadline: float,
    *,
    body: bytes | None = None,
) -> Any:
    # No caller-controlled origin or URL joins; these three endpoints are fixed.
    if path not in {"/api/version", "/api/tags", "/api/chat"}:
        raise GenerationError("OLLAMA_INVALID_ENDPOINT")
    try:
        with client.stream(
            method,
            OLLAMA_ORIGIN + path,
            content=body,
            timeout=_remaining(deadline),
            headers={"Accept-Encoding": "identity", "Content-Type": "application/json"},
        ) as response:
            _remaining(deadline)
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise GenerationError("OLLAMA_ENCODED_RESPONSE")
            raw = bytearray()
            if response.is_stream_consumed:
                if len(response.content) > MAX_RESPONSE_BYTES:
                    raise GenerationError("OLLAMA_RESPONSE_TOO_LARGE")
                raw.extend(response.content)
            else:
                for chunk in response.iter_raw():
                    _remaining(deadline)
                    if len(chunk) > MAX_RESPONSE_BYTES - len(raw):
                        raise GenerationError("OLLAMA_RESPONSE_TOO_LARGE")
                    raw.extend(chunk)
            _remaining(deadline)
            try:
                payload = _json(bytes(raw).decode("utf-8"))
            except (ValueError, UnicodeError, RecursionError):
                if response.status_code != 200:
                    raise GenerationError(
                        _error_code(None, response.status_code, chat=path == "/api/chat")
                    ) from None
                raise GenerationError("OLLAMA_INVALID_JSON") from None
            if response.status_code != 200 or (isinstance(payload, dict) and "error" in payload):
                raise GenerationError(
                    _error_code(payload, response.status_code, chat=path == "/api/chat")
                )
            _remaining(deadline)
            return payload
    except GenerationError:
        raise
    except httpx.TimeoutException:
        raise GenerationError("OLLAMA_TIMEOUT") from None
    except Exception:
        raise GenerationError("OLLAMA_UNAVAILABLE") from None


class OllamaAdapter:
    """Only a verified loopback Ollama instance; no keys or external provider fees."""

    mode = Mode.LIVE

    def __init__(
        self,
        model: str,
        *,
        transport: httpx.BaseTransport | None = None,
        expected_model_digest: str | None = None,
    ) -> None:
        self._model = _model_name(model)
        expected = (
            _model_digest(expected_model_digest) if expected_model_digest is not None else None
        )
        self._transport = transport
        deadline = monotonic() + INITIALIZATION_TIMEOUT_SECONDS
        try:
            with httpx.Client(
                transport=transport,
                timeout=INITIALIZATION_TIMEOUT_SECONDS,
                trust_env=False,
                follow_redirects=False,
            ) as client:
                version = _read_json(client, "GET", "/api/version", deadline)
                observed = version.get("version") if isinstance(version, dict) else None
                if (
                    not isinstance(observed, str)
                    or len(observed) > 128
                    or _VERSION.fullmatch(observed) is None
                ):
                    raise GenerationError("OLLAMA_INVALID_METADATA")
                self._runtime_version = observed
                # Older servers may silently ignore truncate/shift=false. Use
                # only the pinned runtime whose refusal semantics we support.
                if observed != SUPPORTED_RUNTIME_VERSION:
                    raise GenerationError("OLLAMA_UNSUPPORTED_RUNTIME")
                found = _tag_digest(_read_json(client, "GET", "/api/tags", deadline), self._model)
                if expected is not None and not hmac.compare_digest(expected, found):
                    raise GenerationError("LOCAL_MODEL_DIGEST_MISMATCH")
                self._expected_model_digest = found
        except GenerationError:
            raise
        except Exception:
            raise GenerationError("OLLAMA_UNAVAILABLE") from None

    @property
    def model(self) -> str:
        return self._model

    @property
    def expected_model_digest(self) -> str:
        return self._expected_model_digest

    @property
    def runtime_version(self) -> str:
        return self._runtime_version

    def __repr__(self) -> str:
        return "OllamaAdapter(mode=LIVE, backend=ollama_local)"

    def complete(self, request: RoleRequest, timeout_seconds: float) -> RoleReply:
        started = monotonic()
        provenance: InferenceProvenance | None = None
        measured_incoming: int | None = None
        measured_outgoing: int | None = None

        def reply(
            status: str,
            code: str | None,
            *,
            content: str | None = None,
            reported_model: str | None = None,
        ) -> RoleReply:
            return RoleReply.model_validate(
                {
                    "status": status,
                    "content_utf8": content,
                    "response_id": None,
                    "reported_model": reported_model,
                    "input_tokens": measured_incoming,
                    "output_tokens": measured_outgoing,
                    "cached_tokens": None,
                    "latency_ms": max(0, int((monotonic() - started) * 1000)),
                    "error_code": code,
                    "inference_provenance": provenance,
                }
            )

        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= MAX_LOCAL_REQUEST_SECONDS
        ):
            return reply("error", "INVALID_MODEL_TIMEOUT")
        deadline = started + timeout_seconds
        try:
            try:
                current = _request_snapshot(request)
            except GenerationError:
                raise
            except Exception:
                return reply("error", "INVALID_MODEL_REQUEST")
            if current.model != self._model:
                return reply("error", "MODEL_MISMATCH")
            settings = local_settings(current)
            encode = (
                ordered_json_bytes
                if current.prompt_version == ORDERED_PROMPT_VERSION
                else json_bytes
            )
            settings_sha256 = digest(encode(settings))
            payload = {
                **settings,
                "messages": [
                    {"role": "system", "content": current.system_prompt},
                    {"role": "user", "content": current.input_json},
                ],
            }
            body = encode(payload)
            if len(body) > MAX_REQUEST_BYTES:
                return reply("error", "MODEL_REQUEST_TOO_LARGE")
            with httpx.Client(
                transport=self._transport,
                timeout=_remaining(deadline),
                trust_env=False,
                follow_redirects=False,
            ) as client:
                observed = _tag_digest(
                    _read_json(client, "GET", "/api/tags", deadline), self._model
                )
                if not hmac.compare_digest(observed, self._expected_model_digest):
                    return reply("error", "LOCAL_MODEL_DIGEST_MISMATCH")
                provenance = InferenceProvenance(
                    runtime_version=self._runtime_version,
                    model_digest=observed,
                    settings_sha256=settings_sha256,
                )
                result = _read_json(client, "POST", "/api/chat", deadline, body=body)
            if not isinstance(result, dict):
                return reply("error", "OLLAMA_INVALID_RESPONSE")
            _reject_remote(result)
            if result.get("model") != self._model:
                return reply("error", "MODEL_MISMATCH")
            incoming, outgoing = result.get("prompt_eval_count"), result.get("eval_count")
            measured_incoming, measured_outgoing = _count(incoming), _count(outgoing)
            if any(
                value is not None and (type(value) is not int or value < 0)
                for value in (incoming, outgoing)
            ):
                return reply("error", "OLLAMA_USAGE_INVALID", reported_model=self._model)
            if (incoming is not None and incoming > NUM_CTX) or (
                outgoing is not None and outgoing > settings["options"]["num_predict"]
            ):
                return reply("error", "USAGE_EXCEEDS_RESERVATION", reported_model=self._model)
            if result.get("done") is False:
                return reply("incomplete", "OLLAMA_INCOMPLETE", reported_model=self._model)
            if result.get("done") is not True:
                return reply("error", "OLLAMA_INVALID_RESPONSE", reported_model=self._model)
            if result.get("done_reason") == "length":
                return reply("incomplete", "OLLAMA_OUTPUT_LIMIT", reported_model=self._model)
            if result.get("done_reason") != "stop":
                return reply("error", "OLLAMA_INVALID_RESPONSE", reported_model=self._model)
            message = result.get("message")
            if not isinstance(message, dict) or message.get("role") != "assistant":
                return reply("error", "OLLAMA_INVALID_RESPONSE", reported_model=self._model)
            _reject_remote(message)
            calls = message.get("tool_calls")
            outer_calls = result.get("tool_calls")
            if (calls is not None and calls != []) or (
                outer_calls is not None and outer_calls != []
            ):
                return reply("error", "UNEXPECTED_TOOL_OUTPUT", reported_model=self._model)
            content = message.get("content")
            if not isinstance(content, str):
                return reply("error", "OLLAMA_INVALID_RESPONSE", reported_model=self._model)
            if len(content.encode("utf-8")) > MAX_RESPONSE_BYTES:
                return reply("error", "MODEL_OUTPUT_TOO_LARGE", reported_model=self._model)
            try:
                _json(content)
            except (ValueError, UnicodeError, RecursionError):
                return reply("error", "INVALID_OUTPUT_JSON", reported_model=self._model)
            _remaining(deadline)
            return reply(
                "completed",
                None,
                content=content,
                reported_model=self._model,
            )
        except GenerationError as error:
            return reply("timeout" if error.code == "OLLAMA_TIMEOUT" else "error", error.code)
        except Exception:
            return reply("error", "OLLAMA_INVALID_RESPONSE")
