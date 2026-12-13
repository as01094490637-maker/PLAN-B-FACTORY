"""CLI backend consent and fee boundaries; mocked jobs and loopback HTTP only."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from apps.control_plane.generation import __main__ as cli
from apps.control_plane.generation import ollama as ollama_module
from apps.control_plane.generation.ollama import OllamaAdapter
from packages.contracts.common import Mode

pytestmark = pytest.mark.phase4
MODEL = "qwen2.5-coder:7b"
DIGEST = "a" * 64
BUNDLE = "b" * 64
SYNTHETIC_SECRET = "synthetic-cli-local-boundary-secret"


def test_compact_local_profile_is_explicit_and_forwarded_to_pipeline(
    scenario: Scenario,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(scenario.local_args() + ["--profile", "compact-local-v1"]) == 0
    assert scenario.jobs[0]["profile"] == "compact-local-v1"
    assert scenario.environment.reads == scenario.cloud_keys == []
    capsys.readouterr()


def test_compact_profile_cannot_enter_paid_backend_even_with_cloud_flags(
    scenario: Scenario,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(scenario.cloud_args() + ["--profile", "compact-local-v1"]) == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "COMPACT_PROFILE_MISMATCH"
    assert scenario.environment.reads == scenario.http_requests == scenario.cloud_keys == []


class Environment:
    def __init__(self) -> None:
        self.forbid = True
        self.key: str | None = None
        self.reads: list[str] = []

    def get(self, name: str) -> str | None:
        if self.forbid:
            raise AssertionError("Local or offline paths must not inspect API credentials")
        assert name == "OPENAI_API_KEY"
        self.reads.append(name)
        return self.key


@dataclass
class Scenario:
    root: Path
    run_id: UUID = field(default_factory=uuid4)
    job_id: UUID = field(default_factory=uuid4)
    environment: Environment = field(default_factory=Environment)
    local_configurations: list[tuple[str, str | None]] = field(default_factory=list)
    local_instances: list[OllamaAdapter] = field(default_factory=list)
    cloud_keys: list[str] = field(default_factory=list)
    http_requests: list[httpx.Request] = field(default_factory=list)
    jobs: list[dict[str, Any]] = field(default_factory=list)

    def args(self, mode: str = "LIVE") -> list[str]:
        values = [
            "--mode",
            mode,
            "--registry-root",
            str(self.root / "registry"),
            "--run-id",
            str(self.run_id),
            "--job-id",
            str(self.job_id),
            "--bundle-sha256",
            BUNDLE,
            "--model",
            MODEL,
        ]
        if mode != "LIVE":
            values.extend(["--exchange", str(self.root / "exchange.json")])
        return values

    def local_args(self) -> list[str]:
        return self.args() + ["--backend", "ollama", "--allow-local", "--model-digest", DIGEST]

    def cloud_args(self) -> list[str]:
        return self.args() + [
            "--backend",
            "openai",
            "--allow-live",
            "--budget-usd",
            "0.1",
            "--pricing-version",
            "synthetic-pricing-1",
            "--input-per-million",
            "0.2",
            "--cached-per-million",
            "0.05",
            "--output-per-million",
            "0.8",
        ]


@pytest.fixture
def scenario(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Scenario:
    value = Scenario(tmp_path)
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "os", SimpleNamespace(environ=value.environment))
    monkeypatch.setattr(
        cli, "load_context", lambda _registry, run_id, _hash: SimpleNamespace(run_id=run_id)
    )

    def http_handler(request: httpx.Request) -> httpx.Response:
        value.http_requests.append(request)
        assert request.url.host == "127.0.0.1" and request.url.port == 11434
        assert request.method == "GET"
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.16"})
        assert request.url.path == "/api/tags"
        return httpx.Response(
            200, json={"models": [{"name": MODEL, "model": MODEL, "digest": DIGEST}]}
        )

    transport = httpx.MockTransport(http_handler)
    original_client = httpx.Client

    def bounded_client(**options: Any) -> httpx.Client:
        assert options.get("transport") is transport, "No live network is permitted in this test"
        assert options["trust_env"] is False and options["follow_redirects"] is False
        return original_client(**options)

    monkeypatch.setattr(httpx, "Client", bounded_client)

    def local_factory(model: str, *, expected_model_digest: str | None = None) -> OllamaAdapter:
        value.local_configurations.append((model, expected_model_digest))
        instance = OllamaAdapter(
            model, transport=transport, expected_model_digest=expected_model_digest
        )
        value.local_instances.append(instance)
        return instance

    monkeypatch.setattr(ollama_module, "OllamaAdapter", local_factory)

    def cloud_factory(key: str) -> SimpleNamespace:
        value.cloud_keys.append(key)
        return SimpleNamespace(mode=Mode.LIVE)

    monkeypatch.setattr(cli, "LiveAdapter", cloud_factory)

    def forbidden_adapter(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("Rejected local options must not construct an offline adapter")

    monkeypatch.setattr(cli, "FakeAdapter", forbidden_adapter)
    monkeypatch.setattr(cli, "RecordedAdapter", forbidden_adapter)
    monkeypatch.setattr(cli, "load_recorded_exchange", forbidden_adapter)

    class Pipeline:
        def __init__(self, adapter: Any, model: str, **options: Any) -> None:
            self.adapter = adapter
            value.jobs.append({"adapter": adapter, "model": model, **options})

        def run(self, context: Any, store: Any) -> SimpleNamespace:
            assert context.run_id == store.run_id == value.run_id
            store.write_json(
                "report.json",
                {"mode": self.adapter.mode.value, "verification_status": "NOT_VERIFIED"},
            )
            return SimpleNamespace(
                job_id=store.job_id,
                run_id=store.run_id,
                mode=self.adapter.mode,
                status="GENERATED",
                failure_code=None,
                calls=[],
                verification_status="NOT_VERIFIED",
            )

    monkeypatch.setattr(cli, "GenerationPipeline", Pipeline)
    return value


def test_local_backend_requires_its_own_explicit_opt_in_before_keys_or_http(
    scenario: Scenario,
    capsys: pytest.CaptureFixture[str],
) -> None:
    arguments = scenario.local_args()
    arguments.remove("--allow-local")
    assert cli.main(arguments) == 1
    assert json.loads(capsys.readouterr().out) == {
        "status": "REJECTED",
        "error_code": "LOCAL_OPT_IN_REQUIRED",
        "mode": "LIVE",
    }
    assert not scenario.environment.reads and not scenario.cloud_keys and not scenario.http_requests
    assert not scenario.local_configurations and not scenario.jobs
    assert not (scenario.root / "generation_workspace").exists()


def test_local_live_forwards_digest_without_keys_cloud_adapter_or_price_and_preserves_mode(
    scenario: Scenario,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(scenario.local_args()) == 0
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert scenario.local_configurations == [(MODEL, DIGEST)]
    assert len(scenario.local_instances) == 1
    assert scenario.local_instances[0].expected_model_digest == DIGEST
    assert scenario.environment.reads == scenario.cloud_keys == []
    assert [request.url.path for request in scenario.http_requests] == ["/api/version", "/api/tags"]
    assert all("authorization" not in request.headers for request in scenario.http_requests)
    assert scenario.jobs[0]["pricing"] is None
    assert scenario.jobs[0]["limits"].request_timeout_seconds == 240
    assert scenario.jobs[0]["adapter"].mode == Mode.LIVE
    assert result["mode"] == "LIVE" and result["status"] == "GENERATED"
    assert result["verification_status"] == "NOT_VERIFIED"
    saved = json.loads(Path(result["report_path"]).read_bytes())
    assert saved["mode"] == "LIVE" and saved["verification_status"] == "NOT_VERIFIED"
    assert SYNTHETIC_SECRET not in captured.out + captured.err


@pytest.mark.parametrize(
    ("option", "value"),
    [
        ("--budget-usd", "0.1"),
        ("--pricing-version", "not-applicable"),
        ("--input-per-million", "0.2"),
        ("--cached-per-million", "0.0"),
        ("--output-per-million", "0.8"),
    ],
)
def test_local_does_not_silently_accept_any_cloud_budget_or_pricing_option(
    scenario: Scenario,
    capsys: pytest.CaptureFixture[str],
    option: str,
    value: str,
) -> None:
    assert cli.main(scenario.local_args() + [option, value]) == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "LOCAL_PRICING_NOT_APPLICABLE"
    assert not scenario.local_configurations and not scenario.jobs and not scenario.http_requests
    assert scenario.environment.reads == scenario.cloud_keys == []


def test_local_and_paid_live_opt_ins_cannot_be_combined(
    scenario: Scenario,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(scenario.local_args() + ["--allow-live"]) == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "LOCAL_OPT_IN_REQUIRED"
    assert not scenario.environment.reads and not scenario.http_requests
    assert not scenario.local_configurations


def test_paid_cloud_keeps_its_existing_opt_in_and_api_key_requirement(
    scenario: Scenario,
    capsys: pytest.CaptureFixture[str],
) -> None:
    arguments = scenario.cloud_args()
    arguments.remove("--allow-live")
    assert cli.main(arguments) == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "LIVE_OPT_IN_REQUIRED"
    assert scenario.environment.reads == scenario.cloud_keys == []
    scenario.environment.forbid = False
    assert cli.main(scenario.cloud_args()) == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "OPENAI_API_KEY_MISSING"
    assert scenario.environment.reads == ["OPENAI_API_KEY"] and scenario.cloud_keys == []
    assert not scenario.local_configurations and not scenario.http_requests and not scenario.jobs


def test_fake_and_recorded_reject_each_local_backend_configuration_before_loading_sources(
    scenario: Scenario,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for mode in ("FAKE", "RECORDED"):
        for options in (["--allow-local"], ["--backend", "ollama"], ["--model-digest", DIGEST]):
            assert cli.main(scenario.args(mode) + options) == 1
            result = json.loads(capsys.readouterr().out)
            assert result == {
                "status": "REJECTED",
                "error_code": "OFFLINE_EXCHANGES_REQUIRED",
                "mode": mode,
            }
    assert not scenario.environment.reads and not scenario.cloud_keys
    assert not scenario.local_configurations and not scenario.http_requests
    assert scenario.jobs == []


def test_cli_expected_digest_mismatch_fails_before_job_files_are_created(
    scenario: Scenario,
    capsys: pytest.CaptureFixture[str],
) -> None:
    arguments = scenario.local_args()
    arguments[arguments.index("--model-digest") + 1] = "f" * 64
    assert cli.main(arguments) == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "LOCAL_MODEL_DIGEST_MISMATCH"
    assert scenario.local_configurations == [(MODEL, "f" * 64)]
    assert len(scenario.http_requests) == 2 and not scenario.jobs and not scenario.local_instances
    assert not (scenario.root / "generation_workspace").exists()


def test_local_live_cannot_relabel_recorded_exchanges_as_fresh_local_inference(
    scenario: Scenario,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        cli.main(scenario.local_args() + ["--exchange", str(scenario.root / "exchange.json")]) == 1
    )
    assert json.loads(capsys.readouterr().out)["error_code"] == "LOCAL_OPT_IN_REQUIRED"
    assert not scenario.local_configurations and not scenario.http_requests and not scenario.jobs
    assert scenario.environment.reads == scenario.cloud_keys == []
