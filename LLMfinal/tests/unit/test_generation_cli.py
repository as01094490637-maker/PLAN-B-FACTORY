"""CLI policy tests replace adapters/jobs; no real model or network is invoked."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from apps.control_plane.generation import __main__ as cli
from apps.control_plane.generation.types import GenerationError
from packages.contracts.common import Mode

pytestmark = pytest.mark.phase4
SYNTHETIC_SECRET = "synthetic-cli-secret-never-production"
BUNDLE_HASH = "a" * 64


class _Environment:
    def __init__(self) -> None:
        self.key: str | None = None
        self.forbid_access = False
        self.reads: list[str] = []

    def get(self, name: str) -> str | None:
        if self.forbid_access:
            raise AssertionError("Offline mode must not inspect model credentials")
        self.reads.append(name)
        assert name == "OPENAI_API_KEY"
        return self.key


@dataclass
class _Harness:
    root: Path
    run_id: UUID = field(default_factory=uuid4)
    job_id: UUID = field(default_factory=uuid4)
    environment: _Environment = field(default_factory=_Environment)
    adapters: list[str] = field(default_factory=list)
    live_keys: list[str] = field(default_factory=list)
    contexts: list[tuple[Path, UUID, str]] = field(default_factory=list)
    jobs: list[dict[str, Any]] = field(default_factory=list)
    status: str = "GENERATED"
    failure_code: str | None = None

    def args(self, mode: str) -> list[str]:
        args = [
            "--mode", mode,
            "--registry-root", str(self.root / "registry"),
            "--run-id", str(self.run_id),
            "--job-id", str(self.job_id),
            "--bundle-sha256", BUNDLE_HASH,
            "--model", "reviewed-synthetic-model",
        ]
        if mode != "LIVE":
            args.extend(["--exchange", str(self.root / "synthetic-exchange.json")])
        return args

    def live_args(self) -> list[str]:
        return self.args("LIVE") + [
            "--allow-live", "--budget-usd", "0.25", "--pricing-version", "reviewed-test-v1",
            "--input-per-million", "0.2", "--cached-per-million", "0.05",
            "--output-per-million", "0.8",
        ]


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Harness:
    scenario = _Harness(tmp_path)
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    # Replace the module's os reference, not the process-global environment.
    monkeypatch.setattr(cli, "os", SimpleNamespace(environ=scenario.environment))

    def no_network(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("A CLI policy test attempted network construction")

    monkeypatch.setattr(httpx, "Client", no_network)
    monkeypatch.setattr(httpx, "AsyncClient", no_network)

    def context(registry: Path, run_id: UUID, bundle_hash: str) -> SimpleNamespace:
        scenario.contexts.append((registry, run_id, bundle_hash))
        return SimpleNamespace(run_id=run_id)

    monkeypatch.setattr(cli, "load_context", context)
    monkeypatch.setattr(
        cli, "load_recorded_exchange", lambda path: SimpleNamespace(reply="synthetic reply")
    )

    def adapter(mode: Mode, value: object) -> SimpleNamespace:
        scenario.adapters.append(mode.value)
        if mode == Mode.LIVE:
            assert isinstance(value, str)
            scenario.live_keys.append(value)
        return SimpleNamespace(mode=mode)

    monkeypatch.setattr(cli, "LiveAdapter", lambda key: adapter(Mode.LIVE, key))
    monkeypatch.setattr(cli, "FakeAdapter", lambda replies: adapter(Mode.FAKE, replies))
    monkeypatch.setattr(cli, "RecordedAdapter", lambda exchanges: adapter(Mode.RECORDED, exchanges))

    class Pipeline:
        def __init__(self, model_adapter: Any, model: str, **options: Any) -> None:
            self.mode = model_adapter.mode
            scenario.jobs.append({"mode": self.mode, "model": model, **options})

        def run(self, frozen_context: Any, store: Any) -> SimpleNamespace:
            assert frozen_context.run_id == store.run_id == scenario.run_id
            report = SimpleNamespace(
                job_id=store.job_id, run_id=store.run_id, mode=self.mode,
                status=scenario.status, failure_code=scenario.failure_code, calls=[],
                verification_status="NOT_VERIFIED",
            )
            store.write_json("report.json", {
                "mode": self.mode.value,
                "status": report.status,
                "verification_status": report.verification_status,
            })
            return report

    monkeypatch.setattr(cli, "GenerationPipeline", Pipeline)
    return scenario


def _remove_option(args: list[str], option: str) -> list[str]:
    index = args.index(option)
    return args[:index] + args[index + 2:]


def test_mode_is_required_before_context_or_adapter_creation(
    harness: _Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as result:
        cli.main(_remove_option(harness.args("FAKE"), "--mode"))
    assert result.value.code == 2
    assert "--mode" in capsys.readouterr().err
    assert harness.contexts == harness.adapters == harness.environment.reads == []


def test_output_root_outside_approved_directories_is_rejected(
    harness: _Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = harness.root / "contracts-must-not-be-written"
    assert cli.main(harness.args("FAKE") + ["--output-root", str(outside)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result == {"status": "REJECTED", "error_code": "OUTPUT_ROOT_NOT_ALLOWED", "mode": "FAKE"}
    assert harness.contexts == harness.adapters == []
    assert not outside.exists()


def test_invalid_or_stale_registered_context_stops_before_adapter_creation(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def stale(*args: Any, **kwargs: Any) -> None:
        raise GenerationError("INVALID_REGISTERED_EVIDENCE")

    monkeypatch.setattr(cli, "load_context", stale)
    assert cli.main(harness.live_args()) == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "INVALID_REGISTERED_EVIDENCE"
    assert harness.adapters == harness.environment.reads == []
    assert not (harness.root / "generation_workspace").exists()


def test_live_requires_opt_in_before_reading_key_or_constructing_adapter(
    harness: _Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    args = harness.live_args()
    args.remove("--allow-live")
    assert cli.main(args) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["error_code"] == "LIVE_OPT_IN_REQUIRED"
    assert result["mode"] == "LIVE"
    assert harness.adapters == harness.environment.reads == []


@pytest.mark.parametrize("missing", ["--budget-usd", "--pricing-version", "--input-per-million"])
def test_live_requires_explicit_budget_and_each_pricing_component(
    harness: _Harness, capsys: pytest.CaptureFixture[str], missing: str
) -> None:
    assert cli.main(_remove_option(harness.live_args(), missing)) == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "LIVE_BUDGET_AND_PRICING_REQUIRED"
    assert harness.adapters == harness.environment.reads == []


def test_live_without_api_key_never_constructs_adapter(
    harness: _Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(harness.live_args()) == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "OPENAI_API_KEY_MISSING"
    assert harness.environment.reads == ["OPENAI_API_KEY"]
    assert harness.adapters == []


def test_live_explicit_configuration_passes_exact_budget_without_printing_key(
    harness: _Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    harness.environment.key = SYNTHETIC_SECRET
    output = harness.root / "tmp" / "generation-results"
    assert cli.main(harness.live_args() + ["--output-root", str(output)]) == 0
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert harness.adapters == ["LIVE"]
    assert harness.live_keys == [SYNTHETIC_SECRET]
    assert harness.jobs[0]["limits"].max_cost_usd == Decimal("0.25")
    assert harness.jobs[0]["pricing"].version == "reviewed-test-v1"
    assert harness.jobs[0]["pricing"].input_per_million == Decimal("0.2")
    assert result["mode"] == "LIVE"
    assert result["verification_status"] == "NOT_VERIFIED"
    assert Path(result["report_path"]).is_relative_to(output)
    assert Path(result["report_path"]).is_file()
    assert SYNTHETIC_SECRET not in captured.out + captured.err


@pytest.mark.parametrize("mode", ["FAKE", "RECORDED"])
def test_offline_modes_do_not_access_credentials_or_construct_live_network(
    harness: _Harness, capsys: pytest.CaptureFixture[str], mode: str
) -> None:
    harness.environment.key = SYNTHETIC_SECRET
    harness.environment.forbid_access = True
    assert cli.main(harness.args(mode)) == 0
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert harness.adapters == [mode]
    assert harness.live_keys == harness.environment.reads == []
    assert harness.jobs[0]["pricing"] is None
    assert result["mode"] == mode
    assert result["status"] == "GENERATED"
    assert result["verification_status"] == "NOT_VERIFIED"
    assert "LIVE" not in captured.out
    assert SYNTHETIC_SECRET not in captured.out + captured.err
    assert harness.contexts == [(harness.root / "registry", harness.run_id, BUNDLE_HASH)]


def test_offline_mode_rejects_live_opt_in_instead_of_silently_switching(
    harness: _Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    harness.environment.forbid_access = True
    assert cli.main(harness.args("RECORDED") + ["--allow-live"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["mode"] == "RECORDED"
    assert result["error_code"] == "OFFLINE_EXCHANGES_REQUIRED"
    assert harness.adapters == harness.environment.reads == []


def test_nonfinite_budget_is_rejected_before_key_access(
    harness: _Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    args = harness.live_args()
    args[args.index("--budget-usd") + 1] = "NaN"
    assert cli.main(args) == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "INVALID_JOB_CONFIGURATION"
    assert harness.adapters == harness.environment.reads == []


def test_configuration_exception_text_and_secret_are_not_printed(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def failing(*args: Any, **kwargs: Any) -> None:
        raise OSError("private path and Authorization: Bearer " + SYNTHETIC_SECRET)

    monkeypatch.setattr(cli, "load_context", failing)
    assert cli.main(harness.args("FAKE")) == 1
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert result == {"status": "REJECTED", "error_code": "INVALID_JOB_CONFIGURATION", "mode": "FAKE"}
    assert SYNTHETIC_SECRET not in captured.out + captured.err
    assert "private path" not in captured.out + captured.err
    assert harness.adapters == []


def test_rejected_job_retains_mode_and_unverified_status(
    harness: _Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    harness.status, harness.failure_code = "REJECTED", "INVALID_OUTPUT_SCHEMA"
    assert cli.main(harness.args("FAKE")) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["mode"] == "FAKE"
    assert result["status"] == "REJECTED"
    assert result["failure_code"] == "INVALID_OUTPUT_SCHEMA"
    assert result["verification_status"] == "NOT_VERIFIED"
