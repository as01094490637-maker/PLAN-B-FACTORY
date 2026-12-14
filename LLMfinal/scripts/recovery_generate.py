"""Run a genuine local generation and verification job for the active incident.

Does not approve, activate, or change the gateway state. A failed report remains
failed. Use a prepared runtime and actual frozen incident evidence.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

from apps.control_plane.generation.ollama import OllamaAdapter
from apps.control_plane.generation.pipeline import GenerationPipeline
from apps.control_plane.generation.storage import ArtifactStore
from apps.control_plane.generation.types import JobLimits
from apps.control_plane.generation.validation import load_context
from apps.runner.contracts import VerifyRequest
from apps.runner.docker_cli import DockerCLI
from apps.runner.readiness import load_readiness
from apps.runner.registry import CandidateRegistry
from apps.runner.verification import VerificationService

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway-port", type=int, default=18000)
    parser.add_argument("--model", required=True)
    parser.add_argument("--model-digest", required=True)
    parser.add_argument("--compact-prompt-version")
    args = parser.parse_args()
    req = Request(f"http://127.0.0.1:{args.gateway_port}/internal/workflow/active",
                  headers={"Authorization":"Bearer " + os.environ["CONTROLLER_TOKEN"]})
    with urlopen(req, timeout=5) as response:
        raw = response.read(131073)
    if len(raw)>131072:
        raise ValueError("Active workflow response too large")
    run = json.loads(raw)
    if not isinstance(run,dict) or run.get("state") != "CONTEXT_READY":
        raise ValueError("A real CONTEXT_READY incident is required")
    run_id=UUID(run["run_id"])
    incident_id=UUID(run["incident_id"])
    evidence_root=Path(os.environ["EVIDENCE_REGISTRY_PATH"]).resolve(strict=True)
    registry_root=Path(os.environ["PBF_RECOVERY_REGISTRY_ROOT"]).resolve()
    readiness=Path(os.environ["PBF_RECOVERY_READINESS_PATH"]).resolve(strict=True)
    for path in (registry_root,readiness):
        if not path.is_relative_to((ROOT/"tmp").resolve()):
            raise ValueError("Registry and readiness must be under LLMfinal/tmp")
    registry_root.mkdir(parents=True,exist_ok=True)
    context=load_context(evidence_root,run_id,run["artifact_binding"]["evidence_bundle_sha256"],incident_id=incident_id)
    cli=DockerCLI(ROOT/"tmp/phase5-docker-config")
    runtime=load_readiness(readiness,cli)
    job=uuid4()
    store=ArtifactStore(ROOT/"tmp/recovery-jobs",run_id,job)
    adapter=OllamaAdapter(args.model,expected_model_digest=args.model_digest)
    report=GenerationPipeline(adapter,args.model,limits=JobLimits(request_timeout_seconds=240),profile="compact-local-v1",
                              compact_prompt_version=args.compact_prompt_version).run(context,store)
    if report.status != "GENERATED" or report.candidate_id is None:
        print(json.dumps({"status":report.status,"failure_code":report.failure_code,"job_id":str(job),"run_id":str(run_id)}))
        return 1
    registry=CandidateRegistry(registry_root)
    candidate=registry.register(store,context,runtime.image.image_id,diagnostic_only=False)
    selection=VerifyRequest(run_id=run_id,job_id=job,candidate_id=candidate.record.candidate_id,candidate_sha256=candidate.record.candidate_sha256,purpose="VERIFY")
    outcome=VerificationService(cli,registry,readiness).verify(selection)
    print(json.dumps({"selection":selection.model_dump(mode="json"),"verification_directory":outcome.report_path.parent.name,
        "report_path":str(outcome.report_path),"expected_revision":run["state_revision"],"eligible":outcome.report.eligible},ensure_ascii=True))
    return 0 if outcome.report.eligible else 1


if __name__ == "__main__":
    raise SystemExit(main())
