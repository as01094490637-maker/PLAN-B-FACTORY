"""Write-once Phase 4 artifacts; generated sources are inert, never imported.

Checks reduce path substitution risks, including Windows reparse points. They do
not authenticate files against a malicious process with the same OS privileges.
The draft is published last and is explicitly not a Phase 5 verification report.
"""

from __future__ import annotations

import ast
import hmac
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel

from apps.control_plane.evidence import (
    EvidenceValidationError,
    _directory,
    _identity,
    _regular,
)
from packages.contracts.common import Mode, canonical_bytes, safe_relative_path
from packages.contracts.models import GENERATED_PATHS, GenerationOutput, ManifestFile, TestPlan

from .types import CandidateDraft, GenerationError, RecordedExchange, digest, json_bytes

MAX_JSON_BYTES = 1_048_576
# An exchange nests the serialized response JSON inside another JSON string, as
# well as the bounded request/schema. Escaping can exceed the raw reply limit.
MAX_EXCHANGE_BYTES = 2_097_152
MAX_OUTPUT_JSON_BYTES = 2_097_152
MAX_DRAFT_BYTES = 16_384
MAX_TEST_PLAN_BYTES = 131_072
MAX_SOURCE_BYTES = 65_536


def _directory_safe(path: Path, *, create: bool = False) -> Path:
    try:
        return _directory(path, create=create)
    except (EvidenceValidationError, OSError, ValueError, TypeError):
        raise GenerationError("UNSAFE_ARTIFACT_PATH") from None


def _regular_safe(info: os.stat_result) -> None:
    try:
        _regular(info)
    except EvidenceValidationError:
        raise GenerationError("UNSAFE_ARTIFACT_FILE") from None


def _directory_identity(path: Path) -> tuple[int, int]:
    info = path.lstat()
    return info.st_dev, info.st_ino


def _read_file(path: Path, limit: int) -> bytes:
    parent = _directory_safe(path.parent)
    parent_identity = _directory_identity(parent)
    before = path.lstat()
    _regular_safe(before)
    if before.st_size > limit:
        raise GenerationError("ARTIFACT_SIZE_LIMIT")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    directory_fd: int | None = None
    file_fd: int | None = None
    try:
        if os.open in os.supports_dir_fd:
            directory_fd = os.open(
                parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
            )
            file_fd = os.open(path.name, flags, dir_fd=directory_fd)
        else:
            file_fd = os.open(path, flags)
        opened = os.fstat(file_fd)
        _regular_safe(opened)
        if _identity(before) != _identity(opened):
            raise GenerationError("ARTIFACT_CHANGED")
        chunks: list[bytes] = []
        size = 0
        while size <= limit:
            chunk = os.read(file_fd, min(65_536, limit + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        after_fd, after_path = os.fstat(file_fd), path.lstat()
        _regular_safe(after_fd)
        _regular_safe(after_path)
        if any(_identity(info) != _identity(before) for info in (after_fd, after_path)):
            raise GenerationError("ARTIFACT_CHANGED")
        if size > limit or size != before.st_size:
            raise GenerationError("ARTIFACT_SIZE_LIMIT")
        _directory_safe(parent)
        if _directory_identity(parent) != parent_identity:
            raise GenerationError("ARTIFACT_CHANGED")
        if directory_fd is not None:
            opened_parent = os.fstat(directory_fd)
            if (opened_parent.st_dev, opened_parent.st_ino) != parent_identity:
                raise GenerationError("ARTIFACT_CHANGED")
        return b"".join(chunks)
    finally:
        if file_fd is not None:
            os.close(file_fd)
        if directory_fd is not None:
            os.close(directory_fd)


def _write_file(path: Path, content: bytes) -> None:
    parent = _directory_safe(path.parent, create=True)
    parent_identity = _directory_identity(parent)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    directory_fd: int | None = None
    try:
        if os.open in os.supports_dir_fd:
            directory_fd = os.open(
                parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
            )
            descriptor = os.open(path.name, flags, 0o600, dir_fd=directory_fd)
        else:
            descriptor = os.open(path, flags, 0o600)
        with os.fdopen(descriptor, "wb") as file:
            _regular_safe(os.fstat(file.fileno()))
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        _directory_safe(parent)
        if _directory_identity(parent) != parent_identity:
            raise GenerationError("ARTIFACT_CHANGED")
        if directory_fd is not None:
            opened_parent = os.fstat(directory_fd)
            if (opened_parent.st_dev, opened_parent.st_ino) != parent_identity:
                raise GenerationError("ARTIFACT_CHANGED")
        if _read_file(path, len(content)) != content:
            raise GenerationError("ARTIFACT_CHANGED")
    finally:
        if directory_fd is not None:
            os.close(directory_fd)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise GenerationError("DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def _nonfinite(_value: str) -> None:
    raise GenerationError("NONFINITE_JSON")


def _json(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_nonfinite)
    except GenerationError:
        raise
    except (ValueError, UnicodeError, RecursionError):
        raise GenerationError("INVALID_ARTIFACT_JSON") from None


def _canonical_model(value: BaseModel) -> bytes:
    # Bypassed model construction can otherwise emit serializer warnings that
    # contain source snippets. Treat these as errors before writing any bytes.
    return json_bytes(value.model_dump(mode="json", warnings="error"))


def _json_name(name: str) -> int:
    if not isinstance(name, str):
        raise GenerationError("ARTIFACT_NAME_NOT_ALLOWED")
    try:
        safe_relative_path(name)
    except ValueError:
        raise GenerationError("ARTIFACT_NAME_NOT_ALLOWED") from None
    if name in {"spec.json", "report.json"}:
        return MAX_JSON_BYTES
    if name == "tests_generated/test_plan.json":
        return MAX_TEST_PLAN_BYTES
    if re.fullmatch(r"exchanges/0[1-6]\.json", name):
        return MAX_EXCHANGE_BYTES
    match = re.fullmatch(r"candidates/([0-9a-f-]{36})/(output|draft)\.json", name)
    if match is not None:
        try:
            identity = UUID(match[1])
        except ValueError:
            raise GenerationError("ARTIFACT_NAME_NOT_ALLOWED") from None
        if str(identity) == match[1]:
            return MAX_OUTPUT_JSON_BYTES if match[2] == "output" else MAX_DRAFT_BYTES
    raise GenerationError("ARTIFACT_NAME_NOT_ALLOWED")


def _output(output: GenerationOutput, run_id: UUID, spec_sha256: str) -> GenerationOutput:
    # Reparse even an existing model: model_copy/model_construct bypass validation.
    validated = GenerationOutput.model_validate_json(_canonical_model(output))
    if validated.run_id != run_id or validated.recovery_spec_sha256 != spec_sha256:
        raise GenerationError("CANDIDATE_BINDING_MISMATCH")
    for source in validated.files:
        safe_relative_path(source.path)
        if source.path.endswith(".py"):
            try:
                ast.parse(source.content_utf8, filename=source.path, mode="exec")
            except (SyntaxError, ValueError, RecursionError):
                raise GenerationError("CANDIDATE_PYTHON_SYNTAX") from None
    return validated


def _file_matrix(files: list[ManifestFile]) -> bytes:
    return json_bytes([file.model_dump(mode="json") for file in sorted(files, key=lambda f: f.path)])


def _exact_candidate_tree(root: Path) -> None:
    expected_files = {*GENERATED_PATHS, "output.json", "draft.json"}
    directories = {Path(".")}
    for name in expected_files:
        directories.update(Path(name).parents)
    for relative in sorted(directories, key=lambda item: len(item.parts)):
        directory = _directory_safe(root / relative)
        expected_names = {
            Path(name).name for name in expected_files if Path(name).parent == relative
        } | {
            child.name for child in directories if child != Path(".") and child.parent == relative
        }
        names: set[str] = set()
        for entry in directory.iterdir():
            names.add(entry.name)
            if len(names) > len(expected_names):
                raise GenerationError("CANDIDATE_TREE_MISMATCH")
        if names != expected_names:
            raise GenerationError("CANDIDATE_TREE_MISMATCH")
    for name in expected_files:
        _regular_safe((root / name).lstat())


class ArtifactStore:
    """One new job directory per instance; failed/partial artifacts are preserved."""

    def __init__(self, root: Path, run_id: UUID, job_id: UUID) -> None:
        self._read_only = False
        if not isinstance(run_id, UUID) or not isinstance(job_id, UUID):
            raise GenerationError("INVALID_ARTIFACT_IDENTITY")
        try:
            self.root = _directory_safe(root, create=True)
            self.run_id, self.job_id = run_id, job_id
            run_path = _directory_safe(self.root / str(run_id), create=True)
            self.path = run_path / str(job_id)
            try:
                self.path.mkdir(mode=0o700)
            except FileExistsError:
                raise GenerationError("JOB_ALREADY_EXISTS") from None
            _directory_safe(self.path)
            self._identities = [
                (path, _directory_identity(path)) for path in (self.root, run_path, self.path)
            ]
        except GenerationError:
            raise
        except (OSError, ValueError, TypeError):
            raise GenerationError("ARTIFACT_STORAGE_ERROR") from None

    @classmethod
    def open_existing(cls, root: Path, run_id: UUID, job_id: UUID) -> ArtifactStore:
        """Validate an existing job without creating or changing any directory."""
        if not isinstance(run_id, UUID) or not isinstance(job_id, UUID):
            raise GenerationError("INVALID_ARTIFACT_IDENTITY")
        try:
            instance = cls.__new__(cls)
            instance._read_only = True
            instance.root = _directory_safe(root)
            instance.run_id, instance.job_id = run_id, job_id
            run_path = _directory_safe(instance.root / str(run_id))
            instance.path = _directory_safe(run_path / str(job_id))
            instance._identities = [
                (path, _directory_identity(path))
                for path in (instance.root, run_path, instance.path)
            ]
            instance._check()
            return instance
        except GenerationError:
            raise
        except (OSError, ValueError, TypeError):
            raise GenerationError("ARTIFACT_STORAGE_ERROR") from None

    def _check(self) -> None:
        for path, expected in self._identities:
            _directory_safe(path)
            if _directory_identity(path) != expected:
                raise GenerationError("ARTIFACT_CHANGED")

    def write_json(self, name: str, value: BaseModel | dict[str, Any]) -> str:
        if self._read_only:
            raise GenerationError("ARTIFACT_READ_ONLY")
        try:
            limit = _json_name(name)
            content = _canonical_model(value) if isinstance(value, BaseModel) else json_bytes(value)
            if not isinstance(value, BaseModel | dict) or len(content) > limit:
                raise GenerationError("ARTIFACT_SIZE_LIMIT")
            self._check()
            _write_file(self.path / name, content)
            self._check()
            return digest(content)
        except GenerationError:
            raise
        except (OSError, ValueError, TypeError, RecursionError):
            raise GenerationError("ARTIFACT_STORAGE_ERROR") from None

    def freeze_test_plan(self, plan: TestPlan) -> str:
        if self._read_only:
            raise GenerationError("ARTIFACT_READ_ONLY")
        try:
            validated = TestPlan.model_validate_json(_canonical_model(plan))
            if validated.run_id != self.run_id:
                raise GenerationError("TEST_PLAN_BINDING_MISMATCH")
            return self.write_json("tests_generated/test_plan.json", validated)
        except GenerationError:
            raise
        except (OSError, ValueError, TypeError, RecursionError):
            raise GenerationError("INVALID_TEST_PLAN") from None

    def freeze_candidate(
        self,
        output: GenerationOutput,
        attempt: int,
        spec_sha256: str,
        catalog_sha256: str,
        model_call_id: UUID,
        mode: Mode,
        now: datetime,
    ) -> CandidateDraft:
        if self._read_only:
            raise GenerationError("ARTIFACT_READ_ONLY")
        try:
            validated = _output(output, self.run_id, spec_sha256)
            candidate_id = uuid4()
            files = [
                ManifestFile(path=source.path, sha256=digest(raw), bytes=len(raw))
                for source in sorted(validated.files, key=lambda item: item.path)
                for raw in [source.content_utf8.encode("utf-8")]
            ]
            draft = CandidateDraft(
                job_id=self.job_id,
                candidate_id=candidate_id,
                run_id=self.run_id,
                attempt=attempt,
                spec_sha256=spec_sha256,
                catalog_sha256=catalog_sha256,
                generation_output_sha256=digest(canonical_bytes(validated)),
                files=files,
                candidate_sha256=digest(_file_matrix(files)),
                model_call_id=model_call_id,
                mode=mode,
                created_at=now,
            )
            self._check()
            candidates = _directory_safe(self.path / "candidates", create=True)
            destination = candidates / str(candidate_id)
            destination.mkdir(mode=0o700)
            self.write_json(f"candidates/{candidate_id}/output.json", validated)
            for source in validated.files:
                self._check()
                _write_file(destination / source.path, source.content_utf8.encode("utf-8"))
            for descriptor in files:
                raw = _read_file(destination / descriptor.path, MAX_SOURCE_BYTES)
                if len(raw) != descriptor.bytes or not hmac.compare_digest(digest(raw), descriptor.sha256):
                    raise GenerationError("CANDIDATE_HASH_MISMATCH")
            self.write_json(f"candidates/{candidate_id}/draft.json", draft)
            return self.verify_candidate(candidate_id)
        except GenerationError:
            raise
        except (OSError, ValueError, TypeError, RecursionError):
            raise GenerationError("INVALID_CANDIDATE") from None

    def verify_candidate(self, candidate_id: UUID) -> CandidateDraft:
        try:
            if not isinstance(candidate_id, UUID):
                raise GenerationError("INVALID_ARTIFACT_IDENTITY")
            self._check()
            destination = _directory_safe(self.path / "candidates" / str(candidate_id))
            _exact_candidate_tree(destination)
            raw_draft = _read_file(destination / "draft.json", MAX_DRAFT_BYTES)
            draft = CandidateDraft.model_validate_json(json_bytes(_json(raw_draft)))
            if (draft.run_id, draft.job_id, draft.candidate_id) != (
                self.run_id, self.job_id, candidate_id
            ):
                raise GenerationError("CANDIDATE_BINDING_MISMATCH")
            raw_output = _read_file(destination / "output.json", MAX_OUTPUT_JSON_BYTES)
            output = GenerationOutput.model_validate_json(json_bytes(_json(raw_output)))
            output = _output(output, self.run_id, draft.spec_sha256)
            if not hmac.compare_digest(digest(raw_output), draft.generation_output_sha256):
                raise GenerationError("CANDIDATE_HASH_MISMATCH")
            expected_files = []
            for source in sorted(output.files, key=lambda item: item.path):
                raw = _read_file(destination / source.path, MAX_SOURCE_BYTES)
                if raw != source.content_utf8.encode("utf-8"):
                    raise GenerationError("CANDIDATE_HASH_MISMATCH")
                expected_files.append(ManifestFile(path=source.path, sha256=digest(raw), bytes=len(raw)))
            if draft.files != expected_files or not hmac.compare_digest(
                digest(_file_matrix(expected_files)), draft.candidate_sha256
            ):
                raise GenerationError("CANDIDATE_HASH_MISMATCH")
            _exact_candidate_tree(destination)
            self._check()
            return draft
        except GenerationError:
            raise
        except (OSError, ValueError, TypeError, RecursionError):
            raise GenerationError("INVALID_CANDIDATE") from None


def load_recorded_exchange(path: Path) -> RecordedExchange:
    """Read one inert recording; LIVE origin/exact input are adapter checks."""
    try:
        raw = _read_file(path, MAX_EXCHANGE_BYTES)
        return RecordedExchange.model_validate_json(json_bytes(_json(raw)))
    except GenerationError:
        raise
    except (OSError, ValueError, TypeError, RecursionError):
        raise GenerationError("INVALID_RECORDED_EXCHANGE") from None
