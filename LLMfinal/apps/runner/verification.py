"""Fail-closed verification orchestration with durable case evidence.

No code execution occurs here. Generated behavior is measured only by the fixed
Docker broker. Counts are derived from actual ledgers, never model declarations.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from pydantic import JsonValue

from apps.control_plane.generation.storage import _directory_safe, _read_file, _write_file
from packages.contracts.common import Mode, canonical_bytes, contract_digest
from packages.contracts.models import (
    ArtifactBinding,
    TestCase,
    TestCounts,
    VerificationReport,
    WorkerRequest,
    WorkerResponse,
)
from packages.security import POLICY_VERSION, REQUIRED_CHECK_IDS, policy_sha256

from .broker import (
    SANDBOX_PROFILE_SHA256,
    DeadlineBudget,
    DockerBroker,
    inspect_sandbox,
    validate_worker_response,
)
from .contracts import RunnerError, VerifyRequest, decode_json_object
from .docker_cli import DockerCLI
from .evaluation_types import CaseResult
from .guards import guard_checks
from .harness import _ORDER_FIELDS, _canonical, _FormNames, run_cases
from .readiness import load_readiness
from .registry import CandidateRegistry, RegisteredCandidate
from .suites import ORACLE_VERSION, SuiteDefinition, build_suites, oracle_sha256

FIXED_CASE_IDS = tuple(f"f{index:02d}" for index in range(1, 25))
_GUARD_COUNTS = {"f11": 1, "f12": 5, "f13": 1, "f14": 5, "f15": 4, "f16": 4, "f17": 4, "f18": 4, "f24": 6}
_PROOF_GROUPS = {
    "f19": {"stdin_frame", "streams", "stdout_limit", "stderr_limit", "inspect_guard", "early_exit"},
    "f20": {"wall_timeout"}, "f21": {"memory_limit", "pids_limit"},
    "f22": {"network"}, "f23": {"host_mounts", "read_only", "tmpfs", "identity"},
}


def verifier_source_digest() -> str:
    matrix = {path.name: hashlib.sha256(_read_file(path, 262144)).hexdigest() for path in sorted(Path(__file__).parent.glob("*.py"))}
    return hashlib.sha256(json.dumps(matrix, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class VerificationOutcome:
    candidate: RegisteredCandidate
    report: VerificationReport
    report_path: Path
    cases: tuple[CaseResult, ...]


def counts(results: list[CaseResult], required: tuple[str, ...]) -> TestCounts:
    if len(required) != len(set(required)) or not required:
        raise RunnerError("VERIFICATION_REQUIRED_CASES_INVALID")
    if len({case.case_id for case in results}) != len(results) or {case.case_id for case in results} - set(required):
        raise RunnerError("VERIFICATION_CASE_IDS_INVALID")
    executed = [case for case in results if case.status != "blocked"]
    return TestCounts(required=len(required), executed=len(executed),
        passed=sum(case.status == "pass" for case in executed),
        failed=sum(case.status in {"fail", "error"} for case in executed), skipped=0)


def _validate_case_measurements(measured: dict[tuple[str, str], CaseResult], suites: SuiteDefinition,
        candidate: RegisteredCandidate, selection: VerifyRequest, directory: Path) -> None:
    definitions = {("fixed", case.case_id): case for values in suites.fixed.values() for case in values}
    definitions.update({("authored", case.case_id): case for case in candidate.test_plan.cases})
    definitions.update({("oracle", case.case_id): case for case in suites.oracle})
    if set(measured) != set(definitions) | {("fixed", identifier) for identifier in FIXED_CASE_IDS}:
        raise RunnerError("VERIFICATION_CASE_SET_INCOMPLETE")
    for key, definition in definitions.items():
        case = measured[key]
        if case.status == "blocked":
            continue
        if case.evidence.get("case_sha256") != contract_digest(definition) or case.evidence.get("expected") != definition.expected.model_dump(mode="json"):
            raise RunnerError("VERIFICATION_CASE_DEFINITION_CHANGED")
        worker = case.evidence.get("worker")
        order, core_error = _canonical(definition, candidate) if definition.action == "order_submit" else (None, None)
        needs_worker = definition.action == "page_get" and definition.page_id in {"index", "checkout", "confirmation"} or definition.action == "order_submit" and core_error is None
        if worker is None:
            if case.status == "pass" and needs_worker:
                raise RunnerError("VERIFICATION_WORKER_EVIDENCE_MISSING")
            continue
        if not isinstance(worker, dict):
            raise RunnerError("VERIFICATION_WORKER_EVIDENCE_INVALID")
        prefix = directory / "cases" / (key[0] + "_" + key[1])
        for suffix, limit in (("stdout", 262144), ("stderr", 65536)):
            expected = worker.get(suffix + "_sha256")
            if expected is not None:
                data = _read_file(Path(str(prefix) + "." + suffix), limit)
                if hashlib.sha256(data).hexdigest() != expected or len(data) != worker.get(suffix + "_bytes"):
                    raise RunnerError("VERIFICATION_WORKER_STREAM_CHANGED")
        for suffix in ("before", "after"):
            summary = worker.get("inspect_" + suffix)
            if summary is not None:
                if not isinstance(summary, dict):
                    raise RunnerError("VERIFICATION_INSPECT_EVIDENCE_INVALID")
                raw = _read_file(Path(str(prefix) + f".inspect-{suffix}.json"), 262144)
                info = decode_json_object(raw, 262144)
                if hashlib.sha256(raw).hexdigest() != summary.get("sha256"):
                    raise RunnerError("VERIFICATION_INSPECT_EVIDENCE_INVALID")
                owner = (info.get("Config", {}).get("Labels") or {}).get("planb.verification.owner")
                container_id = worker.get("container_id")
                if not isinstance(owner, str) or not isinstance(container_id, str):
                    raise RunnerError("VERIFICATION_INSPECT_EVIDENCE_INVALID")
                inspect_sandbox(info, candidate.record.runtime_image_digest, candidate.source, owner, container_id)
        if case.status == "pass":
            if worker.get("error_code") is not None or worker.get("cleanup_complete") is not True or worker.get("exit_code") != 0 or worker.get("command_failure") is not None or not worker.get("inspect_before") or not worker.get("inspect_after"):
                raise RunnerError("VERIFICATION_WORKER_EVIDENCE_INVALID")
            raw = _read_file(Path(str(prefix) + ".stdout"), 262144)
            if not raw.endswith(b"\n") or raw.count(b"\n") != 1:
                raise RunnerError("VERIFICATION_WORKER_EVIDENCE_INVALID")
            response = WorkerResponse.model_validate_json(raw)
            request = WorkerRequest(schema_version="1.0", request_id=UUID(str(worker.get("request_id"))),
                candidate_id=selection.candidate_id, operation="render_page" if definition.action == "page_get" else "validate_order",
                method="GET" if definition.action == "page_get" else "POST", page_id=definition.page_id,
                order=order, catalog=candidate.catalog, spec_sha256=candidate.record.spec_sha256)
            validate_worker_response(response, request)
            if definition.action == "page_get":
                parser = _FormNames({product.product_id for product in candidate.catalog.products})
                parser.feed(response.html or "")
                parser.close()
                actual: dict[str, Any] = {"status": 200, "error_code": None, "order_count_delta": 0, "field_names": sorted(parser.names)}
            else:
                accepted = response.accepted is True
                actual = {"status": 201 if accepted else 422, "error_code": None if accepted else "BUSINESS_RULE_VIOLATION",
                    "order_count_delta": int(accepted), "field_names": sorted(_ORDER_FIELDS) if accepted else []}
            expected_response = definition.expected
            if (actual != case.evidence.get("actual") or actual["status"] != expected_response.status
                or actual["error_code"] != expected_response.error_code or actual["order_count_delta"] != expected_response.order_count_delta
                or not set(expected_response.contains_field_names) <= set(actual["field_names"])):
                raise RunnerError("VERIFICATION_WORKER_ASSERTION_CHANGED")


def _validate_fixed_groups(measured: dict[tuple[str, str], CaseResult], suites: SuiteDefinition) -> None:
    for identifier in FIXED_CASE_IDS:
        result = measured[("fixed", identifier)]
        if identifier in _PROOF_GROUPS:
            continue
        variants = [measured[("fixed", case.case_id)] for case in suites.fixed.get(identifier.upper(), ())]
        expected_names = [case.case_id for case in variants]
        extra = result.evidence.get("guard_results")
        expected_extra = _GUARD_COUNTS.get(identifier, int(identifier == "f10"))
        if (result.evidence.get("variants") != expected_names
            or result.evidence.get("variant_sha256") != [contract_digest(case) for case in variants]
            or not isinstance(extra, list) or len(extra) != expected_extra or any(type(item) is not bool for item in extra)):
            raise RunnerError("VERIFICATION_FIXED_GROUP_INVALID")
        passed = bool(variants or extra) and all(case.status == "pass" for case in variants) and all(extra)
        blocked = bool(variants) and all(case.status == "blocked" for case in variants)
        status = "pass" if passed else "blocked" if blocked else "fail"
        if result.status != status:
            raise RunnerError("VERIFICATION_FIXED_GROUP_INVALID")


class VerificationService:
    def __init__(self, cli: DockerCLI, registry: CandidateRegistry, readiness_path: Path) -> None:
        self.cli, self.registry, self.readiness_path = cli, registry, readiness_path

    def load_report(self, selection: VerifyRequest, report_path: Path, *, require_eligible: bool = True) -> VerificationOutcome:
        """Revalidate durable evidence; this grants no serving/admission authority.

        A previously timely certificate may be read after the original job
        deadline. Phase6 must issue its own separately approved serving lease.
        """
        report_raw = _read_file(report_path, 65536)
        report = VerificationReport.model_validate_json(report_raw)
        candidate = self.registry.lookup(selection, now=report.started_at)
        parent = _directory_safe(report_path.absolute().parent)
        allowed = candidate.root / "verifications"
        if not parent.resolve().is_relative_to(allowed.resolve()) or report_path.name != "report.json":
            raise RunnerError("VERIFICATION_REPORT_PATH_INVALID")
        index = decode_json_object(_read_file(parent / "evidence-index.json", 262144), 262144)
        readiness_raw = _read_file(self.readiness_path, 65536)
        runtime = load_readiness(self.readiness_path, self.cli)
        suites = build_suites(candidate)
        expected_binding = ArtifactBinding(spec_sha256=candidate.record.spec_sha256,
            candidate_sha256=selection.candidate_sha256, test_plan_sha256=candidate.record.test_plan_sha256,
            oracle_version=ORACLE_VERSION, oracle_sha256=oracle_sha256(), runtime_image_digest=runtime.image.image_id,
            catalog_sha256=candidate.catalog.sha256, policy_sha256=policy_sha256(), contract_version="1.0")
        required = {"fixed": list(FIXED_CASE_IDS), "authored": [case.case_id for case in candidate.test_plan.cases],
                    "oracle": [case.case_id for case in suites.oracle]}
        if (report.run_id != selection.run_id or report.candidate_id != selection.candidate_id
            or report.artifact_binding != expected_binding
            or report.security_report_sha256 != candidate.record.security_report_sha256
            or report.sandbox_profile_sha256 != SANDBOX_PROFILE_SHA256
            or index.get("schema_version") != "phase5-verification-evidence-1"
            or index.get("report_sha256") != hashlib.sha256(report_raw).hexdigest()
            or index.get("source_job_sha256") != candidate.record.source_job_sha256
            or index.get("registration_sha256") != hashlib.sha256(_read_file(candidate.root / "registration.json", 65536)).hexdigest()
            or index.get("verifier_source_sha256") != verifier_source_digest()
            or index.get("readiness_sha256") != hashlib.sha256(readiness_raw).hexdigest()
            or index.get("source_mode") != candidate.source_job.mode.value
            or index.get("diagnostic_only") != candidate.record.diagnostic_only
            or index.get("required") != required
            or index.get("original_deadline_at") != candidate.record.deadline_at.isoformat()
            or index.get("human_oracle_profile") != suites.profile):
            raise RunnerError("VERIFICATION_EVIDENCE_BINDING_INVALID")
        measured: dict[tuple[str, str], CaseResult] = {}
        entries = index.get("cases")
        if not isinstance(entries, list) or not entries or len(entries) > 250:
            raise RunnerError("VERIFICATION_CASE_EVIDENCE_INVALID")
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("suite") not in {"fixed", "authored", "oracle"}:
                raise RunnerError("VERIFICATION_CASE_EVIDENCE_INVALID")
            suite, identifier = entry.get("suite"), entry.get("case_id")
            if not isinstance(suite, str) or not isinstance(identifier, str) or not identifier.isascii() or not identifier.replace("_", "").isalnum():
                raise RunnerError("VERIFICATION_CASE_EVIDENCE_INVALID")
            data = _read_file(parent / "cases" / f"{suite}_{identifier}.json", 131072)
            case = CaseResult.model_validate_json(data)
            key = (suite, identifier)
            if key in measured or (case.suite, case.case_id) != key or hashlib.sha256(data).hexdigest() != entry.get("sha256"):
                raise RunnerError("VERIFICATION_CASE_EVIDENCE_INVALID")
            measured[key] = case
        _validate_case_measurements(measured, suites, candidate, selection, parent)
        _validate_fixed_groups(measured, suites)
        for identifier, proof_ids in _PROOF_GROUPS.items():
            proof = measured[("fixed", identifier)]
            expected_proofs = [item.sha256 for item in runtime.probes if item.case_id in proof_ids]
            if (proof.status != "pass" or proof.evidence.get("proof_ids") != sorted(proof_ids)
                or proof.evidence.get("proof_sha256") != expected_proofs
                or proof.evidence.get("readiness_sha256") != hashlib.sha256(readiness_raw).hexdigest()
                or proof.evidence.get("prepared_at") != runtime.prepared_at.isoformat()):
                raise RunnerError("VERIFICATION_PROBE_GROUP_INVALID")
        final = {suite: [measured[(suite, identifier)] for identifier in ids if (suite, identifier) in measured] for suite, ids in required.items()}
        actual_counts = [counts(final[suite], tuple(ids)) for suite, ids in required.items()]
        if actual_counts != [report.fixed_tests, report.authored_tests, report.oracle_tests]:
            raise RunnerError("VERIFICATION_COUNTS_CHANGED")
        observed_timeout = report.completed_at > candidate.record.deadline_at or any(case.code is not None and "TIMEOUT" in case.code for case in measured.values())
        elapsed = index.get("verification_elapsed_seconds")
        original_remaining = index.get("original_remaining_seconds")
        expected_remaining = max(0.0, (candidate.record.deadline_at - report.started_at).total_seconds())
        if (not isinstance(elapsed, (int, float)) or isinstance(elapsed, bool)
            or not isinstance(original_remaining, (int, float)) or isinstance(original_remaining, bool)):
            raise RunnerError("VERIFICATION_DEADLINE_EVIDENCE_INVALID")
        if elapsed < 0 or original_remaining != expected_remaining:
            raise RunnerError("VERIFICATION_DEADLINE_EVIDENCE_INVALID")
        observed_timeout |= elapsed >= original_remaining
        if report.timeout != observed_timeout:
            raise RunnerError("VERIFICATION_TIMEOUT_CHANGED")
        eligible = (not candidate.record.diagnostic_only and candidate.source_job.mode == Mode.LIVE
            and candidate.security.fatal_count == 0 and not report.timeout
            and candidate.record.registered_at <= report.started_at <= report.completed_at <= candidate.record.deadline_at
            and all(value.complete() for value in actual_counts))
        if report.eligible != eligible or require_eligible and not eligible:
            raise RunnerError("VERIFICATION_NOT_ELIGIBLE")
        return VerificationOutcome(candidate, report, report_path, tuple(case for values in final.values() for case in values))

    def verify(self, selection: VerifyRequest) -> VerificationOutcome:
        started_at = datetime.now(UTC)
        started_monotonic = time.monotonic()
        oracle_digest = oracle_sha256()
        verifier_digest = verifier_source_digest()
        candidate = self.registry.lookup(selection)
        deadline_budget = DeadlineBudget.bind(candidate.record.deadline_at, started_at=started_at, started_monotonic=started_monotonic)
        registration_digest = hashlib.sha256(_read_file(candidate.root / "registration.json", 65536)).hexdigest()
        readiness_raw = _read_file(self.readiness_path, 65536)
        readiness = load_readiness(self.readiness_path, self.cli)
        if readiness.image.image_id != candidate.record.runtime_image_digest:
            raise RunnerError("VERIFICATION_IMAGE_BINDING_INVALID")
        suites = build_suites(candidate)
        directory = _directory_safe(candidate.root / "verifications" / str(uuid4()), create=True)
        ledger = _directory_safe(directory / "cases", create=True)
        security_ok = (
            candidate.security.fatal_count == 0
            and {check.check_id for check in candidate.security.checks} == REQUIRED_CHECK_IDS
            and candidate.security.policy_version == POLICY_VERSION
            and candidate.security.policy_sha256 == policy_sha256()
            and contract_digest(candidate.security) == candidate.record.security_report_sha256
        )
        broker = DockerBroker(self.cli, self.registry, readiness.image, deadline_budget=deadline_budget)
        fixed: list[CaseResult] = []
        all_cases: list[CaseResult] = []

        def save(identifier: str, variants: list[CaseResult], extra: list[bool] | None = None) -> None:
            observed = bool(variants) or bool(extra)
            passed = observed and all(case.status == "pass" for case in variants) and (extra is None or bool(extra) and all(extra))
            blocked = bool(variants) and all(case.status == "blocked" for case in variants)
            result = CaseResult(case_id=identifier, suite="fixed",
                status="pass" if passed else "blocked" if blocked else "fail",
                code=None if passed else "FIXED_VARIANT_BLOCKED" if blocked else "FIXED_VARIANT_FAILED",
                duration_ms=sum(case.duration_ms for case in variants),
                evidence={"registered_id": identifier.upper(), "variants": [case.case_id for case in variants],
                          "variant_sha256": [contract_digest(case) for case in variants], "guard_results": cast(JsonValue, extra or [])})
            _write_file(ledger / f"fixed_{identifier}.json", canonical_bytes(result))
            fixed.append(result)

        guard_started = time.monotonic()
        guards = guard_checks(candidate, selection, directory / "synthetic-guard-copies")
        guard_ms = max(0, int((time.monotonic() - guard_started) * 1000))
        for fixed_id, definitions in suites.fixed.items():
            identifier = fixed_id.lower()
            if security_ok:
                variants = run_cases(definitions, candidate, broker, selection, suite="fixed", output=ledger)
            else:
                variants = [CaseResult(case_id=case.case_id, suite="fixed", status="blocked", code="SECURITY_GATE_FAILED", duration_ms=0, evidence={}) for case in definitions]
                for variant in variants:
                    _write_file(ledger / f"fixed_{variant.case_id}.json", canonical_bytes(variant))
            all_cases.extend(variants)
            save(identifier, variants, guards.get("f10_unknown_key") if identifier == "f10" else None)
        for identifier in ("f11", "f12", "f13", "f14", "f15", "f16", "f17", "f18", "f24"):
            save(identifier, [], guards[identifier])
        for identifier, proof_ids in _PROOF_GROUPS.items():
            proofs = [proof for proof in readiness.probes if proof.case_id in proof_ids]
            if len(proofs) != len(proof_ids) or {proof.case_id for proof in proofs} != proof_ids:
                raise RunnerError("DOCKER_PROBE_EVIDENCE_MISSING")
            result = CaseResult(case_id=identifier, suite="fixed", status="pass", code=None, duration_ms=0,
                evidence={"registered_id": identifier.upper(), "scope": "measured_trusted_docker_probe",
                    "readiness_sha256": hashlib.sha256(readiness_raw).hexdigest(),
                    "proof_ids": cast(JsonValue, sorted(proof_ids)), "proof_sha256": [proof.sha256 for proof in proofs],
                    "prepared_at": readiness.prepared_at.isoformat()})
            _write_file(ledger / f"fixed_{identifier}.json", canonical_bytes(result))
            fixed.append(result)

        def execute(definitions: Sequence[TestCase], suite: Literal["authored", "oracle"]) -> list[CaseResult]:
            if security_ok:
                return run_cases(definitions, candidate, broker, selection, suite=suite, output=ledger)
            values = [CaseResult(case_id=case.case_id, suite=suite, status="blocked", code="SECURITY_GATE_FAILED", duration_ms=0, evidence={}) for case in definitions]
            for value in values:
                _write_file(ledger / f"{suite}_{value.case_id}.json", canonical_bytes(value))
            return values

        authored = execute(candidate.test_plan.cases, "authored")
        oracle = execute(suites.oracle, "oracle")
        # Recheck after execution; a mid-run policy/image/artifact mutation fails.
        current_candidate = self.registry.lookup(selection, now=started_at)
        if (current_candidate.record != candidate.record
            or hashlib.sha256(_read_file(candidate.root / "registration.json", 65536)).hexdigest() != registration_digest
            or oracle_sha256() != oracle_digest or verifier_source_digest() != verifier_digest):
            raise RunnerError("VERIFIER_OR_BINDING_CHANGED_DURING_RUN")
        load_readiness(self.readiness_path, self.cli)
        if _read_file(self.readiness_path, 65536) != readiness_raw:
            raise RunnerError("RUNTIME_READINESS_CHANGED")
        completed_at = datetime.now(UTC)
        elapsed = time.monotonic() - started_monotonic
        original_remaining = max(0.0, (candidate.record.deadline_at - started_at).total_seconds())
        fixed_counts = counts(fixed, FIXED_CASE_IDS)
        authored_ids = tuple(case.case_id for case in candidate.test_plan.cases)
        oracle_ids = tuple(case.case_id for case in suites.oracle)
        authored_counts, oracle_counts = counts(authored, authored_ids), counts(oracle, oracle_ids)
        results = fixed + authored + oracle
        timeout = completed_at > candidate.record.deadline_at or elapsed >= original_remaining or any(case.code is not None and "TIMEOUT" in case.code for case in [*results, *all_cases])
        report = VerificationReport(
            report_id=uuid4(), run_id=selection.run_id, candidate_id=selection.candidate_id,
            artifact_binding=ArtifactBinding(spec_sha256=candidate.record.spec_sha256,
                candidate_sha256=selection.candidate_sha256, test_plan_sha256=candidate.record.test_plan_sha256,
                oracle_version=ORACLE_VERSION, oracle_sha256=oracle_digest, runtime_image_digest=readiness.image.image_id,
                catalog_sha256=candidate.catalog.sha256, policy_sha256=policy_sha256(), contract_version="1.0"),
            security_report_sha256=candidate.record.security_report_sha256,
            fixed_tests=fixed_counts, authored_tests=authored_counts, oracle_tests=oracle_counts,
            timeout=timeout, sandbox_profile_sha256=SANDBOX_PROFILE_SHA256,
            started_at=started_at, completed_at=completed_at,
            eligible=security_ok and not timeout and not candidate.record.diagnostic_only
                and candidate.source_job.mode == Mode.LIVE
                and all(value.complete() for value in (fixed_counts, authored_counts, oracle_counts)),
        )
        report_path = directory / "report.json"
        _write_file(report_path, canonical_bytes(report))
        _write_file(directory / "evidence-index.json", json.dumps({
            "schema_version": "phase5-verification-evidence-1", "report_sha256": contract_digest(report),
            "source_job_sha256": candidate.record.source_job_sha256,
            "readiness_path": str(self.readiness_path.absolute()), "readiness_sha256": hashlib.sha256(readiness_raw).hexdigest(),
            "source_mode": candidate.source_job.mode.value, "diagnostic_only": candidate.record.diagnostic_only,
            "original_deadline_at": candidate.record.deadline_at.isoformat(), "human_oracle_profile": suites.profile,
            "guard_elapsed_ms": guard_ms,
            "verification_elapsed_seconds": elapsed, "original_remaining_seconds": original_remaining,
            "verifier_source_sha256": verifier_digest, "registration_sha256": registration_digest,
            "required": {"fixed": list(FIXED_CASE_IDS), "authored": list(authored_ids), "oracle": list(oracle_ids)},
            "cases": [{"suite": case.suite, "case_id": case.case_id, "sha256": contract_digest(case)} for case in [*results, *all_cases]],
        }, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8"))
        return VerificationOutcome(candidate, report, report_path, tuple(results))
