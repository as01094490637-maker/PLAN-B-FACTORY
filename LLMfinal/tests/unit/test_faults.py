"""Development-only faults simulate an app outage without DB or process control."""

from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest

from apps.primary.app import create_app
from apps.primary.settings import PrimarySettings
from packages.contracts.models import CanonicalOrderRequest, StoredOrder

pytestmark = pytest.mark.phase3
ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = ROOT / "evidence/dev_a/catalog.json"
GATEWAY_TOKEN = "phase3-synthetic-gateway-capability-unique"
FAULT_TOKEN = "phase3-synthetic-fault-capability-different"


class ReadOnlyFakeRepository:
    def __init__(self) -> None:
        self.order_calls = 0

    def ready(self) -> bool:
        return True

    def submit(
        self, request: CanonicalOrderRequest, key: UUID, epoch: int
    ) -> tuple[StoredOrder, bool]:
        self.order_calls += 1
        raise AssertionError("Fault controls must not call an order writer")

    def get(self, order_ref: UUID) -> StoredOrder | None:
        self.order_calls += 1
        return None


def settings(enabled: bool = True) -> PrimarySettings:
    return PrimarySettings(
        "synthetic-unused-dsn",
        GATEWAY_TOKEN,
        CATALOG_PATH,
        enable_dev_faults=enabled,
        fault_token=FAULT_TOKEN,
    )


def fault_headers(token: str = FAULT_TOKEN) -> dict[str, str]:
    return {"Authorization": "Bearer " + token}


def test_fault_endpoint_is_absent_by_default() -> None:
    repo = ReadOnlyFakeRepository()
    app = create_app(settings(False), repo)
    assert "/internal/dev/fault" not in {route.path for route in app.routes}

    async def scenario() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            result = await client.post(
                "/internal/dev/fault",
                headers=fault_headers(),
                json={"scenario": "readiness_failure"},
            )
            assert result.status_code == 404
            assert (await client.get("/health/ready")).status_code == 200

    asyncio.run(scenario())
    assert repo.order_calls == 0


@pytest.mark.parametrize(
    "token", [None, GATEWAY_TOKEN, "wrong-fault-capability-that-does-not-match"]
)
def test_only_the_fault_capability_can_change_fault_state(token: str | None) -> None:
    repo = ReadOnlyFakeRepository()

    async def scenario() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(settings(), repo)),
            base_url="http://testserver",
        ) as client:
            result = await client.post(
                "/internal/dev/fault",
                headers={} if token is None else fault_headers(token),
                json={"scenario": "readiness_failure"},
            )
            assert result.status_code == 401
            assert (await client.get("/health/ready")).status_code == 200

    asyncio.run(scenario())


def test_real_fault_response_blocks_business_endpoints_but_keeps_liveness_and_authentication() -> (
    None
):
    repo = ReadOnlyFakeRepository()

    async def scenario() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(settings(), repo)),
            base_url="http://testserver",
        ) as client:
            activated = await client.post(
                "/internal/dev/fault",
                headers=fault_headers(),
                json={"scenario": "readiness_failure"},
            )
            assert activated.status_code == 200 and activated.json() == {
                "scenario": "readiness_failure",
                "fault_active": True,
            }
            assert (await client.get("/health/live")).status_code == 200
            assert (await client.get("/health/ready")).status_code == 503
            assert (await client.get("/api/catalog")).status_code == 401
            for path in ("/api/catalog", "/api/orders/" + str(uuid4())):
                result = await client.get(path, headers=fault_headers(GATEWAY_TOKEN))
                assert result.status_code == 503 and result.json()["code"] == "PRIMARY_DEV_FAULT"
            result = await client.post("/api/orders", headers=fault_headers(GATEWAY_TOKEN), json={})
            assert result.status_code == 503
            cleared = await client.post(
                "/internal/dev/fault", headers=fault_headers(), json={"scenario": "clear"}
            )
            assert cleared.json() == {"scenario": "clear", "fault_active": False}
            assert (await client.get("/health/ready")).status_code == 200
            assert (
                await client.get("/api/catalog", headers=fault_headers(GATEWAY_TOKEN))
            ).status_code == 200

    asyncio.run(scenario())
    assert repo.order_calls == 0


@pytest.mark.parametrize(
    "raw",
    [
        b'{"scenario":"clear","shell":"stop"}',
        b'{"scenario":"stop"}',
        b'{"scenario":"clear; rm"}',
        b'{"scenario":"readiness_failure","scenario":"clear"}',
        b'{"scenario":true}',
        b"[]",
    ],
)
def test_fault_action_is_a_closed_strict_scenario_and_invalid_input_cannot_clear_it(
    raw: bytes,
) -> None:
    repo = ReadOnlyFakeRepository()

    async def scenario() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(settings(), repo)),
            base_url="http://testserver",
        ) as client:
            await client.post(
                "/internal/dev/fault",
                headers=fault_headers(),
                json={"scenario": "readiness_failure"},
            )
            invalid = await client.post(
                "/internal/dev/fault",
                headers=fault_headers() | {"Content-Type": "application/json"},
                content=raw,
            )
            assert invalid.status_code == 422
            assert (await client.get("/health/ready")).status_code == 503

    asyncio.run(scenario())
    assert repo.order_calls == 0


def test_fault_state_is_only_in_memory_and_restarting_does_not_run_a_writer() -> None:
    repo = ReadOnlyFakeRepository()

    async def scenario() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(settings(), repo)),
            base_url="http://testserver",
        ) as first:
            await first.post(
                "/internal/dev/fault",
                headers=fault_headers(),
                json={"scenario": "readiness_failure"},
            )
            assert (await first.get("/health/ready")).status_code == 503
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(settings(), repo)),
            base_url="http://testserver",
        ) as restarted:
            assert (await restarted.get("/health/ready")).status_code == 200

    asyncio.run(scenario())
    assert repo.order_calls == 0


@pytest.mark.parametrize("flag", ["TRUE", "True", "1", "yes", ""])
def test_environment_fault_enable_flag_requires_exact_values(
    monkeypatch: pytest.MonkeyPatch, flag: str
) -> None:
    monkeypatch.setenv("PRIMARY_ENABLE_DEV_FAULTS", flag)
    with pytest.raises(ValueError, match="exactly"):
        PrimarySettings.from_env()


def test_enabled_fault_requires_runtime_and_separate_ascii_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in ("PRIMARY_DATABASE_URL", "PRIMARY_GATEWAY_TOKEN", "PRIMARY_CATALOG_PATH"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PRIMARY_ENABLE_DEV_FAULTS", "true")
    with pytest.raises(ValueError, match="runtime"):
        PrimarySettings.from_env()
    for bad in ("", GATEWAY_TOKEN, "짧은키"):
        with pytest.raises(ValueError, match="separate"):
            PrimarySettings(
                "unused", GATEWAY_TOKEN, CATALOG_PATH, enable_dev_faults=True, fault_token=bad
            )
    configured = settings()
    assert FAULT_TOKEN not in repr(configured) and GATEWAY_TOKEN not in repr(configured)


def test_environment_explicit_true_creates_only_the_enabled_runtime_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    values = {
        "PRIMARY_DATABASE_URL": "unused",
        "PRIMARY_GATEWAY_TOKEN": GATEWAY_TOKEN,
        "PRIMARY_CATALOG_PATH": str(CATALOG_PATH),
        "PRIMARY_ENABLE_DEV_FAULTS": "true",
        "PRIMARY_FAULT_TOKEN": FAULT_TOKEN,
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    configured = PrimarySettings.from_env()
    assert (
        configured is not None
        and configured.enable_dev_faults
        and configured.fault_token == FAULT_TOKEN
    )
