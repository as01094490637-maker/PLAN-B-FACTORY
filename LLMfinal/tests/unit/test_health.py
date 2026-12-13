"""The health scaffold must never claim to implement a ready order service."""

import asyncio
import importlib

import httpx
import pytest

from apps.primary.app import create_app

pytestmark = pytest.mark.phase1


@pytest.fixture(autouse=True)
def scaffold_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise the explicit no-credential profile regardless of the caller's env."""
    for name in ("PRIMARY_DATABASE_URL", "PRIMARY_GATEWAY_TOKEN", "PRIMARY_CATALOG_PATH"):
        monkeypatch.delenv(name, raising=False)


def test_liveness_and_readiness_are_distinct_without_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("OPENAI_API_KEY", "PG_PASSWORD", "DATABASE_URL", "PGHOST", "PGPORT"):
        monkeypatch.delenv(name, raising=False)

    async def requests() -> tuple[httpx.Response, httpx.Response]:
        transport = httpx.ASGITransport(app=create_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.get("/health/live"), await client.get("/health/ready")

    live, ready = asyncio.run(requests())

    assert live.status_code == 200
    assert live.json() == {
        "status": "alive",
        "phase": 1,
        "service": "primary",
        "scope": "health_scaffold",
    }
    assert ready.status_code == 503
    assert ready.json() == {
        "status": "not_ready",
        "phase": 1,
        "service": "primary",
        "reason": "phase1_business_not_implemented",
    }


def test_scaffold_does_not_expose_business_or_admin_routes() -> None:
    app = create_app()
    assert {route.path for route in app.routes} == {"/health/live", "/health/ready"}

    async def requests() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            assert (await client.get("/api/orders")).status_code == 404
            assert (await client.post("/api/orders", json={})).status_code == 404
            assert (await client.post("/admin/runs/example/approve", json={})).status_code == 404

    asyncio.run(requests())


@pytest.mark.parametrize("package", ("control_plane", "gateway", "generated_runtime", "runner"))
def test_other_app_package_roots_remain_inert_on_import(package: str) -> None:
    module = importlib.import_module(f"apps.{package}")
    assert not hasattr(module, "create_app")
