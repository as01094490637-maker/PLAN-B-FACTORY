"""Build/record only the fixed reviewed worker image, separately from generation jobs."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from apps.control_plane.generation.storage import _read_file, _write_file
from packages.contracts.common import Hash, ImageDigest, StrictModel, Timestamp, canonical_bytes

from .contracts import RunnerError, decode_json_object
from .docker_cli import DockerCLI

ROOT = Path(__file__).resolve().parents[2]
BASE_IMAGE = (
    "python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b"
)
ENTRYPOINT = ["python", "-I", "-B", "-u", "-m", "apps.generated_runtime.worker"]


class ImageReceipt(StrictModel):
    image_id: ImageDigest
    source_sha256: Hash
    requirements_sha256: Hash
    built_at: Timestamp


def trusted_source_digest() -> str:
    names = [
        "requirements.lock",
        "apps/__init__.py",
        "apps/runner/__init__.py",
        "apps/runner/contracts.py",
        *[
            f"apps/generated_runtime/{name}"
            for name in (
                "__init__.py",
                "contracts.py",
                "worker.py",
                "rendering.py",
                "validation_result.py",
                "Dockerfile",
                "Dockerfile.dockerignore",
            )
        ],
        *[f"packages/security/{name}" for name in ("__init__.py", "policy.py", "html_policy.py")],
        *[path.relative_to(ROOT).as_posix() for path in (ROOT / "packages/contracts").glob("*.py")],
    ]
    matrix = {
        name: hashlib.sha256(_read_file(ROOT / name, 1_048_576)).hexdigest()
        for name in sorted(names)
    }
    return hashlib.sha256(
        json.dumps(matrix, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def validate_image(cli: DockerCLI, receipt: ImageReceipt) -> None:
    if (
        receipt.source_sha256 != trusted_source_digest()
        or receipt.requirements_sha256
        != hashlib.sha256(_read_file(ROOT / "requirements.lock", 1_048_576)).hexdigest()
    ):
        raise RunnerError("TRUSTED_IMAGE_SOURCE_CHANGED")
    image = cli.inspect_image(receipt.image_id)
    config = image.get("Config", {})
    if (
        config.get("Entrypoint") != ENTRYPOINT
        or config.get("User") != "10001:10001"
        or config.get("Volumes")
        or config.get("Cmd") not in (None, [])
        or config.get("Labels", {}).get("planb.worker.source_sha256") != receipt.source_sha256
    ):
        raise RunnerError("TRUSTED_IMAGE_CONFIG_INVALID")


def build_worker_image(cli: DockerCLI, output: Path) -> ImageReceipt:
    """No candidate source or model data can enter the closed Docker build context."""
    from apps.control_plane.generation.storage import _directory_safe

    directory = _directory_safe(output.absolute(), create=True)
    dockerfile = _read_file(ROOT / "apps/generated_runtime/Dockerfile", 65536).decode("utf-8")
    if f"FROM {BASE_IMAGE}" not in dockerfile:
        raise RunnerError("WORKER_BASE_IMAGE_NOT_PINNED")
    source = trusted_source_digest()
    identifier = uuid4().hex
    iid = directory / f"{identifier}.iid"
    result = cli.run(
        [
            "build",
            "--file",
            str(ROOT / "apps/generated_runtime/Dockerfile"),
            "--tag",
            "plan-b-factory-worker:" + identifier,
            "--label",
            "planb.worker.source_sha256=" + source,
            "--iidfile",
            str(iid),
            str(ROOT),
        ],
        timeout=300,
    )
    _write_file(directory / f"{identifier}.build.stdout", result.stdout)
    _write_file(directory / f"{identifier}.build.stderr", result.stderr)
    if result.failure or result.exit_code != 0:
        raise RunnerError(result.failure or "WORKER_IMAGE_BUILD_FAILED")
    image_id = _read_file(iid, 128).decode("ascii").strip()
    if re.fullmatch(r"sha256:[0-9a-f]{64}", image_id) is None:
        raise RunnerError("WORKER_IMAGE_ID_INVALID")
    if source != trusted_source_digest():
        raise RunnerError("TRUSTED_IMAGE_SOURCE_CHANGED")
    receipt = ImageReceipt(
        image_id=image_id,
        source_sha256=source,
        requirements_sha256=hashlib.sha256(
            _read_file(ROOT / "requirements.lock", 1_048_576)
        ).hexdigest(),
        built_at=datetime.now(UTC),
    )
    validate_image(cli, receipt)
    _write_file(directory / f"{identifier}.receipt.json", canonical_bytes(receipt))
    return receipt


def load_image_receipt(path: Path) -> ImageReceipt:
    raw = _read_file(path, 16384)
    value = decode_json_object(raw, 16384)
    return ImageReceipt.model_validate_json(json.dumps(value, allow_nan=False))
