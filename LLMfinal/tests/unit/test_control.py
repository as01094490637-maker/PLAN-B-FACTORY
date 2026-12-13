"""Control-plane sequencing, failure containment and local capability boundaries."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from apps.control_plane.app import Monitor, create_app
from apps.control_plane.client import ControlError, GatewayClient
from apps.control_plane.coordinator import RecoveryCoordinator
from apps.control_plane.detector import DetectorObservation
from apps.control_plane.evidence import EvidenceValidationError
from apps.control_plane.fence import FenceController, FenceError, FenceSnapshot
from apps.control_plane.settings import ROOT, ControlSettings
from packages.contracts.models import (
    AppendEventPayload,
    CreateRunPayload,
    FailureEventPayload,
    IncidentSignal,
    StageEventPayload,
    TransitionPayload,
    WorkflowCommand,
)

pytestmark = pytest.mark.phase3
HASH = "a" * 64


def signal(confirmed: bool = True) -> IncidentSignal:
    return IncidentSignal.model_validate_json(
        json.dumps(
            {
                "incident_id": str(uuid4()),
                "service": "primary",
                "checks": [
                    {"probe": "readiness", "ok": False, "status": 503, "latency_ms": 1},
                    {"probe": "catalog", "ok": True, "status": 200, "latency_ms": 1},
                ],
                "consecutive_failures": 3 if confirmed else 1,
                "confirmed": confirmed,
                "detected_at": "2026-11-16T01:00:00Z",
            }
        )
    )


class FakeGateway:
    def __init__(self, observed: list[str]) -> None:
        self.observed = observed
        self.active: dict[str, object] | None = None
        self.commands: list[WorkflowCommand] = []
        self.closed = False

    def active_run(self) -> dict[str, object] | None:
        self.observed.append("active_checked")
        return self.active

    def admission(self) -> dict[str, object]:
        self.observed.append("admission_read")
        return {"mode": "PRIMARY", "epoch": 4, "revision": 7, "drained": True}

    def close(self, revision: int, epoch: int) -> dict[str, object]:
        assert (revision, epoch) == (7, 5)
        self.closed = True
        self.observed.append("gateway_closed")
        return {"mode": "NONE", "epoch": 5, "revision": 8, "drained": True}

    def command(self, command: WorkflowCommand) -> dict[str, object]:
        self.commands.append(command)
        if isinstance(command.payload, CreateRunPayload):
            assert self.closed
            self.observed.append("run_created")
            self.active = {
                "run_id": str(uuid4()),
                "incident_id": str(command.payload.incident.incident_id),
                "state": "INCIDENT_CONFIRMED",
                "state_revision": 0,
                "epoch": 5,
            }
        elif isinstance(command.payload, TransitionPayload):
            self.observed.append("transition:" + command.payload.target.value)
            assert self.active is not None
            self.active = {
                **self.active,
                "state": command.payload.target.value,
                "state_revision": int(str(self.active["state_revision"])) + 1,
            }
        elif isinstance(command.payload, AppendEventPayload):
            payload = command.payload.event.payload
            if isinstance(payload, StageEventPayload):
                self.observed.append("stage:" + payload.stage)
            elif isinstance(payload, FailureEventPayload):
                self.observed.append("failure:" + payload.code)
        assert self.active is not None
        return dict(self.active)


class FakeFence:
    def __init__(
        self, observed: list[str], failure: bool = False, inconsistent: bool = False
    ) -> None:
        self.observed, self.failure, self.inconsistent = observed, failure, inconsistent

    def close(self, expected_epoch: int, next_epoch: int) -> FenceSnapshot:
        assert (expected_epoch, next_epoch) == (4, 5)
        self.observed.append("fence_requested")
        if self.failure:
            raise FenceError("simulated secret DSN must not appear in audit")
        return FenceSnapshot("PRIMARY" if self.inconsistent else "NONE", next_epoch)


def coordinator(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    fence_failure: bool = False,
    evidence_failure: bool = False,
    inconsistent_fence: bool = False,
) -> tuple[RecoveryCoordinator, FakeGateway, list[str]]:
    observed: list[str] = []
    gateway = FakeGateway(observed)

    class FakeCollector:
        def collect(
            self, source: Path, incident_id: UUID, run_id: UUID, registry: Path, now: object
        ) -> SimpleNamespace:
            observed.append("evidence_collected")
            assert gateway.closed
            assert gateway.active is not None
            assert gateway.active["incident_id"] == str(incident_id)
            assert gateway.active["run_id"] == str(run_id)
            if evidence_failure:
                raise EvidenceValidationError("INVALID_EVIDENCE", "simulated unsafe evidence")
            return SimpleNamespace(bundle_sha256=HASH)

    monkeypatch.setattr("apps.control_plane.coordinator.EvidenceCollector", FakeCollector)
    return (
        RecoveryCoordinator(
            gateway,
            FakeFence(observed, fence_failure, inconsistent_fence),
            tmp_path / "source",
            tmp_path / "registry",
        ),
        gateway,
        observed,
    )


def test_coordinator_closes_before_fence_then_evidence_and_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    value, gateway, observed = coordinator(tmp_path, monkeypatch)
    incident = signal()
    result = value.handle_incident(incident)
    assert result["state"] == "CONTEXT_READY"
    assert (
        observed.index("gateway_closed")
        < observed.index("fence_requested")
        < observed.index("evidence_collected")
        < observed.index("transition:CONTEXT_READY")
    )
    assert [command.kind for command in gateway.commands] == [
        "create_run",
        "append_event",
        "append_event",
        "transition",
    ]
    assert isinstance(gateway.commands[-1].payload, TransitionPayload)
    assert gateway.commands[-1].payload.observed_effect_sha256 == HASH


def test_coordinator_rejects_unconfirmed_without_io(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    value, gateway, observed = coordinator(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="confirmed"):
        value.handle_incident(signal(False))
    assert observed == [] and gateway.commands == []


def test_existing_run_is_returned_without_automatic_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    value, gateway, observed = coordinator(tmp_path, monkeypatch)
    gateway.active = {
        "run_id": str(uuid4()),
        "incident_id": str(uuid4()),
        "state": "RECOVERY_REQUIRED",
        "state_revision": 2,
        "epoch": 5,
    }
    assert value.handle_incident(signal()) == gateway.active
    assert observed == ["active_checked"] and gateway.commands == []


@pytest.mark.parametrize("fence_failure,inconsistent", [(True, False), (False, True)])
def test_fence_failure_never_collects_or_claims_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fence_failure: bool, inconsistent: bool
) -> None:
    value, gateway, observed = coordinator(
        tmp_path, monkeypatch, fence_failure=fence_failure, inconsistent_fence=inconsistent
    )
    result = value.handle_incident(signal())
    assert gateway.closed and result["state"] == "RECOVERY_REQUIRED"
    assert "evidence_collected" not in observed
    assert "transition:CONTEXT_READY" not in observed
    failures = [
        command.payload.event.payload
        for command in gateway.commands
        if isinstance(command.payload, AppendEventPayload)
        and isinstance(command.payload.event.payload, FailureEventPayload)
    ]
    assert len(failures) == 1
    assert failures[0].code == "FENCE_UNAVAILABLE"
    assert "secret" not in failures[0].reason


def test_evidence_failure_records_block_and_requires_manual_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    value, gateway, observed = coordinator(tmp_path, monkeypatch, evidence_failure=True)
    result = value.handle_incident(signal())
    assert result["state"] == "RECOVERY_REQUIRED" and gateway.closed
    assert "stage:primary_fence_closed" in observed
    assert "stage:evidence_ready" not in observed
    assert "transition:CONTEXT_READY" not in observed
    assert "failure:INVALID_EVIDENCE" in observed


def controller_dsn(**overrides: str) -> str:
    values = {
        "host": "127.0.0.1",
        "port": "5433",
        "dbname": "plan_b_factory",
        "user": "controller_fence",
        "password": "synthetic-only-password",
    }
    values.update(overrides)
    return make_conninfo(**values)


@pytest.mark.parametrize(
    "changes",
    [
        {"host": "example.com"},
        {"hostaddr": "203.0.113.10"},
        {"port": "5434"},
        {"dbname": "postgres"},
        {"user": "primary_regular"},
    ],
)
def test_fence_controller_rejects_other_database_capabilities(changes: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        FenceController(controller_dsn(**changes))


def test_fence_controller_pins_hostaddr_ignoring_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PGHOSTADDR", "203.0.113.10")
    value = FenceController(controller_dsn())
    assert conninfo_to_dict(value._dsn)["hostaddr"] == "127.0.0.1"


@pytest.mark.parametrize("expected,next_epoch", [(True, 2), (0, True), (-1, 0), (2, 2), (2, 4)])
def test_invalid_epoch_rejected_before_pg_connect(
    expected: int, next_epoch: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("invalid epoch must not open a DB connection")

    monkeypatch.setattr("apps.control_plane.fence.psycopg.connect", forbidden)
    with pytest.raises(ValueError):
        FenceController(controller_dsn()).close(expected, next_epoch)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com:18000",
        "https://127.0.0.1:18000",
        "http://user:pass@127.0.0.1:18000",
        "http://127.0.0.1:18000/path",
        "http://127.0.0.1:18000?target=evil",
    ],
)
def test_gateway_client_rejects_external_or_credential_urls(url: str) -> None:
    with pytest.raises(ValueError):
        GatewayClient(url, "c" * 40)


def test_gateway_client_does_not_follow_redirect_or_environment_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[httpx.Request] = []
    original = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"Location": "http://example.com/leak"})

    def factory(**kwargs: object) -> httpx.Client:
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return original(**kwargs, transport=httpx.MockTransport(handler))  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", factory)
    with pytest.raises(ControlError):
        GatewayClient("http://127.0.0.1:18000", "c" * 40).admission()
    assert len(seen) == 1
    assert str(seen[0].url) == "http://127.0.0.1:18000/internal/admission"
    assert seen[0].headers["Authorization"] == "Bearer " + "c" * 40


def control_settings() -> ControlSettings:
    return ControlSettings(
        ROOT / "evidence/dev_a",
        ROOT / "tmp/unit-control-registry",
        "http://127.0.0.1:18000",
        "http://127.0.0.1:18001",
        "g" * 40,
        "c" * 40,
        "f" * 40,
        "o" * 40,
        controller_dsn(),
    )


def test_control_settings_require_distinct_capabilities() -> None:
    value = control_settings()
    with pytest.raises(ValueError, match="distinct"):
        ControlSettings(
            value.source_root,
            value.registry_root,
            value.gateway_base_url,
            value.primary_base_url,
            "x" * 40,
            "x" * 40,
            "f" * 40,
            "o" * 40,
            value.fence_dsn,
        )


class FakeMonitor:
    def __init__(self, settings: ControlSettings) -> None:
        self.phase, self.primary_stable, self.last_error = "HEALTHY", False, None
        self.gateway = SimpleNamespace(
            active_run=lambda: None, run=lambda ref: {"run_id": str(ref)}, events=lambda ref: []
        )
        self.pending_signal = None
        self.pending_attempts = 0


def test_operator_http_auth_host_origin_and_invalid_bodies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("apps.control_plane.app.Monitor", FakeMonitor)

    async def scenario() -> None:
        settings = control_settings()
        app = create_app(settings)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:18002"
        ) as client:
            headers = {"Authorization": "Bearer " + settings.operator_token}
            assert (await client.get("/health/live")).status_code == 200
            assert (
                await client.get("/health/live", headers={"Host": "example.com"})
            ).status_code == 403
            assert (await client.get("/admin/status")).status_code == 401
            assert (await client.get("/admin/status", headers=headers)).status_code == 200
            assert (
                await client.post(
                    "/admin/incidents/simulate",
                    json={"scenario": "readiness_failure"},
                    headers=headers | {"Origin": "https://evil.example"},
                )
            ).status_code == 403
            invalid = await client.post(
                "/admin/incidents/simulate",
                json={"scenario": "run_arbitrary_shell"},
                headers=headers,
            )
            assert invalid.status_code == 422 and invalid.json()["code"] == "INVALID_REQUEST"
            duplicate = await client.post(
                "/admin/incidents/simulate",
                content=b'{"scenario":"clear","scenario":"readiness_failure"}',
                headers=headers | {"Content-Type": "application/json"},
            )
            assert duplicate.status_code == 422
            oversized = await client.post(
                "/admin/incidents/simulate",
                content=b"x" * 4097,
                headers=headers | {"Content-Type": "application/json"},
            )
            assert oversized.status_code == 413

    asyncio.run(scenario())


class CycleProber:
    async def sample_async(self) -> list[object]:
        return []


class CycleDetector:
    def __init__(self, incident: IncidentSignal) -> None:
        self.incident = incident
        self.calls = 0

    def observe(self, checks: object, now: object, monotonic: object) -> DetectorObservation:
        self.calls += 1
        return DetectorObservation(
            self.incident if self.calls == 1 else None,
            "CONFIRMED" if self.calls == 1 else "HEALTHY",
            self.calls > 1,
        )


class RetryCoordinator:
    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.signals: list[IncidentSignal] = []

    def handle_incident(self, incident: IncidentSignal) -> dict[str, object]:
        self.signals.append(incident)
        if len(self.signals) <= self.failures:
            raise ControlError("GATEWAY_UNAVAILABLE")
        return {
            "run_id": str(uuid4()),
            "incident_id": str(incident.incident_id),
            "state": "CONTEXT_READY",
            "state_revision": 1,
            "epoch": 1,
        }

    def stage(self, run: object, name: str) -> None:
        return None


def test_monitor_retains_one_shot_signal_until_retry_succeeds() -> None:
    async def scenario() -> None:
        incident = signal()
        monitor = Monitor(control_settings())
        fake_coordinator = RetryCoordinator(failures=1)
        monitor.prober = CycleProber()  # type: ignore[assignment]
        monitor.detector = CycleDetector(incident)  # type: ignore[assignment]
        monitor.coordinator = fake_coordinator  # type: ignore[assignment]
        monitor.gateway = SimpleNamespace(active_run=lambda: None)  # type: ignore[assignment]
        await monitor.cycle()
        assert monitor.pending_signal is not None
        assert monitor.pending_signal.incident_id == incident.incident_id
        assert monitor.pending_attempts == 1
        assert monitor.last_error == "GATEWAY_UNAVAILABLE"
        await monitor.cycle()
        assert [value.incident_id for value in fake_coordinator.signals] == [
            incident.incident_id,
            incident.incident_id,
        ]
        assert monitor.pending_signal is None
        assert monitor.last_error is None

    asyncio.run(scenario())


def test_monitor_retry_budget_preserves_error_across_healthy_probes() -> None:
    async def scenario() -> None:
        incident = signal()
        monitor = Monitor(control_settings())
        fake_coordinator = RetryCoordinator(failures=10)
        monitor.prober = CycleProber()  # type: ignore[assignment]
        monitor.detector = CycleDetector(incident)  # type: ignore[assignment]
        monitor.coordinator = fake_coordinator  # type: ignore[assignment]
        monitor.gateway = SimpleNamespace(active_run=lambda: None)  # type: ignore[assignment]
        await monitor.cycle()
        assert monitor.last_error == "GATEWAY_UNAVAILABLE"
        await monitor.cycle()
        assert monitor.last_error is not None
        assert monitor.pending_signal is not None
        await monitor.cycle()
        await monitor.cycle()
        assert len(fake_coordinator.signals) == 3
        assert monitor.pending_attempts == 3
        assert monitor.pending_signal is not None
        assert monitor.pending_signal.incident_id == incident.incident_id
        assert monitor.last_error == "CONTROL_RETRY_EXHAUSTED"

    asyncio.run(scenario())


def test_control_rejects_deep_json_with_contract_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("apps.control_plane.app.Monitor", FakeMonitor)

    async def scenario() -> None:
        settings = control_settings()
        app = create_app(settings)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:18002"
        ) as client:
            result = await client.post(
                "/admin/incidents/simulate",
                content=b"[" * 1100 + b"]" * 1100,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + settings.operator_token,
                },
            )
            assert result.status_code == 422
            assert result.json()["code"] == "INVALID_REQUEST"

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "path,expected_status", [("/admin/runs/not-a-uuid", 422), ("/admin/unknown-route", 404)]
)
def test_control_routing_errors_use_safe_contract(
    monkeypatch: pytest.MonkeyPatch, path: str, expected_status: int
) -> None:
    monkeypatch.setattr("apps.control_plane.app.Monitor", FakeMonitor)

    async def scenario() -> None:
        settings = control_settings()
        app = create_app(settings)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:18002"
        ) as client:
            result = await client.get(
                path, headers={"Authorization": "Bearer " + settings.operator_token}
            )
            assert result.status_code == expected_status
            assert set(result.json()) == {"code", "message", "request_id", "retryable"}
            assert UUID(result.json()["request_id"])

    asyncio.run(scenario())
