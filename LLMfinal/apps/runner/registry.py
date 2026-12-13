"""Local frozen verification registry. Never imports generated Python or templates."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from apps.control_plane.generation.storage import (
    ArtifactStore,
    _directory_safe,
    _read_file,
    _write_file,
)
from apps.control_plane.generation.types import CandidateDraft, JobReport, json_bytes
from apps.control_plane.generation.validation import (
    FrozenContext,
    validate_spec,
    validate_test_plan,
)
from packages.contracts.common import (
    Hash,
    ImageDigest,
    StrictModel,
    Timestamp,
    canonical_bytes,
    contract_digest,
)
from packages.contracts.models import (
    GENERATED_PATHS,
    CatalogSnapshot,
    EvidenceBundle,
    GenerationManifest,
    RecoverySpec,
    SecurityReport,
    TestPlan,
)
from packages.contracts.ordering import load_catalog_json

from .contracts import RunnerError, VerifyRequest, candidate_matrix_digest, decode_json_object


class RegistrationRecord(StrictModel):
    schema_version: Literal["phase5-registry-1"] = "phase5-registry-1"
    run_id: UUID
    job_id: UUID
    candidate_id: UUID
    candidate_sha256: Hash
    manifest_sha256: Hash
    spec_sha256: Hash
    catalog_sha256: Hash
    catalog_artifact_sha256: Hash
    test_plan_sha256: Hash
    security_report_sha256: Hash
    source_job_sha256: Hash
    evidence_bundle_artifact_sha256: Hash
    runtime_image_digest: ImageDigest
    deadline_at: Timestamp
    registered_at: Timestamp
    diagnostic_only: bool


@dataclass(frozen=True)
class RegisteredCandidate:
    root: Path
    source: Path
    record: RegistrationRecord
    manifest: GenerationManifest
    spec: RecoverySpec
    catalog: CatalogSnapshot
    test_plan: TestPlan
    security: SecurityReport
    source_job: JobReport
    evidence_bundle: EvidenceBundle

    def files(self) -> dict[str, bytes]:
        files = {name: _read_file(self.source / name, 65536) for name in GENERATED_PATHS}
        if candidate_matrix_digest(files) != self.record.candidate_sha256:
            raise RunnerError("REGISTERED_SOURCE_CHANGED")
        expected = {item.path for item in self.manifest.files}
        expected_directories = {"."}
        for name in expected:
            expected_directories.update(parent.as_posix() for parent in Path(name).parents)
        directories = {"."}
        actual: set[str] = set()
        for path in self.source.rglob("*"):
            if path.is_dir():
                _directory_safe(path)
                directories.add(path.relative_to(self.source).as_posix())
            else:
                actual.add(path.relative_to(self.source).as_posix())
        if actual != expected or directories != expected_directories:
            raise RunnerError("REGISTERED_SOURCE_TREE_CHANGED")
        return files


def _load[T: StrictModel](path: Path, model: type[T], limit: int = 1_048_576) -> tuple[T, str]:
    raw = _read_file(path, limit)
    obj = decode_json_object(raw, limit)
    return model.model_validate_json(json_bytes(obj)), hashlib.sha256(raw).hexdigest()


class CandidateRegistry:
    def __init__(self, root: Path) -> None:
        self.root = _directory_safe(root.absolute(), create=True)

    def register(
        self,
        store: ArtifactStore,
        context: FrozenContext,
        runtime_image_digest: str,
        *,
        diagnostic_only: bool = False,
        now: datetime | None = None,
    ) -> RegisteredCandidate:
        """Freeze verified source data after binding to an actually built approved image."""
        from packages.security import POLICY_VERSION, policy_sha256, scan_candidate

        instant = now or datetime.now(UTC)
        report, source_sha = _load(store.path / "report.json", JobReport)
        if (
            report.status != "GENERATED"
            or report.candidate_id is None
            or report.run_id != context.run_id
            or report.run_id != store.run_id
            or report.job_id != store.job_id
            or report.evidence_bundle_sha256 != context.bundle.bundle_sha256
        ):
            raise RunnerError("SOURCE_JOB_BINDING_INVALID")
        if report.deadline_at <= instant and not diagnostic_only:
            raise RunnerError("GENERATION_DEADLINE_EXPIRED")
        draft = store.verify_candidate(report.candidate_id)
        self._check_draft(report, draft)
        spec, spec_sha = _load(store.path / "spec.json", RecoverySpec)
        plan, plan_sha = _load(store.path / "tests_generated/test_plan.json", TestPlan)
        validate_spec(spec, context)
        validate_test_plan(plan, spec, spec_sha)
        if (spec_sha, plan_sha, context.catalog.sha256) != (
            report.spec_sha256,
            report.test_plan_sha256,
            draft.catalog_sha256,
        ):
            raise RunnerError("SOURCE_ARTIFACT_BINDING_INVALID")
        source = store.path / "candidates" / str(draft.candidate_id)
        files = {name: _read_file(source / name, 65536) for name in GENERATED_PATHS}
        if candidate_matrix_digest(files) != draft.candidate_sha256:
            raise RunnerError("SOURCE_CANDIDATE_CHANGED")
        manifest = GenerationManifest(
            candidate_id=draft.candidate_id,
            run_id=draft.run_id,
            attempt=draft.attempt,
            spec_sha256=spec_sha,
            files=draft.files,
            candidate_sha256=draft.candidate_sha256,
            runtime_image_digest=runtime_image_digest,
            runtime_interface_version="1.0",
            catalog_sha256=context.catalog.sha256,
            created_at=draft.created_at,
            mode=draft.mode,
            model_call_id=draft.model_call_id,
        )
        checks = scan_candidate(files, spec)
        security = SecurityReport(
            candidate_id=draft.candidate_id,
            candidate_sha256=draft.candidate_sha256,
            policy_version=POLICY_VERSION,
            policy_sha256=policy_sha256(),
            checks=checks,
            fatal_count=sum(check.status != "pass" for check in checks),
            scanned_at=instant,
        )
        destination = self.root / str(draft.candidate_id)
        destination.mkdir(mode=0o700, exist_ok=False)
        _directory_safe(destination)
        frozen_source = _directory_safe(destination / "source", create=True)
        for name, raw in files.items():
            _directory_safe((frozen_source / name).parent, create=True)
            _write_file(frozen_source / name, raw)
        artifacts: dict[str, StrictModel] = {
            "manifest.json": manifest,
            "spec.json": spec,
            "catalog.json": context.catalog,
            "test_plan.json": plan,
            "security.json": security,
            "source_job.json": report,
            "evidence_bundle.json": context.bundle,
        }
        for name, artifact in artifacts.items():
            _write_file(destination / name, canonical_bytes(artifact))
        record = RegistrationRecord(
            run_id=draft.run_id,
            job_id=draft.job_id,
            candidate_id=draft.candidate_id,
            candidate_sha256=draft.candidate_sha256,
            manifest_sha256=contract_digest(manifest),
            spec_sha256=spec_sha,
            catalog_sha256=context.catalog.sha256,
            catalog_artifact_sha256=contract_digest(context.catalog),
            test_plan_sha256=plan_sha,
            security_report_sha256=contract_digest(security),
            source_job_sha256=source_sha,
            evidence_bundle_artifact_sha256=contract_digest(context.bundle),
            runtime_image_digest=runtime_image_digest,
            deadline_at=report.deadline_at,
            registered_at=instant,
            diagnostic_only=diagnostic_only,
        )
        _write_file(destination / "registration.json", canonical_bytes(record))
        return self.lookup(
            VerifyRequest(
                run_id=draft.run_id,
                job_id=draft.job_id,
                candidate_id=draft.candidate_id,
                candidate_sha256=draft.candidate_sha256,
                purpose="VERIFY",
            ),
            now=instant,
        )

    @staticmethod
    def _check_draft(report: JobReport, draft: CandidateDraft) -> None:
        if (
            draft.run_id != report.run_id
            or draft.job_id != report.job_id
            or draft.spec_sha256 != report.spec_sha256
            or draft.candidate_sha256 != report.candidate_sha256
            or draft.mode != report.mode
            or draft.model_call_id
            not in {
                call.call_id
                for call in report.calls
                if call.role == "generator" and call.status == "completed"
            }
        ):
            raise RunnerError("SOURCE_DRAFT_BINDING_INVALID")

    def lookup(self, request: VerifyRequest, *, now: datetime | None = None) -> RegisteredCandidate:
        from packages.security import POLICY_VERSION, REQUIRED_CHECK_IDS, policy_sha256

        instant = now or datetime.now(UTC)
        root = _directory_safe(self.root / str(request.candidate_id))
        record, _ = _load(root / "registration.json", RegistrationRecord)
        if (record.run_id, record.job_id, record.candidate_id, record.candidate_sha256) != (
            request.run_id,
            request.job_id,
            request.candidate_id,
            request.candidate_sha256,
        ):
            raise RunnerError("REGISTRY_REQUEST_BINDING_INVALID")
        if record.deadline_at <= instant and not record.diagnostic_only:
            raise RunnerError("GENERATION_DEADLINE_EXPIRED")
        manifest, manifest_sha = _load(root / "manifest.json", GenerationManifest)
        spec, spec_sha = _load(root / "spec.json", RecoverySpec)
        catalog, catalog_file_sha = _load(root / "catalog.json", CatalogSnapshot)
        catalog = load_catalog_json(canonical_bytes(catalog).decode("utf-8"))
        plan, plan_sha = _load(root / "test_plan.json", TestPlan)
        security, security_sha = _load(root / "security.json", SecurityReport)
        job, job_sha = _load(root / "source_job.json", JobReport)
        bundle, bundle_sha = _load(root / "evidence_bundle.json", EvidenceBundle)
        if (
            (manifest_sha, spec_sha, catalog_file_sha, plan_sha, security_sha, job_sha)
            != (
                record.manifest_sha256,
                record.spec_sha256,
                record.catalog_artifact_sha256,
                record.test_plan_sha256,
                record.security_report_sha256,
                record.source_job_sha256,
            )
            or manifest.candidate_id != record.candidate_id
            or manifest.candidate_sha256 != record.candidate_sha256
            or manifest.runtime_image_digest != record.runtime_image_digest
            or manifest.spec_sha256 != spec_sha
            or manifest.catalog_sha256 != catalog.sha256
            or catalog.sha256 != record.catalog_sha256
            or job.deadline_at != record.deadline_at
            or security.candidate_sha256 != record.candidate_sha256
            or security.candidate_id != record.candidate_id
            or security.policy_version != POLICY_VERSION
            or security.policy_sha256 != policy_sha256()
            or {check.check_id for check in security.checks} != set(REQUIRED_CHECK_IDS)
            or (manifest.run_id, spec.run_id, plan.run_id, job.run_id) != (record.run_id,) * 4
            or job.job_id != record.job_id
            or job.status != "GENERATED"
            or job.candidate_id != record.candidate_id
            or job.candidate_sha256 != record.candidate_sha256
            or job.spec_sha256 != spec_sha
            or job.test_plan_sha256 != plan_sha
            or spec.evidence_bundle_sha256 != job.evidence_bundle_sha256
            or spec.catalog_version != catalog.catalog_version
            or manifest.mode != job.mode
            or not any(
                call.call_id == manifest.model_call_id
                and call.role == "generator"
                and call.status == "completed"
                and call.mode == job.mode
                and call.run_id == record.run_id
                and index + 1 == manifest.attempt
                for index, call in enumerate(call for call in job.calls if call.role == "generator")
            )
            or not 0 < (job.deadline_at - job.started_at).total_seconds() <= 600
            or not job.started_at <= job.finished_at <= job.deadline_at
            or bundle_sha != record.evidence_bundle_artifact_sha256
            or bundle.bundle_sha256 != job.evidence_bundle_sha256
        ):
            raise RunnerError("REGISTERED_ARTIFACT_CHANGED")
        validate_test_plan(plan, spec, spec_sha)
        result = RegisteredCandidate(
            root=root,
            source=_directory_safe(root / "source"),
            record=record,
            manifest=manifest,
            spec=spec,
            catalog=catalog,
            test_plan=plan,
            security=security,
            source_job=job,
            evidence_bundle=bundle,
        )
        result.files()
        return result
