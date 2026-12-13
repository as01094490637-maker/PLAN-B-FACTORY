"""Evidence aggregation and adversarial controls; never execute candidate code."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from apps.runner.contracts import RunnerError
from apps.runner.docker_cli import CommandResult
from apps.runner.evaluation_types import CaseResult
from apps.runner.guards import guard_checks
from apps.runner.harness import _FormNames
from apps.runner.image import ImageReceipt
from apps.runner.probes import REQUIRED_PROBE_IDS
from apps.runner.readiness import (
    ProbeEvidence,
    RuntimeReadiness,
    load_readiness,
    probe_source_digest,
)
from apps.runner.suites import build_suites
from apps.runner.verification import FIXED_CASE_IDS, _validate_case_measurements, counts
from packages.contracts.common import contract_digest
from tests.unit.test_phase5_runner import Source, invocation, registered, select

pytest_plugins = ["tests.unit.test_phase5_runner"]

pytestmark = pytest.mark.phase5


def result(identifier: str, status: str = "pass") -> CaseResult:
    return CaseResult.model_validate({"case_id": identifier, "suite": "fixed", "status": status,
        "code": None if status == "pass" else "OBSERVED_FAILURE", "duration_ms": 0, "evidence": {}})


def test_unexecuted_and_failed_cases_cannot_be_counted_as_passing() -> None:
    counted = counts([result("f01"), result("f02", "blocked"), result("f03", "error")], ("f01", "f02", "f03", "f04"))
    assert (counted.required, counted.executed, counted.passed, counted.failed, counted.skipped) == (4, 2, 1, 1, 0)
    assert not counted.complete()


@pytest.mark.parametrize("values", [[result("f01"), result("f01")], [result("unregistered")]])
def test_unregistered_or_duplicated_case_ids_cannot_bypass_counts(values: list[CaseResult]) -> None:
    with pytest.raises(RunnerError, match="VERIFICATION_CASE_IDS_INVALID"):
        counts(values, ("f01",))


def test_all_registered_fixed_cases_are_required() -> None:
    assert len(FIXED_CASE_IDS) == 24 and FIXED_CASE_IDS == tuple(f"f{i:02d}" for i in range(1, 25))


def test_human_oracle_uses_evidence_instead_of_spec_answers(source: Source, tmp_path: Path) -> None:
    _, candidate = registered(source, tmp_path, diagnostic_only=True)
    definitions = build_suites(candidate)
    assert definitions.profile == "a"
    assert definitions.oracle[0].request is not None
    assert definitions.oracle[0].request.items[0].quantity == 3
    assert definitions.oracle[0].expected.status == 422
    assert definitions.oracle[1].expected.status == 201


def test_adversarial_guards_reject_all_mutations_without_altering_candidate(source: Source, tmp_path: Path) -> None:
    registry, candidate = registered(source, tmp_path, diagnostic_only=True)
    before = candidate.files()
    observed = guard_checks(candidate, select(candidate), tmp_path / "disposable")
    assert set(observed) == {"f10_unknown_key", "f11", "f12", "f13", "f14", "f15", "f16", "f17", "f18", "f24"}
    assert all(all(values) for values in observed.values()), observed
    assert registry.lookup(select(candidate)).files() == before


def test_passed_booleans_without_measured_probe_artifacts_cannot_open_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.runner import readiness
    from apps.runner.broker import SANDBOX_PROFILE_SHA256

    monkeypatch.setattr(readiness, "validate_image", lambda *_: None)
    image = ImageReceipt(image_id="sha256:" + "a" * 64, source_sha256="b" * 64,
        requirements_sha256="c" * 64, built_at=datetime.now(UTC))
    proofs = []
    for identifier in sorted(REQUIRED_PROBE_IDS):
        value: dict[str, Any] = {"case_id": identifier, "passed": True, "error_code": None,
            "evidence": {"image_id": image.image_id, "sandbox_profile_sha256": SANDBOX_PROFILE_SHA256,
                         "cleanup": {"complete": True}}}
        data = json.dumps(value).encode()
        (tmp_path / f"{identifier}.json").write_bytes(data)
        proofs.append(ProbeEvidence(case_id=identifier, relative_path=f"{identifier}.json", sha256=hashlib.sha256(data).hexdigest()))
    receipt = RuntimeReadiness(image=image, sandbox_profile_sha256=SANDBOX_PROFILE_SHA256,
        probe_source_sha256=probe_source_digest(), prepared_at=datetime.now(UTC), probes=proofs)
    (tmp_path / "readiness.json").write_text(receipt.model_dump_json(), encoding="utf-8")
    with pytest.raises(RunnerError, match="PROBE_OBSERVATIONS_INVALID"):
        load_readiness(tmp_path / "readiness.json", None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("html", "usable"),
    [
        ('<form action="/checkout" method="POST"><input name="customer_alias"><input name="quantity__rice"><input name="pickup_time"><button>Order</button></form>', True),
        ('<form action="/checkout" method="POST"></form><form action="/wrong" method="POST"><input name="customer_alias"><input name="quantity__rice"><input name="pickup_time"><button>Order</button></form>', False),
        ('<form action="/checkout" method="POST"><input name="customer_alias"><button>Order</button></form><form action="/checkout" method="POST"><input name="quantity__rice"><input name="pickup_time"></form>', False),
        ('<form action="/checkout" method="POST"><fieldset disabled><fieldset></fieldset><input name="customer_alias"><input name="quantity__rice"><input name="pickup_time"><button>Order</button></fieldset></form>', False),
        ('<form action="/checkout" method="POST"><input name="customer_alias"><input name="quantity__rice"><input name="pickup_time"><form><button>Order</button></form></form>', False),
        ('<form action="/checkout" method="POST"><input name="customer_alias"><input name="quantity__rice"><input name="pickup_time"><button>Order</button>', False),
    ],
)
def test_a_single_complete_enabled_post_form_is_required(html: str, usable: bool) -> None:
    parser = _FormNames({"rice"})
    parser.feed(html)
    parser.close()
    assert parser.usable_checkout({"customer_alias", "quantity__rice", "pickup_time"}) is usable


def test_disabled_controls_do_not_count_as_a_usable_generated_order_form() -> None:
    parser = _FormNames({"rice"})
    parser.feed('<form action="/checkout" method="POST"><input name="customer_alias" disabled><input name="quantity__rice"><input name="pickup_time" disabled><button>Order</button></form>')
    assert parser.post_checkout_form and parser.submit_control
    assert "pickup_time" in parser.names and "pickup_time" not in parser.enabled_names
    assert "customer_alias" not in parser.enabled_names


def test_invalid_create_stdout_still_cleans_owned_container_by_unique_name(source: Source, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.runner import broker

    registry, candidate = registered(source, tmp_path, diagnostic_only=True)
    monkeypatch.setattr(broker, "validate_image", lambda *_: None)

    class FakeCLI:
        def __init__(self) -> None:
            self.owner = ""
            self.removed = False
            self.started = False

        def inspect(self, identifier: str) -> dict[str, Any]:
            return {"Id": "d" * 64, "Name": "/pbf-verify-" + self.owner, "Config": {"Labels": {"planb.verification.owner": self.owner}}, "State": {"Running": False}}

        def run(self, args: list[str], **kwargs: Any) -> CommandResult:
            if args[0] == "create":
                self.owner = next(value.split("=", 1)[1] for value in args if value.startswith("planb.verification.owner="))
                return CommandResult(0, b"malformed-id\n", b"", 0, None)
            if args[0] == "start":
                self.started = True
            if args[0] == "inspect":
                if self.removed:
                    return CommandResult(1, b"\n", ("error: no such object: " + args[-1]).encode(), 0, None)
                return CommandResult(0, json.dumps(self.inspect("d" * 64)).encode(), b"", 0, None)
            if args[0] == "rm":
                self.removed = True
            return CommandResult(0, b"", b"", 0, None)

    cli = FakeCLI()
    image = ImageReceipt(image_id="sha256:" + "a" * 64, source_sha256="b" * 64, requirements_sha256="c" * 64, built_at=datetime.now(UTC))
    execution = broker.DockerBroker(cli, registry, image).execute(select(candidate), invocation(candidate).request)  # type: ignore[arg-type]
    assert execution.error_code == "CONTAINER_ID_INVALID"
    assert execution.cleanup_complete and cli.removed and not cli.started


@pytest.mark.parametrize("scenario", ["late_create", "never_observed", "foreign_owner"])
def test_create_rpc_timeout_does_not_turn_temporary_absence_into_cleanup_success(source: Source, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str) -> None:
    from apps.runner import broker

    registry, candidate = registered(source, tmp_path, diagnostic_only=True)
    monkeypatch.setattr(broker, "validate_image", lambda *_: None)
    monkeypatch.setattr(broker.time, "sleep", lambda _: None)

    class DelayedCreateCLI:
        def __init__(self) -> None:
            self.owner = ""
            self.name = ""
            self.lookups = 0
            self.removed = False

        def inspect(self, identifier: str) -> dict[str, Any]:
            return {"Id": "e" * 64, "Name": "/" + self.name,
                "Config": {"Labels": {"planb.verification.owner": self.owner if scenario != "foreign_owner" else "somebody_else"}},
                "State": {"Running": False}}

        def run(self, args: list[str], **kwargs: Any) -> CommandResult:
            if args[0] == "create":
                self.owner = next(value.split("=", 1)[1] for value in args if value.startswith("planb.verification.owner="))
                self.name = args[args.index("--name") + 1]
                return CommandResult(1, b"", b"", 10000, "PROCESS_TIMEOUT")
            if args[0] == "inspect":
                self.lookups += 1
                if self.removed or scenario == "never_observed" or self.lookups == 1:
                    return CommandResult(1, b"\n", ("error: no such object: " + args[-1]).encode(), 0, None)
                return CommandResult(0, json.dumps(self.inspect("e" * 64)).encode(), b"", 0, None)
            if args[0] == "rm":
                self.removed = True
            return CommandResult(0, b"", b"", 0, None)

    cli = DelayedCreateCLI()
    image = ImageReceipt(image_id="sha256:" + "a" * 64, source_sha256="b" * 64, requirements_sha256="c" * 64, built_at=datetime.now(UTC))
    observed = broker.DockerBroker(cli, registry, image).execute(select(candidate), invocation(candidate).request)  # type: ignore[arg-type]
    assert observed.error_code == "PROCESS_TIMEOUT" and observed.failure_stage == "create"
    assert observed.container_name == cli.name and observed.owner == cli.owner
    assert observed.cleanup_complete is (scenario == "late_create")
    assert cli.removed is (scenario == "late_create")
    expected_state = "observed_and_removed" if scenario == "late_create" else "unknown_pending"
    assert observed.creation_state == expected_state
    if scenario == "never_observed":
        assert cli.lookups == 4
    journal = candidate.root / "worker-executions" / cli.owner
    assert (journal / "intent.json").is_file()
    outcome = json.loads((journal / "outcome.json").read_bytes())
    assert outcome["creation_state"] == expected_state
    assert outcome["cleanup_complete"] is (scenario == "late_create")


@pytest.mark.parametrize("fault", ["missing_variant", "passed_without_worker"])
def test_loaded_report_requires_complete_measured_variants_and_worker_proof(source: Source, tmp_path: Path, fault: str) -> None:
    _, candidate = registered(source, tmp_path, diagnostic_only=True)
    suites = build_suites(candidate)
    measured = {("fixed", name): result(name) for name in FIXED_CASE_IDS}
    definitions = [("fixed", case) for cases in suites.fixed.values() for case in cases]
    definitions += [("authored", case) for case in candidate.test_plan.cases]
    definitions += [("oracle", case) for case in suites.oracle]
    for suite, definition in definitions:
        measured[(suite, definition.case_id)] = CaseResult.model_validate({
            "case_id": definition.case_id, "suite": suite, "status": "pass", "code": None, "duration_ms": 0,
            "evidence": {"case_sha256": contract_digest(definition), "expected": definition.expected.model_dump(mode="json"), "worker": None},
        })
    if fault == "missing_variant":
        measured.pop(("fixed", "f01_index"))
    code = "VERIFICATION_CASE_SET_INCOMPLETE" if fault == "missing_variant" else "VERIFICATION_WORKER_EVIDENCE_MISSING"
    with pytest.raises(RunnerError, match=code):
        _validate_case_measurements(measured, suites, candidate, select(candidate), tmp_path)


def test_monotonic_budget_cannot_be_renewed_by_wall_clock_rollback(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.runner import broker

    base = datetime(2026, 11, 27, tzinfo=UTC)
    clock = {"wall": base, "mono": 100.0}

    class FakeClock:
        @staticmethod
        def now(tz: Any = None) -> datetime:
            return clock["wall"]  # type: ignore[return-value]

    monkeypatch.setattr(broker, "datetime", FakeClock)
    monkeypatch.setattr(broker.time, "monotonic", lambda: clock["mono"])
    budget = broker.DeadlineBudget.bind(base + timedelta(seconds=1))
    assert budget.remaining() == 1
    clock.update(wall=base - timedelta(seconds=120), mono=102.0)
    assert budget.remaining() == -1


def test_container_budget_reserves_cleanup_and_expires_despite_fresh_job_budget(source: Source, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.runner import broker

    registry, candidate = registered(source, tmp_path, diagnostic_only=True)
    monkeypatch.setattr(broker, "validate_image", lambda *_: None)
    image = ImageReceipt(image_id="sha256:" + "a" * 64, source_sha256="b" * 64, requirements_sha256="c" * 64, built_at=datetime.now(UTC))
    instance = broker.DockerBroker(None, registry, image)  # type: ignore[arg-type]
    instance._container_deadline = 130.0
    monkeypatch.setattr(broker.time, "monotonic", lambda: 124.5)
    assert instance._remaining(candidate) == 0.5
    monkeypatch.setattr(broker.time, "monotonic", lambda: 125.0)
    with pytest.raises(RunnerError, match="CONTAINER_WALL_TIMEOUT"):
        instance._remaining(candidate)
