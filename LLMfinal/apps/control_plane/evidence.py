"""Bounded, inert evidence collection into a write-once per-run registry.

The collector does not authenticate the truth of source documents. It checks
declared bytes, freshness and the fixed layout, and never executes their content.
Registry files are rehashed before use; the same OS user/admin can still replace
them. No filesystem checks here claim a complete boundary against that adversary,
especially on Windows where Python has no directory-relative open primitive.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn
from uuid import UUID, uuid4

from packages.contracts.models import EvidenceBundle
from packages.contracts.ordering import load_catalog_json

MAX_ARTIFACT_BYTES = 1_048_576
MAX_BUNDLE_BYTES = 5_242_880
MAX_MANIFEST_BYTES = 131_072
MAX_AGE_SECONDS = 7 * 86400
FUTURE_TOLERANCE_SECONDS = 30
ARTIFACTS = {
    "service.md": ("service_spec", "text/markdown"),
    "catalog.json": ("catalog", "application/json"),
    "schema.sql": ("db_schema", "application/sql"),
}
FILES = frozenset((*ARTIFACTS, "manifest.json"))


class EvidenceValidationError(ValueError):
    """A deterministic public reason, without document contents or local paths."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> NoReturn:
    raise EvidenceValidationError(code, message)


def _now(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        _fail("INVALID_CLOCK", "An aware clock is required")
    return value.astimezone(UTC)


def _age_limit(value: int) -> int:
    if type(value) is not int or not 1 <= value <= MAX_AGE_SECONDS:
        _fail("INVALID_FRESHNESS_POLICY", "Evidence age must be within one second and seven days")
    return value


def _uuid(value: UUID) -> UUID:
    if not isinstance(value, UUID):
        _fail("INVALID_IDENTITY", "A typed UUID identity is required")
    return value


def _fresh(stamp: datetime, now: datetime, max_age: int) -> None:
    age = (now - stamp).total_seconds()
    if age < -FUTURE_TOLERANCE_SECONDS:
        _fail("FUTURE_EVIDENCE", "Evidence timestamp is in the future")
    if age > max_age:
        _fail("STALE_EVIDENCE", "Evidence exceeds its freshness limit")


def _reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _directory(path: Path, *, create: bool = False) -> Path:
    raw = os.fspath(path)
    if raw.startswith(("\\\\", "//")) or ".." in path.parts:
        _fail("UNSAFE_PATH", "Only explicit local directory paths are permitted")
    candidate = Path(os.path.abspath(path))
    for parent in reversed((candidate, *candidate.parents)):
        try:
            info = parent.lstat()
        except FileNotFoundError:
            if create:
                continue
            _fail("MISSING_DIRECTORY", "Evidence directory is missing")
        if stat.S_ISLNK(info.st_mode) or _reparse(info) or not stat.S_ISDIR(info.st_mode):
            _fail("UNSAFE_PATH", "Directory links and reparse points are forbidden")
    if create:
        candidate.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Recheck after creation and do not silently resolve a link introduced above.
    for parent in (candidate, *candidate.parents):
        info = parent.lstat()
        if stat.S_ISLNK(info.st_mode) or _reparse(info) or not stat.S_ISDIR(info.st_mode):
            _fail("UNSAFE_PATH", "Directory links and reparse points are forbidden")
    resolved = candidate.resolve(strict=True)
    if resolved != candidate:
        _fail("UNSAFE_PATH", "Directory resolution changed the approved path")
    return candidate


def _identity(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _regular(info: os.stat_result) -> None:
    if stat.S_ISLNK(info.st_mode) or _reparse(info) or not stat.S_ISREG(info.st_mode):
        _fail("UNSAFE_FILE", "Only regular non-reparse files are allowed")
    if info.st_nlink != 1:
        _fail("HARDLINK_FORBIDDEN", "Hard-linked evidence is forbidden")


def _read(root: Path, name: str, limit: int) -> bytes:
    if name not in FILES:
        _fail("UNSAFE_FILE", "Evidence filename is not allowlisted")
    _directory(root)
    target = root / name
    before = target.lstat()
    _regular(before)
    if not 0 < before.st_size <= limit:
        _fail("EVIDENCE_SIZE", "Evidence size is outside the limit")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    directory_fd: int | None = None
    file_fd: int | None = None
    try:
        if os.open in os.supports_dir_fd:
            directory_fd = os.open(
                root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
            )
            file_fd = os.open(name, flags, dir_fd=directory_fd)
        else:
            file_fd = os.open(target, flags)
        opened = os.fstat(file_fd)
        _regular(opened)
        if _identity(before) != _identity(opened):
            _fail("EVIDENCE_CHANGED", "Evidence changed while being opened")
        chunks: list[bytes] = []
        total = 0
        while total <= limit:
            chunk = os.read(file_fd, min(65_536, limit + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        after_fd = os.fstat(file_fd)
        after_path = target.lstat()
        _regular(after_fd)
        _regular(after_path)
        if any(_identity(value) != _identity(before) for value in (after_fd, after_path)):
            _fail("EVIDENCE_CHANGED", "Evidence changed while being read")
        if total > limit or total != before.st_size:
            _fail("EVIDENCE_SIZE", "Evidence size changed or exceeded the limit")
        _directory(root)
        if directory_fd is not None:
            opened_root, current_root = os.fstat(directory_fd), root.lstat()
            if (opened_root.st_dev, opened_root.st_ino) != (
                current_root.st_dev,
                current_root.st_ino,
            ):
                _fail("EVIDENCE_CHANGED", "Evidence directory changed during the read")
        content = b"".join(chunks)
        try:
            decoded = content.decode("utf-8")
        except UnicodeError as error:
            raise EvidenceValidationError("INVALID_ENCODING", "Evidence must be UTF-8") from error
        if "\x00" in decoded:
            _fail("INVALID_ENCODING", "Binary evidence is outside the text-only profile")
        return content
    finally:
        if file_fd is not None:
            os.close(file_fd)
        if directory_fd is not None:
            os.close(directory_fd)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            _fail("INVALID_MANIFEST", "Duplicate JSON keys are forbidden")
        value[key] = item
    return value


def _nonfinite(_value: str) -> None:
    _fail("INVALID_MANIFEST", "Nonfinite JSON values are forbidden")


def _hash(value: dict[str, Any]) -> str:
    canonical = json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _manifest(raw: bytes) -> EvidenceBundle:
    value = json.loads(raw, object_pairs_hook=_unique, parse_constant=_nonfinite)
    if not isinstance(value, dict):
        _fail("INVALID_MANIFEST", "Evidence manifest must be an object")
    bundle = EvidenceBundle.model_validate_json(json.dumps(value, allow_nan=False))
    without_hash = dict(value)
    without_hash.pop("bundle_sha256")
    if not hmac.compare_digest(bundle.bundle_sha256, _hash(without_hash)):
        _fail("MANIFEST_HASH_MISMATCH", "Evidence manifest hash differs")
    return bundle


def _layout(root: Path, source_placeholder: bool) -> None:
    names: set[str] = set()
    for entry in root.iterdir():
        names.add(entry.name)
        if len(names) > len(FILES) + int(source_placeholder):
            _fail("EVIDENCE_LAYOUT", "Evidence contains unapproved directory entries")
    if source_placeholder and ".gitkeep" in names:
        placeholder = (root / ".gitkeep").lstat()
        _regular(placeholder)
        if placeholder.st_size != 0:
            _fail("EVIDENCE_LAYOUT", "The optional source placeholder must be empty")
        names.remove(".gitkeep")
    if names != FILES:
        _fail("EVIDENCE_LAYOUT", "Exactly three fixed artifacts and one manifest are required")


def _validate(
    root: Path, now: datetime, max_age: int, *, source_placeholder: bool = False
) -> tuple[EvidenceBundle, dict[str, bytes]]:
    _layout(root, source_placeholder)
    bundle = _manifest(_read(root, "manifest.json", MAX_MANIFEST_BYTES))
    _fresh(bundle.collected_at, now, max_age)
    declared = {artifact.relative_path: artifact for artifact in bundle.artifacts}
    if len(bundle.artifacts) != 3 or set(declared) != set(ARTIFACTS):
        _fail("EVIDENCE_LAYOUT", "The text-only artifact allowlist must match exactly")
    content: dict[str, bytes] = {}
    for name, (kind, media_type) in ARTIFACTS.items():
        artifact = declared[name]
        if (artifact.kind, artifact.media_type) != (kind, media_type):
            _fail("EVIDENCE_TYPE", "Evidence kind and MIME do not match the fixed path")
        _fresh(artifact.captured_at, now, max_age)
        if (artifact.captured_at - bundle.collected_at).total_seconds() > FUTURE_TOLERANCE_SECONDS:
            _fail("EVIDENCE_TIMESTAMP", "Artifact capture follows the declared collection")
        data = _read(root, name, MAX_ARTIFACT_BYTES)
        if len(data) != artifact.bytes or not hmac.compare_digest(
            hashlib.sha256(data).hexdigest(), artifact.sha256
        ):
            _fail("ARTIFACT_HASH_MISMATCH", "Evidence bytes or hash differ")
        content[name] = data
    if sum(map(len, content.values())) > MAX_BUNDLE_BYTES:
        _fail("EVIDENCE_SIZE", "Evidence bundle exceeds the total byte limit")
    catalog = load_catalog_json(content["catalog.json"].decode("utf-8"))
    _fresh(catalog.captured_at, now, max_age)
    if declared["catalog.json"].catalog_version != catalog.catalog_version:
        _fail("CATALOG_VERSION_MISMATCH", "Catalog version differs from its evidence metadata")
    if any(a.catalog_version not in {None, catalog.catalog_version} for a in bundle.artifacts):
        _fail("CATALOG_VERSION_MISMATCH", "Evidence refers to a conflicting catalog version")
    _layout(root, source_placeholder)
    return bundle, content


def _write(path: Path, data: bytes) -> None:
    root = _directory(path.parent)
    if path.name not in FILES:
        _fail("UNSAFE_FILE", "Registry filename is not allowlisted")
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    directory_fd: int | None = None
    try:
        if os.open in os.supports_dir_fd:
            directory_fd = os.open(
                root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
            )
            descriptor = os.open(path.name, flags, 0o600, dir_fd=directory_fd)
        else:
            descriptor = os.open(path, flags, 0o600)
        with os.fdopen(descriptor, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        _directory(root)
        if directory_fd is not None:
            opened_root, current_root = os.fstat(directory_fd), root.lstat()
            if (opened_root.st_dev, opened_root.st_ino) != (
                current_root.st_dev,
                current_root.st_ino,
            ):
                _fail("REGISTRY_CHANGED", "Registry directory changed during the write")
    finally:
        if directory_fd is not None:
            os.close(directory_fd)


class EvidenceCollector:
    """Verify inert text evidence, then publish a new incident-bound bundle last."""

    def collect(
        self,
        source_root: Path,
        incident_id: UUID,
        run_id: UUID,
        registry_root: Path,
        now: datetime,
        max_age_seconds: int = 86400,
    ) -> EvidenceBundle:
        instant, limit = _now(now), _age_limit(max_age_seconds)
        _uuid(incident_id)
        _uuid(run_id)
        try:
            source = _directory(source_root)
            # Repository packs may retain their empty scaffolding marker. It is
            # neither evidence nor copied into the frozen run.
            original, content = _validate(source, instant, limit, source_placeholder=True)
            requested_registry = Path(os.path.abspath(registry_root))
            if requested_registry == source or requested_registry.is_relative_to(source):
                _fail("UNSAFE_REGISTRY", "Registry must be outside the evidence source")
            registry = _directory(registry_root, create=True)
            destination = registry / str(run_id)
            try:
                destination.mkdir(mode=0o700)
            except FileExistsError as error:
                raise EvidenceValidationError(
                    "RUN_ALREADY_REGISTERED", "Run evidence cannot be overwritten"
                ) from error
            _directory(destination)
            for name, data in content.items():
                _write(destination / name, data)
                if _read(destination, name, MAX_ARTIFACT_BYTES) != data:
                    _fail("REGISTRY_CHANGED", "Registry bytes differ after writing")
            frozen = original.model_copy(
                update={"incident_id": incident_id, "bundle_id": uuid4(), "collected_at": instant}
            )
            manifest = frozen.model_dump(mode="json", exclude={"bundle_sha256"})
            manifest["bundle_sha256"] = _hash(manifest)
            raw = (
                json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
                + b"\n"
            )
            _write(destination / "manifest.json", raw)
            verified, _ = _validate(destination, instant, limit)
            if verified.incident_id != incident_id:
                _fail("REGISTRY_CHANGED", "Registered incident identity differs")
            return verified
        except EvidenceValidationError:
            raise
        except (OSError, ValueError, TypeError, RecursionError) as error:
            raise EvidenceValidationError(
                "INVALID_EVIDENCE", "Evidence could not be safely collected"
            ) from error


def read_registered_bundle(
    registry_root: Path,
    run_id: UUID,
    bundle_sha256: str,
    incident_id: UUID | None = None,
    now: datetime | None = None,
    *,
    max_age_seconds: int = 86400,
) -> tuple[EvidenceBundle, dict[str, bytes]]:
    """Return the very bytes validated in this read, never a second unverified open."""
    _uuid(run_id)
    if incident_id is not None:
        _uuid(incident_id)
    if not isinstance(bundle_sha256, str) or re.fullmatch(r"[0-9a-f]{64}", bundle_sha256) is None:
        _fail("INVALID_BUNDLE_BINDING", "A canonical bundle hash is required")
    instant = _now(now if now is not None else datetime.now(UTC))
    destination = _directory(_directory(registry_root) / str(run_id))
    bundle, content = _validate(destination, instant, _age_limit(max_age_seconds))
    if not hmac.compare_digest(bundle.bundle_sha256, bundle_sha256) or (
        incident_id is not None and bundle.incident_id != incident_id
    ):
        _fail("BUNDLE_BINDING_MISMATCH", "Registered evidence identity differs")
    return bundle, content


def verify_registered_bundle(
    registry_root: Path,
    run_id: UUID,
    bundle_sha256: str,
    incident_id: UUID | None = None,
    now: datetime | None = None,
    *,
    max_age_seconds: int = 86400,
) -> bool:
    """Re-read fixed frozen bytes; a declared hash or caller path is never enough."""
    try:
        _uuid(run_id)
        if incident_id is not None:
            _uuid(incident_id)
        if (
            not isinstance(bundle_sha256, str)
            or re.fullmatch(r"[0-9a-f]{64}", bundle_sha256) is None
        ):
            return False
        instant, limit = (
            _now(now if now is not None else datetime.now(UTC)),
            _age_limit(max_age_seconds),
        )
        registry = _directory(registry_root)
        destination = _directory(registry / str(run_id))
        bundle, _ = _validate(destination, instant, limit)
        return hmac.compare_digest(bundle.bundle_sha256, bundle_sha256) and (
            incident_id is None or bundle.incident_id == incident_id
        )
    except (EvidenceValidationError, OSError, ValueError, TypeError, RecursionError):
        return False
