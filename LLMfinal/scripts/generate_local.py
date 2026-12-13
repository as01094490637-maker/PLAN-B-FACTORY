"""Run real, fee-free local inference on synthetic development evidence, never fake outputs."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
LOCAL_MODEL = "qwen3:4b-instruct-2507-q4_K_M"
LOCAL_MODEL_DIGEST = "0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0"
sys.path.insert(0, str(ROOT))

from apps.control_plane.evidence import (  # noqa: E402
    MAX_MANIFEST_BYTES,
    EvidenceCollector,
    _directory,
    _manifest,
    _read,
    _validate,
    _write,
)
from apps.control_plane.generation.validation import load_context  # noqa: E402
from packages.contracts.ordering import load_catalog_json  # noqa: E402
from scripts import local_llm  # noqa: E402


def _raw_json(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def prepare_evidence(output: Path, pack: str, now: datetime) -> dict[str, Any]:
    if pack not in {"dev_a", "dev_b"} or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("INVALID_DEVELOPMENT_INPUT")
    now = now.astimezone(UTC)
    evidence_root = _directory(ROOT / "evidence")
    pack_root = _directory(evidence_root / pack)
    if not pack_root.is_relative_to(evidence_root):
        raise ValueError("UNSAFE_DEVELOPMENT_SOURCE")
    manifest_raw = _read(pack_root, "manifest.json", MAX_MANIFEST_BYTES)
    declared = _manifest(manifest_raw)
    # Validate an archival fixture at its original collection instant, without
    # weakening the live collector's ordinary 24-hour freshness policy.
    verified, content = _validate(pack_root, declared.collected_at, 86400, source_placeholder=True)
    if (
        verified != declared
        or _read(pack_root, "manifest.json", MAX_MANIFEST_BYTES) != manifest_raw
    ):
        raise ValueError("DEVELOPMENT_SOURCE_CHANGED")
    original = {**content, "manifest.json": manifest_raw}

    _directory(output.parent, create=True)
    output.mkdir(mode=0o700, exist_ok=False)
    output = _directory(output)
    source = output / "synthetic-source"
    source.mkdir()
    captured = now.astimezone(UTC).isoformat()
    catalog = load_catalog_json(original["catalog.json"].decode("utf-8")).model_dump(
        mode="json", exclude={"sha256"}
    )
    original_catalog_time = catalog["captured_at"]
    catalog["captured_at"] = captured
    _write(source / "catalog.json", _raw_json(catalog))
    for name in ("service.md", "schema.sql"):
        _write(source / name, original[name])
    manifest = json.loads(original["manifest.json"])
    previous = manifest["collected_at"]
    manifest.update(bundle_id=str(uuid4()), incident_id=str(uuid4()), collected_at=captured)
    for item in manifest["artifacts"]:
        raw = (source / item["relative_path"]).read_bytes()
        item.update(captured_at=captured, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    manifest.pop("bundle_sha256")
    manifest["bundle_sha256"] = hashlib.sha256(_raw_json(manifest)).hexdigest()
    _write(source / "manifest.json", _raw_json(manifest))
    run, incident = uuid4(), uuid4()
    registry = output / "evidence-registry"
    bundle = EvidenceCollector().collect(source, incident, run, registry, now)
    context = load_context(registry, run, bundle.bundle_sha256, now=now, incident_id=incident)
    if any(
        _read(pack_root, name, MAX_MANIFEST_BYTES if name == "manifest.json" else 1_048_576) != data
        for name, data in original.items()
    ):
        raise ValueError("DEVELOPMENT_SOURCE_CHANGED")
    origin = {
        "source_kind": "synthetic_development_evidence",
        "pack": pack,
        "snapshot_created_at": captured,
        "original_fixture_collected_at": previous,
        "original_catalog_captured_at": original_catalog_time,
        "original_artifact_captured_at": {
            a.relative_path: a.captured_at.isoformat() for a in declared.artifacts
        },
        "snapshot_timestamp_meaning": "synthetic fixture creation, not current service evidence",
        "model_generated_evidence": False,
        "original_file_hashes": {
            name: hashlib.sha256(data).hexdigest() for name, data in original.items()
        },
        "source_documents_modified": False,
        "generated_response_fixture_used": False,
        "run_id": str(run),
        "incident_id": str(incident),
        "registry_root": str(registry),
        "bundle_sha256": bundle.bundle_sha256,
        "catalog_sha256": context.catalog.sha256,
    }
    with (output / "evidence-origin.json").open("xb") as provenance:
        provenance.write(_raw_json(origin))
    return origin


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", choices=["dev_a", "dev_b"], required=True)
    parser.add_argument("--model", default=LOCAL_MODEL)
    parser.add_argument("--model-digest")
    parser.add_argument("--compact-prompt-version")
    parser.add_argument(
        "--profile", choices=["canonical", "compact-local-v1"], default="compact-local-v1"
    )
    args = parser.parse_args(argv)
    expected = args.model_digest
    cache_manifest_sha256 = None
    if expected is None and args.model in local_llm.MODEL_DIGESTS:
        # Verify every cached blob first. Ollama serves the distribution digest,
        # while its local tag may additionally contain a source-manifest layer.
        # Do not substitute that different cache-file hash for the runtime pin.
        cache_manifest_sha256 = local_llm._verify_model_cache(args.model)
        expected = local_llm.MODEL_DIGESTS[args.model]
    output = ROOT / "tmp" / ("local-generation-" + args.pack + "-" + uuid4().hex[:12])
    origin = prepare_evidence(output, args.pack, datetime.now(UTC))
    command = [
        sys.executable,
        "-m",
        "apps.control_plane.generation",
        "--mode",
        "LIVE",
        "--backend",
        "ollama",
        "--allow-local",
        "--profile",
        args.profile,
        "--model",
        args.model,
        "--registry-root",
        origin["registry_root"],
        "--run-id",
        origin["run_id"],
        "--bundle-sha256",
        origin["bundle_sha256"],
        "--output-root",
        str(output / "jobs"),
    ]
    if expected is not None:
        command.extend(["--model-digest", expected])
    if args.compact_prompt_version is not None:
        command.extend(["--compact-prompt-version", args.compact_prompt_version])
    env = {
        key: os.environ[key]
        for key in ["SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP"]
        if key in os.environ
    }
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    process_timeout = False
    with (output / "cli.stdout").open("wb") as stdout, (output / "cli.stderr").open("wb") as stderr:
        try:
            completed = subprocess.run(
                command, cwd=ROOT, env=env, stdout=stdout, stderr=stderr, timeout=660, check=False
            )
            exit_code = completed.returncode
        except subprocess.TimeoutExpired:
            # subprocess.run kills/reaps its own CLI child; failed artifacts
            # remain available and are never reported as a generation success.
            process_timeout, exit_code = True, 124
    summary = {
        "mode": "LIVE",
        "backend": "ollama_local",
        "generation_profile": args.profile,
        "compact_prompt_version": args.compact_prompt_version,
        "pack": args.pack,
        "run_id": origin["run_id"],
        "output_dir": str(output),
        "exit_code": exit_code,
        "external_provider_fee_usd": 0,
        "verification_status": "NOT_VERIFIED",
        "verified_cache_manifest_sha256": cache_manifest_sha256,
        "expected_served_model_digest": expected,
    }
    if process_timeout:
        summary["process_failure"] = "LOCAL_JOB_PROCESS_TIMEOUT"
    text = (output / "cli.stdout").read_text("utf-8")
    if len(text.encode("utf-8")) <= 65536:
        try:
            summary["cli_result"] = json.loads(text.strip().splitlines()[-1])
        except (ValueError, IndexError):
            summary["cli_error"] = "INVALID_CLI_OUTPUT"
    (output / "summary.json").write_bytes(_raw_json(summary))
    print(json.dumps(summary, ensure_ascii=True), flush=True)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
