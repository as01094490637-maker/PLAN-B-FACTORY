"""Primary ingress rejects invalid requests before the trusted repository is used."""

from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest

from apps.primary.app import create_app
from apps.primary.service import PrimaryError
from apps.primary.settings import PrimarySettings
from packages.contracts.models import CanonicalOrderRequest, StoredOrder
from packages.contracts.ordering import build_stored_order, load_catalog_json

pytestmark = pytest.mark.phase2
ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = ROOT / "evidence/dev_a/catalog.json"
TOKEN = "synthetic-primary-unit-token-for-isolated-tests"


def order_body() -> dict[str, object]:
    return {
        "schema_version": "1.0",
        "catalog_version": "dev_a_v1",
        "items": [{"product_id": "rice", "quantity": 1}],
        "customer_alias": "Synthetic guest",
        "fields": {"pickup_time": "12:00", "table_number": None, "allergy_memo": None},
    }


class MemoryRepository:
    def __init__(self) -> None:
        self.calls = 0
        self.available = True
        self.failure: Exception | None = None
        self.stored: StoredOrder | None = None

    def ready(self) -> bool:
        return self.available

    def submit(
        self, request: CanonicalOrderRequest, key: UUID, epoch: int
    ) -> tuple[StoredOrder, bool]:
        self.calls += 1
        if self.failure:
            raise self.failure
        if self.stored is not None:
            return self.stored, True
        catalog = load_catalog_json(CATALOG_PATH.read_text(encoding="utf-8"))
        self.stored = build_stored_order(request, key, catalog)
        return self.stored, False

    def get(self, order_ref: UUID) -> StoredOrder | None:
        self.calls += 1
        return self.stored if self.stored and self.stored.order_ref == order_ref else None


def make_app(repo: MemoryRepository):  # type: ignore[no-untyped-def]
    return create_app(PrimarySettings("fake-dsn-never-used", TOKEN, CATALOG_PATH), repo)


def headers() -> dict[str, str]:
    return {
        "Authorization": "Bearer " + TOKEN,
        "Idempotency-Key": str(uuid4()),
        "X-Write-Epoch": "1",
    }


def test_configured_health_and_catalog_do_not_claim_primary_write_admission() -> None:
    repo = MemoryRepository()

    async def scenario() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=make_app(repo)), base_url="http://testserver"
        ) as client:
            assert (await client.get("/health/live")).json()["phase"] == 2
            assert (await client.get("/health/ready")).status_code == 200
            repo.available = False
            assert (await client.get("/health/ready")).status_code == 503
            catalog = await client.get("/api/catalog", headers=headers())
            assert catalog.status_code == 200 and len(catalog.json()["sha256"]) == 64
            assert repo.calls == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("auth", [None, "Bearer wrong", "Basic " + TOKEN, "Bearer "])
def test_authentication_fails_before_repository_or_body_processing(auth: str | None) -> None:
    repo = MemoryRepository()

    async def scenario() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=make_app(repo)), base_url="http://testserver"
        ) as client:
            response = await client.post(
                "/api/orders",
                headers={} if auth is None else {"Authorization": auth},
                content=b"x" * 140_000,
            )
            assert response.status_code == 401
            assert response.json()["code"] == "UNAUTHORIZED"
            assert response.headers["Cache-Control"] == "no-store"

    asyncio.run(scenario())
    assert repo.calls == 0


@pytest.mark.parametrize(
    "name,value",
    [
        ("Idempotency-Key", "bad"),
        ("X-Write-Epoch", "-1"),
        ("X-Write-Epoch", "01"),
        ("X-Write-Epoch", "1.0"),
        ("X-Write-Epoch", str(2**63)),
    ],
)
def test_invalid_identity_headers_never_reach_repository(name: str, value: str) -> None:
    repo = MemoryRepository()

    async def scenario() -> None:
        request_headers = headers()
        request_headers[name] = value
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=make_app(repo)), base_url="http://testserver"
        ) as client:
            response = await client.post("/api/orders", headers=request_headers, json=order_body())
            assert response.status_code == 422

    asyncio.run(scenario())
    assert repo.calls == 0


@pytest.mark.parametrize(
    "invalid",
    [
        b'{"schema_version":"1.0","schema_version":"1.0"}',
        b'{"x":NaN}',
        b'{"x":Infinity}',
        b"[]",
        b"{",
    ],
)
def test_ambiguous_and_malformed_json_are_rejected(invalid: bytes) -> None:
    repo = MemoryRepository()

    async def scenario() -> None:
        request_headers = headers() | {"Content-Type": "application/json"}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=make_app(repo)), base_url="http://testserver"
        ) as client:
            response = await client.post("/api/orders", headers=request_headers, content=invalid)
            assert response.status_code == 422
            assert response.json()["code"] == "INVALID_ORDER"

    asyncio.run(scenario())
    assert repo.calls == 0


def test_untrusted_price_and_oversized_input_cannot_reach_writer() -> None:
    repo = MemoryRepository()

    async def scenario() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=make_app(repo)), base_url="http://testserver"
        ) as client:
            body = order_body() | {"total_amount_krw": 1}
            assert (
                await client.post("/api/orders", headers=headers(), json=body)
            ).status_code == 422
            response = await client.post(
                "/api/orders",
                headers=headers() | {"Content-Type": "application/json"},
                content=b" " * 131_073,
            )
            assert response.status_code == 413

    asyncio.run(scenario())
    assert repo.calls == 0


def test_committed_submission_replay_and_key_bound_read() -> None:
    repo = MemoryRepository()

    async def scenario() -> None:
        request_headers = headers()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=make_app(repo)), base_url="http://testserver"
        ) as client:
            first = await client.post("/api/orders", headers=request_headers, json=order_body())
            assert first.status_code == 201 and first.json()["replayed"] is False
            replay = await client.post("/api/orders", headers=request_headers, json=order_body())
            assert replay.status_code == 200 and replay.json()["replayed"] is True
            assert first.json()["order_ref"] == replay.json()["order_ref"]
            url = "/api/orders/" + first.json()["order_ref"]
            assert (await client.get(url, headers=request_headers)).status_code == 200
            assert (await client.get(url, headers=headers())).status_code == 404

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "failure",
    [
        PrimaryError("FENCE_CLOSED", "Primary writes are closed"),
        RuntimeError("secret-dsn-must-not-leak"),
    ],
)
def test_fence_and_unexpected_repository_failures_never_return_success(failure: Exception) -> None:
    repo = MemoryRepository()
    repo.failure = failure

    async def scenario() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=make_app(repo)), base_url="http://testserver"
        ) as client:
            response = await client.post("/api/orders", headers=headers(), json=order_body())
            assert response.status_code == 503
            assert set(response.json()) == {"code", "message", "request_id", "retryable"}
            assert "secret-dsn" not in response.text and TOKEN not in response.text

    asyncio.run(scenario())


def test_missing_and_duplicate_identity_headers_are_rejected() -> None:
    repo = MemoryRepository()

    async def scenario() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=make_app(repo)), base_url="http://testserver"
        ) as client:
            for removed in ("Idempotency-Key", "X-Write-Epoch"):
                h = headers()
                h.pop(removed)
                assert (
                    await client.post("/api/orders", headers=h, json=order_body())
                ).status_code == 422
            duplicate = list(headers().items()) + [("Idempotency-Key", str(uuid4()))]
            assert (
                await client.post("/api/orders", headers=duplicate, json=order_body())
            ).status_code == 422

    asyncio.run(scenario())
    assert repo.calls == 0


def test_partial_environment_and_short_tokens_are_not_silently_activated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in ("PRIMARY_DATABASE_URL", "PRIMARY_GATEWAY_TOKEN", "PRIMARY_CATALOG_PATH"):
        monkeypatch.delenv(key, raising=False)
    assert PrimarySettings.from_env() is None
    monkeypatch.setenv("PRIMARY_DATABASE_URL", "fake")
    with pytest.raises(ValueError, match="Incomplete"):
        PrimarySettings.from_env()
    with pytest.raises(ValueError, match="token"):
        PrimarySettings("fake", "short", CATALOG_PATH)
    settings = PrimarySettings("sensitive-dsn", TOKEN, CATALOG_PATH)
    assert "sensitive-dsn" not in repr(settings) and TOKEN not in repr(settings)
