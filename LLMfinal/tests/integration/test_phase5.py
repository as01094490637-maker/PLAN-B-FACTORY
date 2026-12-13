"""Explicit opt-in real Docker gate on HAND_AUTHORED FAKE sources.

This proves runner/runtime plumbing, never actual model generation success.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from apps.control_plane.generation.client import FakeAdapter
from apps.control_plane.generation.pipeline import GenerationPipeline
from apps.control_plane.generation.storage import ArtifactStore
from apps.control_plane.generation.types import RoleReply
from apps.control_plane.generation.validation import load_context
from apps.runner.contracts import VerifyRequest
from apps.runner.docker_cli import DockerCLI
from apps.runner.readiness import load_readiness
from apps.runner.registry import CandidateRegistry
from apps.runner.verification import VerificationService
from packages.contracts.models import RecoverySpec
from scripts.generate_local import prepare_evidence
from scripts.phase4_fixtures import _spec
from tests.fixtures.phase5 import build_generated_output, build_test_plan

pytestmark = [pytest.mark.phase5, pytest.mark.skipif(os.environ.get("PLANB_PHASE5_DOCKER") != "1", reason="explicit real Docker opt-in required")]
ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("pack", ["dev_a", "dev_b"])
def test_real_isolated_fake_fixture_completes_all_suites_without_claiming_live(pack: str) -> None:
    readiness_path = Path(os.environ["PLANB_PHASE5_READINESS"])
    directory = ROOT / "tmp" / ("phase5-fake-integration-" + pack + "-" + uuid4().hex[:10])
    origin = prepare_evidence(directory, pack, datetime.now(UTC))
    run_id = UUID(origin["run_id"])
    context = load_context(Path(origin["registry_root"]), run_id, origin["bundle_sha256"])
    spec = _spec(context, pack)
    if pack == "dev_a":
        # Phase4's source-only fixture intentionally omits optional allergy.
        # A separate, explicitly hand-authored Phase5 fixture covers all of the
        # human oracle's known evidence; no model artifact is being repaired.
        value = spec.model_dump(mode="json")
        artifact = next(a for a in context.bundle.artifacts if a.relative_path == "service.md")
        value["order_fields"].append({"name": "allergy_memo", "value_type": "string", "required": False,
            "enum_values": None, "max_length": None, "evidence_refs": [{"artifact_id": str(artifact.artifact_id),
            "locator": "lines:4-4", "quote": "Allergy memo is optional."}]})
        spec = RecoverySpec.model_validate_json(json.dumps(value))
    values = [spec, build_test_plan(spec, context.catalog), build_generated_output(spec)]
    replies = [RoleReply(status="completed", content_utf8=value.model_dump_json(), response_id=None,
        reported_model="HAND_AUTHORED_FAKE", input_tokens=None, output_tokens=None, cached_tokens=None,
        latency_ms=0, error_code=None) for value in values]
    store = ArtifactStore(directory / "jobs", run_id, uuid4())
    report = GenerationPipeline(FakeAdapter(replies), "HAND_AUTHORED_FAKE").run(context, store)
    assert report.status == "GENERATED"
    cli = DockerCLI(ROOT / "tmp/phase5-docker-config")
    runtime = load_readiness(readiness_path, cli)
    registry = CandidateRegistry(directory / "verification-registry")
    candidate = registry.register(store, context, runtime.image.image_id)
    selection = VerifyRequest(run_id=run_id, job_id=store.job_id, candidate_id=candidate.record.candidate_id,
        candidate_sha256=candidate.record.candidate_sha256, purpose="VERIFY")
    outcome = VerificationService(cli, registry, readiness_path).verify(selection)
    loaded = VerificationService(cli, registry, readiness_path).load_report(selection, outcome.report_path, require_eligible=False)
    assert loaded.report == outcome.report
    (directory / "integration-result.json").write_text(json.dumps({
        "report_path": str(outcome.report_path), "report": outcome.report.model_dump(mode="json"),
        "failed_cases": [case.model_dump(mode="json") for case in outcome.cases if case.status != "pass"],
    }, ensure_ascii=True), encoding="utf-8")
    assert all(count.complete() for count in (outcome.report.fixed_tests, outcome.report.authored_tests, outcome.report.oracle_tests)), directory
    assert not outcome.report.eligible and not outcome.report.timeout
