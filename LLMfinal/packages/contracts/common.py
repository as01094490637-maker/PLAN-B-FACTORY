"""Shared strict types and pure canonicalization. No I/O or generated code imports."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Annotated, ClassVar
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

SCHEMA_VERSION = "1.0"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    __test__: ClassVar[bool] = False


Id = UUID
Hash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,47}$", max_length=48)]
NonEmpty = Annotated[str, StringConstraints(min_length=1, max_length=500)]
NonNegative = Annotated[int, Field(ge=0)]
Positive = Annotated[int, Field(gt=0)]
Money = Annotated[int, Field(ge=0, le=2_147_483_647)]
ImageDigest = Annotated[
    str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$", min_length=71, max_length=71)
]
LocalTime = Annotated[str, StringConstraints(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]


def utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


Timestamp = Annotated[AwareDatetime, AfterValidator(utc)]


class Mode(StrEnum):
    LIVE = "LIVE"
    RECORDED = "RECORDED"
    FAKE = "FAKE"


class Actor(StrEnum):
    DETECTOR = "detector"
    COLLECTOR = "collector"
    PLANNER = "planner"
    TEST_AUTHOR = "test_author"
    GENERATOR = "generator"
    SECURITY_VERIFIER = "security_verifier"
    TEST_RUNNER = "test_runner"
    DEPLOYMENT_CONTROLLER = "deployment_controller"
    SYNC_AGENT = "sync_agent"
    EVALUATOR = "evaluator"
    GATEWAY = "gateway"
    RUNNER = "runner"
    CONTROL_PLANE = "control_plane"
    HUMAN = "human"


class AdmissionMode(StrEnum):
    PRIMARY = "PRIMARY"
    NONE = "NONE"
    FALLBACK = "FALLBACK"


def safe_relative_path(value: str) -> str:
    if not value or "\\" in value or ":" in value or "\x00" in value:
        raise ValueError("path must be a plain POSIX relative path")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in value.split("/")):
        raise ValueError("path contains traversal or ambiguous segments")
    return value


def utf8_size(value: str) -> int:
    try:
        return len(value.encode("utf-8"))
    except UnicodeEncodeError as error:
        raise ValueError("content must be valid UTF-8") from error


def nfc(value: str) -> str:
    return unicodedata.normalize("NFC", value)


def canonical_bytes(value: BaseModel) -> bytes:
    return json.dumps(
        value.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def contract_digest(value: BaseModel) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


class IdempotencyConflict(ValueError):
    """The same intent key was reused for different immutable input."""


def ensure_same_request(key: UUID, digest: str, existing_key: UUID, existing_digest: str) -> None:
    if key != existing_key:
        raise ValueError("idempotency comparison requires the same key")
    if digest != existing_digest:
        raise IdempotencyConflict("IDEMPOTENCY_CONFLICT")
