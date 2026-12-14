"""Measured local Docker readiness, reusable before the original generation deadline.

This is a local evidence binding, not a signature against the owning OS user.
Every candidate invocation still inspects its actual container before starting.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from apps.control_plane.generation.storage import _directory_safe, _read_file, _write_file
from packages.contracts.common import Hash, Slug, StrictModel, Timestamp, canonical_bytes

from .broker import SANDBOX_PROFILE_SHA256, inspect_sandbox
from .contracts import RunnerError, decode_json_object
from .docker_cli import CommandResult, DockerCLI
from .image import ImageReceipt, build_worker_image, validate_image
from .probes import (
    _ENTRYPOINT,
    _PROGRAMS,
    REQUIRED_PROBE_IDS,
    _Case,
    _observations,
    _owned,
    _summary,
    run_probes,
)


class ProbeEvidence(StrictModel):
    case_id: Slug
    relative_path: str
    sha256: Hash


class RuntimeReadiness(StrictModel):
    schema_version: str = "phase5-readiness-1"
    image: ImageReceipt
    sandbox_profile_sha256: Hash
    probe_source_sha256: Hash
    prepared_at: Timestamp
    probes: list[ProbeEvidence]


def probe_source_digest() -> str:
    return hashlib.sha256(_read_file(Path(__file__).with_name("probes.py"), 131072)).hexdigest()


def prepare_runtime(cli: DockerCLI, output: Path) -> Path:
    directory = _directory_safe(output.absolute(), create=True)
    cli.preflight()
    image = build_worker_image(cli, directory / "image")
    source = _directory_safe(directory / "synthetic-empty-source", create=True)
    # This is an empty, synthetic bind mount, not a real candidate or host data.
    # On POSIX the default 0700 directory is inaccessible to worker UID 10001.
    # Allow traversal/read without granting write permissions; the mount is
    # still required to be read-only and all original probes must still pass.
    if any(source.iterdir()):
        raise RunnerError("PROBE_SOURCE_NOT_EMPTY")
    if os.name == "posix":
        source.chmod(0o755)
    results = run_probes(cli, image, source, directory)
    proofs = []
    for result in results:
        ledger = Path(result.evidence["artifact_directory"]) / f"{result.case_id}.json"
        proofs.append(
            ProbeEvidence(
                case_id=result.case_id,
                relative_path=ledger.relative_to(directory).as_posix(),
                sha256=hashlib.sha256(_read_file(ledger, 262144)).hexdigest(),
            )
        )
    readiness = RuntimeReadiness(
        image=image,
        sandbox_profile_sha256=SANDBOX_PROFILE_SHA256,
        probe_source_sha256=probe_source_digest(),
        prepared_at=datetime.now(UTC),
        probes=proofs,
    )
    path = directory / "readiness.json"
    _write_file(path, canonical_bytes(readiness))
    # Failed probes are preserved but never become a usable receipt.
    load_readiness(path, cli)
    return path


def load_readiness(path: Path, cli: DockerCLI, *, now: datetime | None = None) -> RuntimeReadiness:
    raw = _read_file(path, 65536)
    value = decode_json_object(raw, 65536)
    receipt = RuntimeReadiness.model_validate_json(json.dumps(value))
    instant = now or datetime.now(UTC)
    if (
        receipt.schema_version != "phase5-readiness-1"
        or receipt.sandbox_profile_sha256 != SANDBOX_PROFILE_SHA256
        or receipt.probe_source_sha256 != probe_source_digest()
        or not timedelta(0) <= instant - receipt.prepared_at <= timedelta(hours=24)
        or len(receipt.probes) != len(REQUIRED_PROBE_IDS)
        or {item.case_id for item in receipt.probes} != REQUIRED_PROBE_IDS
    ):
        raise RunnerError("RUNTIME_READINESS_BINDING_INVALID")
    validate_image(cli, receipt.image)
    directory = _directory_safe(path.absolute().parent)
    for proof in receipt.probes:
        relative = Path(proof.relative_path)
        if relative.is_absolute() or ".." in relative.parts or "\\" in proof.relative_path:
            raise RunnerError("PROBE_EVIDENCE_PATH_INVALID")
        ledger = directory / relative
        if ledger.suffix != ".json" or not ledger.resolve().is_relative_to(directory.resolve()):
            raise RunnerError("PROBE_EVIDENCE_PATH_INVALID")
        data = _read_file(ledger, 262144)
        record = decode_json_object(data, 262144)
        evidence = record.get("evidence", {})
        if (
            hashlib.sha256(data).hexdigest() != proof.sha256
            or record.get("case_id") != proof.case_id
            or record.get("passed") is not True
            or record.get("error_code") is not None
            or evidence.get("image_id") != receipt.image.image_id
            or evidence.get("sandbox_profile_sha256") != receipt.sandbox_profile_sha256
            or evidence.get("cleanup", {}).get("complete") is not True
        ):
            raise RunnerError("DOCKER_PROBE_FAILED_OR_CHANGED")
        _validate_observations(record, ledger, directory, receipt.image)
    return receipt


def _validate_observations(record: dict[str, Any], ledger: Path, directory: Path, image: ImageReceipt) -> None:
    """Recompute probe outcomes from bounded bytes/inspect, not a passed flag."""
    try:
        case = _Case(record["case_id"])
        evidence = record["evidence"]
        owner, identifier = evidence["owner"], evidence["container_id"]
        source = _directory_safe(directory / "synthetic-empty-source")
        if (
            evidence["program_sha256"] != hashlib.sha256(_PROGRAMS[case].encode()).hexdigest()
            or evidence["name"] != "pbf-probe-" + owner
            or evidence["artifact_directory"] != str(ledger.parent)
            or evidence["create"]["exit_code"] != 0 or evidence["create"]["failure"] is not None
            or evidence["create"]["stdout_sha256"] != hashlib.sha256((identifier + "\n").encode()).hexdigest()
            or evidence["cleanup"]["container_id"] != identifier
            or not evidence["cleanup"]["commands"]
            or evidence["cleanup"]["commands"][-1]["operation"] != "rm"
            or any(command["exit_code"] != 0 or command["failure"] is not None for command in evidence["cleanup"]["commands"])
        ):
            raise RunnerError("PROBE_OBSERVATIONS_INVALID")
        before = evidence["inspect_before"]
        _owned(before, owner, identifier)
        inspect_sandbox(before, image.image_id, source, owner, identifier,
            expected_entrypoint=_ENTRYPOINT, expected_command=["-I", "-B", "-u", "-c", _PROGRAMS[case]])
        if before["State"]["Running"] is not False or before["State"]["Status"] != "created":
            raise RunnerError("PROBE_OBSERVATIONS_INVALID")
        if case == _Case.INSPECT_GUARD:
            if evidence["observations"] != {"unsafe_inspect_rejected": True, "container_started": False} or "command" in evidence:
                raise RunnerError("PROBE_OBSERVATIONS_INVALID")
            return
        stdout = _read_file(ledger.with_suffix(".stdout"), 262144)
        stderr = _read_file(ledger.with_suffix(".stderr"), 65536)
        summary = evidence["command"]
        command = CommandResult(summary["exit_code"], stdout, stderr, summary["duration_ms"], summary["failure"])
        if _summary(command) != summary:
            raise RunnerError("PROBE_STREAM_EVIDENCE_CHANGED")
        after = evidence["inspect_after"]
        _owned(after, owner, identifier)
        inspect_sandbox(after, image.image_id, source, owner, identifier,
            expected_entrypoint=_ENTRYPOINT, expected_command=["-I", "-B", "-u", "-c", _PROGRAMS[case]])
        if _observations(case, command, after) != evidence["observations"]:
            raise RunnerError("PROBE_OBSERVATIONS_INVALID")
    except (KeyError, TypeError, ValueError, OSError):
        raise RunnerError("PROBE_OBSERVATIONS_INVALID") from None
