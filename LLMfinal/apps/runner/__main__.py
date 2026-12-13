"""Explicit local Phase5 verifier. No serving, admission, approval or deployment."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from uuid import UUID, uuid4

from apps.control_plane.generation.storage import ArtifactStore, _directory_safe, _read_file
from apps.control_plane.generation.types import GenerationError, JobReport
from apps.control_plane.generation.validation import load_context

from .contracts import RunnerError, VerifyRequest, decode_json_object
from .docker_cli import DockerCLI
from .readiness import load_readiness, prepare_runtime
from .registry import CandidateRegistry
from .verification import VerificationService

ROOT = Path(__file__).resolve().parents[2]


def _allowed(path: Path) -> Path:
    value = path.absolute().resolve(strict=True)
    if not any(value.is_relative_to((ROOT / name).resolve()) for name in ("tmp", "generation_workspace")):
        raise RunnerError("VERIFICATION_PATH_NOT_ALLOWED")
    _directory_safe(value if value.is_dir() else value.parent)
    return value


def verify_run(run_dir: Path, job_id: UUID, candidate_id: UUID, readiness_path: Path,
               *, diagnostic_only: bool = False) -> dict[str, object]:
    directory, readiness_path = _allowed(run_dir), _allowed(readiness_path)
    origin = decode_json_object(_read_file(directory / "evidence-origin.json", 65536), 65536)
    run_id = UUID(origin["run_id"])
    registry_root = _allowed(Path(origin["registry_root"]))
    if registry_root != directory / "evidence-registry":
        raise RunnerError("EVIDENCE_REGISTRY_PATH_MISMATCH")
    store = ArtifactStore.open_existing(directory / "jobs", run_id, job_id)
    report = JobReport.model_validate_json(_read_file(store.path / "report.json", 1_048_576))
    if report.candidate_id != candidate_id or report.run_id != run_id or report.job_id != job_id:
        raise RunnerError("SOURCE_SELECTION_MISMATCH")
    # The original frozen evidence is checked at the original source-job start;
    # this does not replace the source generation/verification deadline.
    context = load_context(registry_root, run_id, report.evidence_bundle_sha256, now=report.started_at)
    cli = DockerCLI(ROOT / "tmp/phase5-docker-config")
    runtime = load_readiness(readiness_path, cli)
    registry = CandidateRegistry(ROOT / "tmp/phase5-candidate-registry" / uuid4().hex)
    candidate = registry.register(store, context, runtime.image.image_id, diagnostic_only=diagnostic_only)
    selection = VerifyRequest(run_id=run_id, job_id=job_id, candidate_id=candidate_id,
        candidate_sha256=candidate.record.candidate_sha256, purpose="VERIFY")
    outcome = VerificationService(cli, registry, readiness_path).verify(selection)
    return {"report_path": str(outcome.report_path), "registry_root": str(registry.root),
        "selection": selection.model_dump(mode="json"), "report": outcome.report.model_dump(mode="json"),
        "scope": "verification_only_no_service_activation"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare-runtime", action="store_true")
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--job-id", type=UUID)
    parser.add_argument("--candidate-id", type=UUID)
    parser.add_argument("--readiness", type=Path)
    parser.add_argument("--diagnostic-only", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.prepare_runtime:
            if any(value is not None for value in (args.run_dir, args.job_id, args.candidate_id, args.readiness)) or args.diagnostic_only:
                raise RunnerError("VERIFICATION_OPTIONS_INVALID")
            directory = ROOT / "tmp" / ("phase5-runtime-" + uuid4().hex[:12])
            path = prepare_runtime(DockerCLI(ROOT / "tmp/phase5-docker-config"), directory)
            result: dict[str, object] = {"readiness_path": str(path), "passed": True}
        else:
            if any(value is None for value in (args.run_dir, args.job_id, args.candidate_id, args.readiness)):
                raise RunnerError("VERIFICATION_SELECTION_REQUIRED")
            result = verify_run(args.run_dir, args.job_id, args.candidate_id, args.readiness, diagnostic_only=args.diagnostic_only)
        print(json.dumps(result, ensure_ascii=True, allow_nan=False))
        report_value = result.get("report")
        return 0 if result.get("passed") is True or (isinstance(report_value, dict) and report_value.get("eligible") is True) else 1
    except (RunnerError, GenerationError) as error:
        print(json.dumps({"passed": False, "error_code": error.code}))
        return 2
    except (OSError, ValueError, TypeError, KeyError):
        print(json.dumps({"passed": False, "error_code": "VERIFICATION_INPUT_INVALID"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
