"""Trusted internal verification framing; public contract exports are unchanged."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Annotated, Any, Literal, Self, cast
from uuid import UUID

from pydantic import Field, model_validator

from packages.contracts.common import Hash, StrictModel, Timestamp, canonical_bytes
from packages.contracts.models import GENERATED_PATHS, GeneratedPath, ManifestFile, WorkerRequest

MAX_INVOCATION_BYTES = 131072
MAX_WORKER_STDOUT_BYTES = 262144
MAX_WORKER_STDERR_BYTES = 65536
MAX_WORKER_SECONDS = 10
MAX_VERIFICATION_CONTAINER_SECONDS = 30


class RunnerError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class WorkerInvocation(StrictModel):
    request: WorkerRequest
    expected_file_sha256: Annotated[dict[GeneratedPath, Hash], Field(min_length=7, max_length=7)]
    candidate_sha256: Hash

    @model_validator(mode="after")
    def exact_source_scope(self) -> Self:
        if set(self.expected_file_sha256) != set(GENERATED_PATHS):
            raise ValueError("invocation requires exactly seven generated paths")
        if len(canonical_bytes(self)) + 1 > MAX_INVOCATION_BYTES:
            raise ValueError("invocation frame exceeds 128 KiB")
        return self


class VerifyRequest(StrictModel):
    run_id: UUID
    job_id: UUID
    candidate_id: UUID
    candidate_sha256: Hash
    purpose: Literal["VERIFY"]


class ServeRequest(StrictModel):
    """Server-created serving selection, never accepted from customer JSON."""
    run_id: UUID
    job_id: UUID
    candidate_id: UUID
    candidate_sha256: Hash
    approval_id: UUID
    expires_at: Timestamp
    purpose: Literal["SERVE"]


def decode_json_object(raw: bytes, limit: int) -> dict[str, Any]:
    """Bounded IPC data parser; reject ambiguous duplicate/nonfinite JSON."""
    if not raw or len(raw) > limit:
        raise RunnerError("FRAME_SIZE_INVALID")

    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in items:
            if key in result:
                raise RunnerError("DUPLICATE_JSON_KEY")
            result[key] = value
        return result

    def constant(_value: str) -> None:
        raise RunnerError("NONFINITE_JSON")

    try:
        result = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant)
        if not isinstance(result, dict):
            raise RunnerError("FRAME_OBJECT_REQUIRED")
        json.dumps(result, allow_nan=False)
        return result
    except RunnerError:
        raise
    except (ValueError, UnicodeError, RecursionError):
        raise RunnerError("INVALID_FRAME_JSON") from None


def candidate_matrix_digest(files: Mapping[str, bytes]) -> str:
    """Match the Phase4 source matrix while hashing actual retained bytes."""
    if set(files) != set(GENERATED_PATHS):
        raise RunnerError("CANDIDATE_FILE_SET_MISMATCH")
    matrix = [
        ManifestFile(
            path=cast(GeneratedPath, path),
            sha256=hashlib.sha256(files[path]).hexdigest(),
            bytes=len(files[path]),
        ).model_dump(mode="json")
        for path in sorted(GENERATED_PATHS)
    ]
    raw = json.dumps(
        matrix, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
