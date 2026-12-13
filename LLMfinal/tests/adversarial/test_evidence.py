"""Adversarial evidence packs cannot escape paths or pass declared hashes alone."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from apps.control_plane import evidence
from apps.control_plane.evidence import (
    EvidenceCollector,
    EvidenceValidationError,
    verify_registered_bundle,
)

pytestmark = pytest.mark.phase3
ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 16, 12, tzinfo=UTC)


@pytest.fixture
def source(tmp_path: Path) -> Path:
    directory = tmp_path / "source"
    directory.mkdir()
    for path in (ROOT / "evidence/dev_a").iterdir():
        (directory / path.name).write_bytes(path.read_bytes())
    return directory


def save_manifest(source: Path, value: dict[str, object]) -> None:
    value = dict(value)
    value.pop("bundle_sha256", None)
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    value["bundle_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    (source / "manifest.json").write_text(json.dumps(value), encoding="utf-8")


def manifest(source: Path):  # type: ignore[no-untyped-def]
    return json.loads((source / "manifest.json").read_text("utf-8"))


def collect(source: Path, tmp_path: Path):  # type: ignore[no-untyped-def]
    return EvidenceCollector().collect(source, uuid4(), uuid4(), tmp_path / "registry", NOW)


@pytest.mark.parametrize("name", ["service.md", "catalog.json", "schema.sql", "manifest.json"])
def test_missing_file_is_rejected(source: Path, tmp_path: Path, name: str) -> None:
    (source / name).unlink()
    with pytest.raises(EvidenceValidationError):
        collect(source, tmp_path)
    assert not (tmp_path / "registry").exists()


@pytest.mark.parametrize("name", ["extra.py", "Service.md", "notes.txt"])
def test_extra_file_is_not_silently_scanned(source: Path, tmp_path: Path, name: str) -> None:
    (source / name).write_text("unapproved evidence", encoding="utf-8")
    with pytest.raises(EvidenceValidationError) as error:
        collect(source, tmp_path)
    # On case-insensitive NTFS, Service.md replaces the existing service.md
    # rather than creating a second entry. Both outcomes must be rejected.
    replaced = name == "Service.md" and name not in {path.name for path in source.iterdir()}
    assert error.value.code == ("ARTIFACT_HASH_MISMATCH" if replaced else "EVIDENCE_LAYOUT")


def test_source_placeholder_is_only_ignored_when_empty(source: Path, tmp_path: Path) -> None:
    (source / ".gitkeep").write_text("hidden instructions", encoding="utf-8")
    with pytest.raises(EvidenceValidationError) as error:
        collect(source, tmp_path)
    assert error.value.code == "EVIDENCE_LAYOUT"


@pytest.mark.parametrize(
    "path",
    [
        "../outside.md",
        "/outside.md",
        "C:/outside.md",
        "\\\\server\\share\\outside.md",
        "..\\outside.md",
        "service.md:stream",
        "./service.md",
        "sub//service.md",
        "Service.md",
    ],
)
def test_manifest_paths_are_never_used_as_arbitrary_read_paths(
    source: Path, tmp_path: Path, path: str
) -> None:
    outside = tmp_path / "outside.md"
    outside.write_text("must not be collected", encoding="utf-8")
    value = manifest(source)
    value["artifacts"][0]["relative_path"] = path
    save_manifest(source, value)
    with pytest.raises(EvidenceValidationError):
        collect(source, tmp_path)
    assert outside.read_text("utf-8") == "must not be collected"
    assert not (tmp_path / "registry").exists()


def test_extra_manifest_artifact_is_rejected(source: Path, tmp_path: Path) -> None:
    value = manifest(source)
    item = dict(
        value["artifacts"][0],
        artifact_id=str(uuid4()),
        kind="log_sample",
        relative_path="notes.txt",
        media_type="text/plain",
    )
    value["artifacts"].append(item)
    save_manifest(source, value)
    with pytest.raises(EvidenceValidationError):
        collect(source, tmp_path)


@pytest.mark.parametrize(
    ("field", "value"), [("kind", "log_sample"), ("media_type", "text/plain"), ("trust", "trusted")]
)
def test_manifest_type_and_trust_cannot_override_policy(
    source: Path, tmp_path: Path, field: str, value: str
) -> None:
    payload = manifest(source)
    payload["artifacts"][0][field] = value
    save_manifest(source, payload)
    with pytest.raises(EvidenceValidationError):
        collect(source, tmp_path)


def test_source_manifest_hash_must_match_its_real_json(source: Path, tmp_path: Path) -> None:
    payload = manifest(source)
    payload["bundle_sha256"] = "0" * 64
    (source / "manifest.json").write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(EvidenceValidationError) as error:
        collect(source, tmp_path)
    assert error.value.code == "MANIFEST_HASH_MISMATCH"


def test_duplicate_json_keys_are_not_last_value_wins(source: Path, tmp_path: Path) -> None:
    raw = (source / "manifest.json").read_text("utf-8")
    (source / "manifest.json").write_text(
        '{"schema_version":"1.0",' + raw.lstrip()[1:], encoding="utf-8"
    )
    with pytest.raises(EvidenceValidationError) as error:
        collect(source, tmp_path)
    assert error.value.code == "INVALID_MANIFEST"


@pytest.mark.parametrize("field", ["sha256", "bytes"])
def test_declared_hash_and_byte_count_are_verified(
    source: Path, tmp_path: Path, field: str
) -> None:
    payload = manifest(source)
    payload["artifacts"][0][field] = "0" * 64 if field == "sha256" else 1
    save_manifest(source, payload)
    with pytest.raises(EvidenceValidationError) as error:
        collect(source, tmp_path)
    assert error.value.code == "ARTIFACT_HASH_MISMATCH"


@pytest.mark.parametrize("data", [b"\xffinvalid UTF-8", b"binary\x00content"])
def test_binary_content_is_not_accepted_as_text(source: Path, tmp_path: Path, data: bytes) -> None:
    (source / "service.md").write_bytes(data)
    payload = manifest(source)
    payload["artifacts"][0]["bytes"] = len(data)
    payload["artifacts"][0]["sha256"] = hashlib.sha256(data).hexdigest()
    save_manifest(source, payload)
    with pytest.raises(EvidenceValidationError) as error:
        collect(source, tmp_path)
    assert error.value.code == "INVALID_ENCODING"


def test_actual_file_size_is_bounded_even_when_metadata_claims_less(
    source: Path, tmp_path: Path
) -> None:
    (source / "service.md").write_bytes(b"a" * (evidence.MAX_ARTIFACT_BYTES + 1))
    with pytest.raises(EvidenceValidationError) as error:
        collect(source, tmp_path)
    assert error.value.code == "EVIDENCE_SIZE"


def test_catalog_version_must_match_the_declared_artifact(source: Path, tmp_path: Path) -> None:
    payload = manifest(source)
    payload["artifacts"][1]["catalog_version"] = "different_version"
    save_manifest(source, payload)
    with pytest.raises(EvidenceValidationError) as error:
        collect(source, tmp_path)
    assert error.value.code == "CATALOG_VERSION_MISMATCH"


@pytest.mark.parametrize("seconds", [-86401, 31])
def test_catalog_internal_timestamp_is_checked_separately(
    source: Path, tmp_path: Path, seconds: int
) -> None:
    catalog = json.loads((source / "catalog.json").read_text("utf-8"))
    catalog["captured_at"] = (NOW + timedelta(seconds=seconds)).isoformat()
    data = json.dumps(catalog).encode("utf-8")
    (source / "catalog.json").write_bytes(data)
    payload = manifest(source)
    payload["artifacts"][1]["bytes"] = len(data)
    payload["artifacts"][1]["sha256"] = hashlib.sha256(data).hexdigest()
    save_manifest(source, payload)
    with pytest.raises(EvidenceValidationError) as error:
        collect(source, tmp_path)
    assert error.value.code == ("STALE_EVIDENCE" if seconds < 0 else "FUTURE_EVIDENCE")


def test_future_artifact_capture_is_rejected(source: Path, tmp_path: Path) -> None:
    payload = manifest(source)
    payload["artifacts"][0]["captured_at"] = (NOW + timedelta(seconds=31)).isoformat()
    save_manifest(source, payload)
    with pytest.raises(EvidenceValidationError) as error:
        collect(source, tmp_path)
    assert error.value.code == "FUTURE_EVIDENCE"


def test_actual_symlink_file_is_rejected(source: Path, tmp_path: Path) -> None:
    target = tmp_path / "outside.md"
    target.write_bytes((source / "service.md").read_bytes())
    (source / "service.md").unlink()
    os.symlink(target, source / "service.md")
    with pytest.raises(EvidenceValidationError) as error:
        collect(source, tmp_path)
    assert error.value.code == "UNSAFE_FILE"


def test_actual_hardlink_file_is_rejected(source: Path, tmp_path: Path) -> None:
    target = tmp_path / "outside.md"
    target.write_bytes((source / "service.md").read_bytes())
    (source / "service.md").unlink()
    os.link(target, source / "service.md")
    with pytest.raises(EvidenceValidationError) as error:
        collect(source, tmp_path)
    assert error.value.code == "HARDLINK_FORBIDDEN"


def test_directory_symlink_and_symlink_ancestor_are_rejected(source: Path, tmp_path: Path) -> None:
    direct = tmp_path / "source-link"
    os.symlink(source, direct, target_is_directory=True)
    with pytest.raises(EvidenceValidationError) as error:
        collect(direct, tmp_path)
    assert error.value.code == "UNSAFE_PATH"
    ancestor = tmp_path / "ancestor-link"
    os.symlink(tmp_path, ancestor, target_is_directory=True)
    with pytest.raises(EvidenceValidationError) as error:
        collect(ancestor / "source", tmp_path)
    assert error.value.code == "UNSAFE_PATH"


def test_windows_reparse_file_flag_is_denied_even_without_symlink_mode(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = Path.lstat
    target = source / "service.md"

    def lstat(path: Path):  # type: ignore[no-untyped-def]
        value = original(path)
        if path == target:
            return SimpleNamespace(
                st_mode=value.st_mode, st_nlink=value.st_nlink, st_file_attributes=0x400
            )
        return value

    monkeypatch.setattr(Path, "lstat", lstat)
    with pytest.raises(EvidenceValidationError) as error:
        collect(source, tmp_path)
    assert error.value.code == "UNSAFE_FILE"


def test_open_time_file_replacement_is_detected(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = os.open
    target = source / "service.md"
    changed = False

    def racing_open(path, *args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal changed
        if Path(path) == target and not changed:
            changed = True
            target.write_bytes(target.read_bytes() + b"changed")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", racing_open)
    with pytest.raises(EvidenceValidationError) as error:
        collect(source, tmp_path)
    assert changed and error.value.code == "EVIDENCE_CHANGED"


def test_registered_bytes_are_recomputed_and_manifest_hash_is_pinned(
    source: Path, tmp_path: Path
) -> None:
    run, incident, registry = uuid4(), uuid4(), tmp_path / "registry"
    frozen = EvidenceCollector().collect(source, incident, run, registry, NOW)
    folder = registry / str(run)
    (folder / "service.md").write_text("tampered", encoding="utf-8")
    assert not verify_registered_bundle(registry, run, frozen.bundle_sha256, incident, NOW)
    payload = manifest(folder)
    payload["artifacts"][0]["bytes"] = len(b"tampered")
    payload["artifacts"][0]["sha256"] = hashlib.sha256(b"tampered").hexdigest()
    save_manifest(folder, payload)
    assert not verify_registered_bundle(registry, run, frozen.bundle_sha256, incident, NOW)


def test_registry_run_directory_symlink_is_not_trusted(source: Path, tmp_path: Path) -> None:
    run, registry = uuid4(), tmp_path / "registry"
    frozen = EvidenceCollector().collect(source, uuid4(), run, registry, NOW)
    other = uuid4()
    os.symlink(registry / str(run), registry / str(other), target_is_directory=True)
    assert not verify_registered_bundle(registry, other, frozen.bundle_sha256, now=NOW)
