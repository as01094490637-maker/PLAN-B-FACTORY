"""Prepare synthetic evidence only: no model, network, credentials or source execution."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import httpx
import pytest

from apps.control_plane.evidence import EvidenceValidationError
from apps.control_plane.generation.types import GenerationError
from apps.control_plane.generation.validation import load_context
from packages.contracts.ordering import load_catalog_json
from scripts import generate_local, local_llm

pytestmark = pytest.mark.phase4
ROOT = Path(__file__).resolve().parents[2]
FILES = ("service.md", "schema.sql", "catalog.json", "manifest.json")
NOW = datetime(2026, 11, 20, 6, tzinfo=UTC)


def hashes(folder: Path) -> dict[str, str]:
    return {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in FILES}


@pytest.fixture(autouse=True)
def no_model_or_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("Evidence preparation must not start inference or network I/O")

    monkeypatch.setattr(httpx, "Client", blocked)
    monkeypatch.setattr(httpx, "AsyncClient", blocked)
    monkeypatch.setattr(subprocess, "run", blocked)
    monkeypatch.setattr(subprocess, "Popen", blocked)


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Copy fixed originals before adversarial mutations; real repository is read-only."""
    root = tmp_path / "synthetic-repository"
    for pack in ("dev_a", "dev_b"):
        destination = root / "evidence" / pack
        destination.mkdir(parents=True)
        for name in FILES:
            (destination / name).write_bytes((ROOT / "evidence" / pack / name).read_bytes())
    monkeypatch.setattr(generate_local, "ROOT", root)
    monkeypatch.setattr(local_llm, "ROOT", root)
    return root


def approved_cache(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
    model: str = generate_local.LOCAL_MODEL,
) -> tuple[str, str]:
    """Tiny authenticatable cache layout; no runtime or downloaded weights."""
    cache = repository / ".local/models"
    blobs = cache / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)

    def descriptor(raw: bytes) -> dict[str, Any]:
        sha = hashlib.sha256(raw).hexdigest()
        (blobs / ("sha256-" + sha)).write_bytes(raw)
        return {"digest": "sha256:" + sha, "size": len(raw)}

    original: dict[str, Any] = {
        "schemaVersion": 2,
        "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
        "config": descriptor(b"synthetic config"),
        "layers": [descriptor(b"synthetic weights")],
    }
    original_raw = json.dumps(original).encode("utf-8")
    distribution = hashlib.sha256(original_raw).hexdigest()
    source = descriptor(original_raw)
    source["mediaType"] = "application/vnd.docker.distribution.manifest.v2+json"
    local = {**original, "layers": [*original["layers"], source]}
    local_raw = json.dumps(local).encode("utf-8")
    family, tag = model.split(":")
    path = cache / "manifests/registry.ollama.ai/library" / family / tag
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(local_raw)
    monkeypatch.setitem(local_llm.MODEL_DIGESTS, model, distribution)
    return hashlib.sha256(local_raw).hexdigest(), distribution


@pytest.mark.parametrize("pack", ["dev_a", "dev_b"])
def test_snapshot_preserves_original_bytes_provenance_and_real_registered_context(
    repository: Path,
    tmp_path: Path,
    pack: str,
) -> None:
    source = repository / "evidence" / pack
    before = hashes(source)
    original_manifest = json.loads((source / "manifest.json").read_bytes())
    output = tmp_path / ("prepared-" + pack)
    origin = generate_local.prepare_evidence(output, pack, NOW)

    assert hashes(source) == before == origin["original_file_hashes"]
    assert json.loads((output / "evidence-origin.json").read_bytes()) == origin
    assert origin["source_kind"] == "synthetic_development_evidence"
    assert origin["generated_response_fixture_used"] is False
    assert origin["model_generated_evidence"] is False
    assert origin["source_documents_modified"] is False
    assert origin["snapshot_created_at"] == NOW.isoformat()
    assert origin["original_fixture_collected_at"] == original_manifest["collected_at"]
    assert datetime.fromisoformat(origin["original_catalog_captured_at"]) < NOW
    assert "not current service evidence" in origin["snapshot_timestamp_meaning"]
    context = load_context(
        Path(origin["registry_root"]),
        UUID(origin["run_id"]),
        origin["bundle_sha256"],
        now=NOW,
        incident_id=UUID(origin["incident_id"]),
    )
    assert context.catalog.captured_at == NOW
    assert context.catalog.catalog_version == pack + "_v1"
    assert context.catalog.sha256 == origin["catalog_sha256"]
    assert context.bundle.incident_id == UUID(origin["incident_id"])
    assert {artifact.relative_path for artifact in context.bundle.artifacts} == set(FILES[:-1])
    for name in ("service.md", "schema.sql"):
        assert context.content[name].encode("utf-8") == (source / name).read_bytes()
    assert {path.name for path in output.iterdir()} == {
        "synthetic-source",
        "evidence-registry",
        "evidence-origin.json",
    }


def test_snapshot_manifest_uses_raw_artifact_hashes_and_normalized_catalog_hash(
    repository: Path,
    tmp_path: Path,
) -> None:
    origin = generate_local.prepare_evidence(tmp_path / "prepared", "dev_a", NOW)
    source = tmp_path / "prepared" / "synthetic-source"
    manifest = json.loads((source / "manifest.json").read_bytes())
    declared_hash = manifest.pop("bundle_sha256")
    canonical = json.dumps(manifest, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    assert declared_hash == hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    for artifact in manifest["artifacts"]:
        raw = (source / artifact["relative_path"]).read_bytes()
        assert artifact["sha256"] == hashlib.sha256(raw).hexdigest()
        assert artifact["bytes"] == len(raw)
        assert datetime.fromisoformat(artifact["captured_at"]) == NOW
    catalog = load_catalog_json((source / "catalog.json").read_text("utf-8"))
    assert catalog.sha256 == origin["catalog_sha256"]


def test_invalid_pack_and_nonaware_clocks_fail_before_creating_output(
    repository: Path,
    tmp_path: Path,
) -> None:
    class Offsetless(tzinfo):
        def utcoffset(self, value: datetime | None) -> timedelta | None:
            return None

        def dst(self, value: datetime | None) -> timedelta | None:
            return None

        def tzname(self, value: datetime | None) -> str:
            return "offsetless-test-clock"

    cases = [
        ("../dev_a", NOW),
        ("dev_a", NOW.replace(tzinfo=None)),
        ("dev_a", NOW.replace(tzinfo=Offsetless())),
    ]
    for index, (pack, clock) in enumerate(cases):
        output = tmp_path / f"invalid-{index}"
        with pytest.raises(ValueError, match="INVALID_DEVELOPMENT_INPUT"):
            generate_local.prepare_evidence(output, pack, clock)
        assert not output.exists()


def test_existing_output_is_rejected_without_overwriting(
    repository: Path,
    tmp_path: Path,
) -> None:
    output = tmp_path / "existing"
    output.mkdir()
    sentinel = output / "keep.txt"
    sentinel.write_bytes(b"preserve existing user files")
    with pytest.raises(FileExistsError):
        generate_local.prepare_evidence(output, "dev_a", NOW)
    assert sentinel.read_bytes() == b"preserve existing user files"
    assert {path.name for path in output.iterdir()} == {"keep.txt"}


@pytest.mark.parametrize("tamper", ["artifact", "manifest"])
def test_corrupt_original_cannot_be_rehashed_into_valid_fresh_evidence(
    repository: Path,
    tmp_path: Path,
    tamper: str,
) -> None:
    source = repository / "evidence" / "dev_a"
    if tamper == "artifact":
        with (source / "service.md").open("ab") as target:
            target.write(b"\nUnverified addition")
    else:
        value = json.loads((source / "manifest.json").read_bytes())
        value["bundle_sha256"] = "0" * 64
        (source / "manifest.json").write_text(json.dumps(value), encoding="utf-8")
    output = tmp_path / "rejected"
    with pytest.raises(EvidenceValidationError) as error:
        generate_local.prepare_evidence(output, "dev_a", NOW)
    assert error.value.code == (
        "ARTIFACT_HASH_MISMATCH" if tamper == "artifact" else "MANIFEST_HASH_MISMATCH"
    )
    assert not output.exists()


def test_hardlinked_original_is_rejected_before_reading_or_snapshotting(
    repository: Path,
    tmp_path: Path,
) -> None:
    source = repository / "evidence" / "dev_a" / "service.md"
    os.link(source, tmp_path / "shared-link")
    with pytest.raises(EvidenceValidationError) as error:
        generate_local.prepare_evidence(tmp_path / "rejected", "dev_a", NOW)
    assert error.value.code == "HARDLINK_FORBIDDEN"


def test_original_artifact_kinds_must_match_fixed_paths_even_with_valid_manifest_hash(
    repository: Path,
    tmp_path: Path,
) -> None:
    source = repository / "evidence" / "dev_a"
    manifest = json.loads((source / "manifest.json").read_bytes())
    for item in manifest["artifacts"]:
        if item["relative_path"] == "service.md":
            item["kind"] = "catalog"
        elif item["relative_path"] == "catalog.json":
            item["kind"] = "service_spec"
    manifest.pop("bundle_sha256")
    raw = json.dumps(manifest, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    manifest["bundle_sha256"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    (source / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(EvidenceValidationError) as error:
        generate_local.prepare_evidence(tmp_path / "rejected", "dev_a", NOW)
    assert error.value.code == "EVIDENCE_TYPE"


def test_source_directory_symlink_is_rejected_even_inside_approved_evidence_root(
    repository: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alias = tmp_path / "alias-repository"
    actual_pack = alias / "evidence" / "dev_b"
    actual_pack.mkdir(parents=True)
    for name in FILES:
        (actual_pack / name).write_bytes((repository / "evidence" / "dev_b" / name).read_bytes())
    (alias / "evidence" / "dev_a").symlink_to(actual_pack, target_is_directory=True)
    monkeypatch.setattr(generate_local, "ROOT", alias)
    with pytest.raises(EvidenceValidationError) as error:
        generate_local.prepare_evidence(tmp_path / "rejected", "dev_a", NOW)
    assert error.value.code == "UNSAFE_PATH"


def test_windows_reparse_flag_on_original_file_is_rejected(
    repository: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = repository / "evidence" / "dev_a" / "service.md"
    lstat = Path.lstat

    def reported_reparse(path: Path) -> os.stat_result:
        value = lstat(path)
        if path == target:
            return cast(
                os.stat_result,
                SimpleNamespace(
                    st_mode=value.st_mode,
                    st_nlink=value.st_nlink,
                    st_file_attributes=0x400,
                ),
            )
        return value

    monkeypatch.setattr(Path, "lstat", reported_reparse)
    with pytest.raises(EvidenceValidationError) as error:
        generate_local.prepare_evidence(tmp_path / "rejected", "dev_a", NOW)
    assert error.value.code == "UNSAFE_FILE"


def test_frozen_registry_is_separate_from_source_and_tampering_blocks_loading(
    repository: Path,
    tmp_path: Path,
) -> None:
    output = tmp_path / "prepared"
    origin = generate_local.prepare_evidence(output, "dev_a", NOW)
    (output / "synthetic-source" / "service.md").write_text(
        "Changed synthetic source", encoding="utf-8"
    )
    context = load_context(
        Path(origin["registry_root"]),
        UUID(origin["run_id"]),
        origin["bundle_sha256"],
        now=NOW,
    )
    assert "Changed synthetic source" not in context.content["service.md"]
    frozen = Path(origin["registry_root"]) / origin["run_id"] / "service.md"
    frozen.write_text("Tampered frozen registry", encoding="utf-8")
    with pytest.raises(GenerationError, match="INVALID_REGISTERED_EVIDENCE"):
        load_context(
            Path(origin["registry_root"]),
            UUID(origin["run_id"]),
            origin["bundle_sha256"],
            now=NOW,
        )


@pytest.mark.parametrize("exit_code", [0, 1])
def test_cli_wrapper_pins_recommended_weights_and_preserves_subprocess_result(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    exit_code: int,
) -> None:
    verified_local_digest, distribution_digest = approved_cache(repository, monkeypatch)
    assert verified_local_digest != distribution_digest
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-never-inherit")
    monkeypatch.setenv("HTTPS_PROXY", "http://example.invalid")
    seen: list[list[str]] = []

    def child(command: list[str], **options: Any) -> SimpleNamespace:
        seen.append(command)
        assert command[1:3] == ["-m", "apps.control_plane.generation"]
        assert command[command.index("--backend") + 1] == "ollama"
        assert "--allow-local" in command and "--allow-live" not in command
        assert command[command.index("--model-digest") + 1] == distribution_digest
        assert options["timeout"] == 660 and options["cwd"] == repository
        assert "OPENAI_API_KEY" not in options["env"] and "HTTPS_PROXY" not in options["env"]
        options["stdout"].write(json.dumps({"status": "MOCK_CHILD"}).encode())
        return SimpleNamespace(returncode=exit_code)

    monkeypatch.setattr(subprocess, "run", child)
    assert generate_local.main(["--pack", "dev_a"]) == exit_code
    printed = json.loads(capsys.readouterr().out)
    assert printed["exit_code"] == exit_code and printed["cli_result"] == {"status": "MOCK_CHILD"}
    assert printed["verification_status"] == "NOT_VERIFIED" and len(seen) == 1
    assert printed["verified_cache_manifest_sha256"] == verified_local_digest
    assert printed["expected_served_model_digest"] == distribution_digest
    assert json.loads((Path(printed["output_dir"]) / "summary.json").read_bytes()) == printed


def test_cli_process_timeout_has_durable_failed_summary(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    approved_cache(repository, monkeypatch)

    def timeout(command: list[str], **options: Any) -> None:
        raise subprocess.TimeoutExpired(command, options["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    assert generate_local.main(["--pack", "dev_b"]) == 124
    printed = json.loads(capsys.readouterr().out)
    assert printed["process_failure"] == "LOCAL_JOB_PROCESS_TIMEOUT"
    assert printed["verification_status"] == "NOT_VERIFIED"
    assert printed["cli_error"] == "INVALID_CLI_OUTPUT"
    assert (Path(printed["output_dir"]) / "evidence-origin.json").is_file()


@pytest.mark.parametrize("model", ["synthetic:1b", generate_local.LOCAL_MODEL])
def test_explicit_model_digest_is_forwarded_without_changing_recommended_constant(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    model: str,
) -> None:
    monkeypatch.setattr(
        local_llm,
        "_verify_model_cache",
        lambda value: pytest.fail("Explicit pin must not be replaced"),
    )

    def child(command: list[str], **_options: Any) -> SimpleNamespace:
        assert command[command.index("--model") + 1] == model
        assert command[command.index("--model-digest") + 1] == "a" * 64
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(subprocess, "run", child)
    assert (
        generate_local.main(["--pack", "dev_a", "--model", model, "--model-digest", "a" * 64]) == 1
    )
    capsys.readouterr()
    assert generate_local.LOCAL_MODEL_DIGEST.startswith("0edcdef34593")


@pytest.mark.parametrize("model", list(local_llm.MODEL_DIGESTS))
def test_every_approved_model_verifies_local_cache_and_pins_distribution_digest(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    model: str,
) -> None:
    actual, distribution = approved_cache(repository, monkeypatch, model)
    assert actual != distribution
    observed: list[list[str]] = []

    def child(command: list[str], **options: Any) -> SimpleNamespace:
        observed.append(command)
        assert command[command.index("--model") + 1] == model
        assert command[command.index("--model-digest") + 1] == distribution
        options["stdout"].write(b'{"status":"MOCK_CHILD"}')
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(subprocess, "run", child)
    assert generate_local.main(["--pack", "dev_b", "--model", model]) == 1
    assert len(observed) == 1
    capsys.readouterr()


def test_bad_approved_cache_prevents_child_and_evidence_output_creation(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approved_cache(repository, monkeypatch)
    weights = (
        repository
        / ".local/models/blobs"
        / ("sha256-" + hashlib.sha256(b"synthetic weights").hexdigest())
    )
    weights.write_bytes(b"tamperedx weights")
    with pytest.raises(local_llm.LauncherError):
        generate_local.main(["--pack", "dev_a"])
    assert not (repository / "tmp").exists()
