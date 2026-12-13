"""Failure-focused admission, durable-intent and gateway ingress verification."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from starlette.requests import ClientDisconnect

from apps.gateway.app import create_app
from apps.gateway.settings import GatewaySettings
from apps.gateway.store import AdmissionSnapshot, GatewayError, GatewayStore
from apps.gateway.transport import ForwardedResponse, HTTPPrimaryTransport
from packages.contracts.models import CanonicalOrderRequest, OrderResponse
from packages.contracts.ordering import load_catalog_json, request_digest

pytestmark = pytest.mark.phase2
ROOT = Path(__file__).resolve().parents[2]


def settings(tmp_path: Path) -> GatewaySettings:
    return GatewaySettings(
        database_path=tmp_path / "gateway.sqlite",
        primary_base_url="http://127.0.0.1:18001",
        gateway_token="g" * 40,
        controller_token="c" * 40,
    )


def request_data() -> dict[str, object]:
    return {
        "schema_version": "1.0",
        "catalog_version": "dev_a_v1",
        "items": [{"product_id": "rice", "quantity": 1}],
        "customer_alias": "test",
        "fields": {"pickup_time": "12:30", "table_number": None, "allergy_memo": None},
    }


class FakePrimary:
    def __init__(self) -> None:
        self.orders: dict[UUID, OrderResponse] = {}
        self.calls = 0
        self.failure: str | None = None

    def ready(self) -> bool:
        return True

    def catalog(self) -> ForwardedResponse:
        value = load_catalog_json(
            (ROOT / "evidence/dev_a/catalog.json").read_text(encoding="utf-8")
        )
        return ForwardedResponse(200, value.model_dump_json().encode())

    def submit(self, request: CanonicalOrderRequest, key: UUID, epoch: int) -> ForwardedResponse:
        self.calls += 1
        if self.failure == "timeout":
            raise httpx.ReadTimeout("simulated response lost")
        if self.failure == "malformed":
            return ForwardedResponse(201, b"{}")
        if self.failure == "wrong-key":
            key = uuid4()
        old = self.orders.get(key)
        value = (
            old.model_copy(update={"replayed": True})
            if old
            else OrderResponse(
                order_ref=uuid4(),
                idempotency_key=key,
                request_digest=request_digest(request),
                total_amount_krw=5000,
                status="accepted",
                replayed=False,
            )
        )
        self.orders[key] = value
        return ForwardedResponse(200 if old else 201, value.model_dump_json().encode())

    def get(self, order_ref: UUID, key: UUID) -> ForwardedResponse:
        if key in self.orders and self.orders[key].order_ref == order_ref:
            return ForwardedResponse(
                200,
                self.orders[key].model_copy(update={"replayed": True}).model_dump_json().encode(),
            )
        return ForwardedResponse(
            404,
            json.dumps(
                {
                    "code": "ORDER_NOT_FOUND",
                    "message": "Order unavailable",
                    "request_id": str(uuid4()),
                    "retryable": False,
                }
            ).encode(),
        )


def open_store(tmp_path: Path) -> GatewayStore:
    store = GatewayStore(tmp_path / "gateway.sqlite")
    store.start()
    store.set_admission(store.snapshot().revision, 1, "PRIMARY", lambda: ("PRIMARY", 1))
    return store


def test_boot_closes_persisted_admission_and_recovers_pending(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    store.close()
    key, request_id = uuid4(), uuid4()
    with sqlite3.connect(store.path) as con:
        con.execute(
            "INSERT INTO inflight_primary(request_id,idempotency_key,request_digest,epoch,outcome,started_at) VALUES (?,?,?,1,'PENDING','2026-11-16T00:00:00Z')",
            (str(request_id), str(key), "a" * 64),
        )
    restarted = GatewayStore(store.path)
    restarted.start()
    try:
        assert restarted.snapshot().mode == "NONE"
        assert restarted.journal()[0]["outcome"] == "UNKNOWN_COMMIT"
        with pytest.raises(GatewayError, match="Unresolved"):
            restarted.set_admission(
                restarted.snapshot().revision, 1, "PRIMARY", lambda: ("PRIMARY", 1)
            )
    finally:
        restarted.close()


def test_second_writer_is_rejected_and_lock_releases(tmp_path: Path) -> None:
    first, second = GatewayStore(tmp_path / "same.sqlite"), GatewayStore(tmp_path / "same.sqlite")
    first.start()
    with pytest.raises(GatewayError, match="owned"):
        second.start()
    first.close()
    second.start()
    second.close()


@pytest.mark.parametrize("fence", [("NONE", 1), ("PRIMARY", 0), ("PRIMARY", 2)])
def test_open_requires_matching_primary_fence(tmp_path: Path, fence: tuple[str, int]) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite")
    store.start()
    try:
        before = store.snapshot()
        with pytest.raises(GatewayError, match="fence"):
            store.set_admission(before.revision, 1, "PRIMARY", lambda: fence)
        assert store.snapshot() == before
    finally:
        store.close()


def test_closed_admission_and_stale_revision_reject(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite")
    store.start()
    try:
        with pytest.raises(GatewayError) as exc:
            store.begin_request(uuid4(), "a" * 64)
        assert exc.value.code == "ADMISSION_CLOSED"
        with pytest.raises(GatewayError) as exc:
            store.set_admission(0, 1, "PRIMARY", lambda: ("PRIMARY", 1))
        assert exc.value.status == 409
        assert store.journal() == []
    finally:
        store.close()


def test_unknown_same_key_replay_resolves_prior_intent(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    try:
        key = uuid4()
        request_id, _ = store.begin_request(key, "a" * 64)
        store.finish_request(request_id, "UNKNOWN_COMMIT")
        retry_id, _ = store.begin_request(key, "a" * 64)
        store.finish_request(retry_id, "COMMITTED")
        assert [row["outcome"] for row in store.journal()] == ["COMMITTED", "COMMITTED"]
        with pytest.raises(GatewayError) as exc:
            store.begin_request(key, "b" * 64)
        assert exc.value.status == 409
    finally:
        store.close()


def test_close_blocks_new_intents_and_drains_existing(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    request_id, _ = store.begin_request(uuid4(), "a" * 64)
    revision = store.snapshot().revision
    closed: list[object] = []
    worker = threading.Thread(
        target=lambda: closed.append(
            store.set_admission(revision, 2, "NONE", lambda: ("NONE", 2), 2)
        )
    )
    worker.start()
    try:
        deadline = time.monotonic() + 1
        while store.snapshot().mode != "NONE" and time.monotonic() < deadline:
            time.sleep(0.005)
        assert store.snapshot().mode == "NONE"
        assert worker.is_alive()
        with pytest.raises(GatewayError):
            store.begin_request(uuid4(), "b" * 64)
        store.finish_request(request_id, "COMMITTED")
        worker.join(2)
        assert not worker.is_alive() and closed
        assert store.snapshot().drained
    finally:
        worker.join(2)
        store.close()


def test_drain_timeout_keeps_gate_closed(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    request_id, _ = store.begin_request(uuid4(), "a" * 64)
    try:
        with pytest.raises(GatewayError) as exc:
            store.set_admission(store.snapshot().revision, 2, "NONE", lambda: ("NONE", 2), 0.01)
        assert exc.value.code == "DRAIN_TIMEOUT"
        assert store.snapshot().mode == "NONE"
    finally:
        store.finish_request(request_id, "UNKNOWN_COMMIT")
        store.close()


def test_journal_and_audit_rollback_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = open_store(tmp_path)
    try:

        def fail_audit(*args: object) -> None:
            raise sqlite3.OperationalError("simulated full disk")

        monkeypatch.setattr(store, "_audit", fail_audit)
        with pytest.raises(sqlite3.OperationalError):
            store.begin_request(uuid4(), "a" * 64)
        assert store.journal() == []
        assert store.snapshot().drained
    finally:
        store.close()


def test_durability_pragmas_are_checked(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite")
    store.start()
    try:
        with store._connect() as con:
            assert con.execute("PRAGMA foreign_keys").fetchone()[0] == 1
            assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert con.execute("PRAGMA synchronous").fetchone()[0] == 2
            assert con.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    finally:
        store.close()


def test_http_orders_replay_conflict_and_proof_of_possession(tmp_path: Path) -> None:
    async def scenario() -> None:
        config, primary = settings(tmp_path), FakePrimary()
        app = create_app(config, primary, lambda: ("PRIMARY", 1))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:18000"
            ) as client:
                assert (await client.get("/health/ready")).status_code == 503
                change = {
                    "expected_revision": app.state.store.snapshot().revision,
                    "epoch": 1,
                    "mode": "PRIMARY",
                }
                assert (await client.post("/internal/admission", json=change)).status_code == 401
                assert (
                    await client.post(
                        "/internal/admission",
                        json=change,
                        headers={"Authorization": "Bearer " + config.controller_token},
                    )
                ).status_code == 200
                key = str(uuid4())
                headers = {"Idempotency-Key": key}
                first = await client.post("/api/orders", json=request_data(), headers=headers)
                assert first.status_code == 201
                assert (
                    await client.post("/api/orders", json=request_data(), headers=headers)
                ).status_code == 200
                different = request_data() | {"customer_alias": "different"}
                assert (
                    await client.post("/api/orders", json=different, headers=headers)
                ).status_code == 409
                ref = first.json()["order_ref"]
                assert (await client.get("/api/orders/" + ref)).status_code == 422
                assert (
                    await client.get(
                        "/api/orders/" + ref, headers={"Idempotency-Key": str(uuid4())}
                    )
                ).status_code == 404
                assert (await client.get("/api/orders/" + ref, headers=headers)).status_code == 200
                assert (await client.get("/health/ready")).status_code == 200
                assert (await client.get("/api/catalog")).status_code == 200
                assert {r["outcome"] for r in app.state.store.journal()} == {"COMMITTED"}

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", ["timeout", "malformed", "wrong-key"])
def test_ambiguous_primary_response_is_durable_unknown(tmp_path: Path, failure: str) -> None:
    async def scenario() -> None:
        primary = FakePrimary()
        primary.failure = failure
        app = create_app(settings(tmp_path), primary, lambda: ("PRIMARY", 1))
        async with app.router.lifespan_context(app):
            store = app.state.store
            store.set_admission(store.snapshot().revision, 1, "PRIMARY", lambda: ("PRIMARY", 1))
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as client:
                response = await client.post(
                    "/api/orders", json=request_data(), headers={"Idempotency-Key": str(uuid4())}
                )
                assert response.status_code == 503
                assert response.json()["code"] == "PRIMARY_RESULT_UNKNOWN"
                assert store.journal()[0]["outcome"] == "UNKNOWN_COMMIT"

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "body", [b'{"schema_version":"1.0","schema_version":"1.0"}', b'{"items":NaN}', b"{}", b"[]"]
)
def test_invalid_or_ambiguous_json_never_forwards(tmp_path: Path, body: bytes) -> None:
    async def scenario() -> None:
        primary = FakePrimary()
        app = create_app(settings(tmp_path), primary, lambda: ("PRIMARY", 1))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as client:
                response = await client.post(
                    "/api/orders",
                    content=body,
                    headers={"Idempotency-Key": str(uuid4()), "Content-Type": "application/json"},
                )
                assert response.status_code == 422
                assert primary.calls == 0
                assert app.state.store.journal() == []

    asyncio.run(scenario())


def test_host_origin_and_size_boundaries(tmp_path: Path) -> None:
    async def scenario() -> None:
        primary = FakePrimary()
        app = create_app(settings(tmp_path), primary, lambda: ("PRIMARY", 1))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as client:
                assert (
                    await client.get("/health/live", headers={"Host": "evil.example"})
                ).status_code == 403
                assert (
                    await client.post(
                        "/api/orders",
                        json=request_data(),
                        headers={"Origin": "https://evil.example"},
                    )
                ).status_code == 403
                assert (
                    await client.post(
                        "/api/orders",
                        content=b"x" * 131073,
                        headers={"Content-Type": "application/json"},
                    )
                ).status_code == 413
                assert primary.calls == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("changed_fence", [("NONE", 2), ("PRIMARY", 2)])
def test_gateway_readiness_rejects_changed_primary_fence(
    tmp_path: Path, changed_fence: tuple[str, int]
) -> None:
    async def scenario() -> None:
        observed = [("PRIMARY", 1)]
        app = create_app(settings(tmp_path), FakePrimary(), lambda: observed[0])
        async with app.router.lifespan_context(app):
            writer = app.state.store
            writer.set_admission(writer.snapshot().revision, 1, "PRIMARY", lambda: observed[0])
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as client:
                assert (await client.get("/health/ready")).status_code == 200
                observed[0] = changed_fence
                assert (await client.get("/health/ready")).status_code == 503

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com:8001",
        "https://127.0.0.1:8001",
        "http://127.0.0.1:8001/path",
        "http://user:pass@127.0.0.1:8001",
        "http://127.0.0.1:8001?target=evil",
    ],
)
def test_primary_url_cannot_be_external_or_caller_routed(tmp_path: Path, url: str) -> None:
    with pytest.raises(ValueError):
        GatewaySettings(tmp_path / "db.sqlite", url, "g" * 40, "c" * 40)


def test_transport_fixes_credentials_epoch_and_destination_without_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[httpx.Request] = []
    original_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(302, headers={"Location": "http://example.com/leak"})

    def client_factory(**kwargs: object) -> httpx.Client:
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False
        return original_client(**kwargs, transport=httpx.MockTransport(handler))  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client_factory)
    request = CanonicalOrderRequest.model_validate_json(json.dumps(request_data()))
    key = uuid4()
    result = HTTPPrimaryTransport(settings(tmp_path)).submit(request, key, 7)
    assert result.status_code == 302
    assert len(captured) == 1
    sent = captured[0]
    assert str(sent.url) == "http://127.0.0.1:18001/api/orders"
    assert sent.headers["Authorization"] == "Bearer " + "g" * 40
    assert sent.headers["X-Write-Epoch"] == "7"
    assert sent.headers["Idempotency-Key"] == str(key)
    assert json.loads(sent.content) == request.model_dump(mode="json")


def test_transport_rejects_oversized_primary_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_client = httpx.Client

    def client_factory(**kwargs: object) -> httpx.Client:
        return original_client(  # type: ignore[arg-type]
            **kwargs,
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, content=b"x" * 131073)
            ),
        )

    monkeypatch.setattr(httpx, "Client", client_factory)
    with pytest.raises(ValueError, match="byte limit"):
        HTTPPrimaryTransport(settings(tmp_path)).catalog()


def test_slow_stream_has_total_body_deadline_before_journaling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("apps.gateway.app.BODY_TIMEOUT_SECONDS", 0.02)

    class SlowBody(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b'{"schema_version":'
            await asyncio.sleep(1)
            yield b'"1.0"}'

    async def scenario() -> None:
        primary = FakePrimary()
        app = create_app(settings(tmp_path), primary, lambda: ("PRIMARY", 1))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as client:
                result = await client.post(
                    "/api/orders",
                    content=SlowBody(),
                    headers={"Content-Type": "application/json", "Idempotency-Key": str(uuid4())},
                )
                assert result.status_code == 408
                assert result.json()["code"] == "BODY_TIMEOUT"
                assert primary.calls == 0
                assert app.state.store.journal() == []

    asyncio.run(scenario())


def test_disconnected_stream_has_safe_error_without_journaling(tmp_path: Path) -> None:
    class DisconnectedBody(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b'{"schema_version":'
            raise ClientDisconnect()

    async def scenario() -> None:
        primary = FakePrimary()
        app = create_app(settings(tmp_path), primary, lambda: ("PRIMARY", 1))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as client:
                result = await client.post(
                    "/api/orders",
                    content=DisconnectedBody(),
                    headers={"Content-Type": "application/json", "Idempotency-Key": str(uuid4())},
                )
                assert result.status_code == 400
                assert result.json()["code"] == "CLIENT_DISCONNECTED"
                assert primary.calls == 0
                assert app.state.store.journal() == []

    asyncio.run(scenario())


def test_admission_close_keeps_its_result_when_reopen_competes(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    request_id, _ = store.begin_request(uuid4(), "a" * 64)
    original_revision = store.snapshot().revision
    closed_results: list[AdmissionSnapshot] = []
    opened_results: list[AdmissionSnapshot] = []
    errors: list[Exception] = []
    open_attempted = threading.Event()
    open_completed = threading.Event()

    def close_admission() -> None:
        try:
            closed_results.append(
                store.set_admission(original_revision, 2, "NONE", lambda: ("NONE", 2), 2)
            )
        except Exception as exc:
            errors.append(exc)

    def reopen_admission(revision: int) -> None:
        open_attempted.set()
        try:
            opened_results.append(
                store.set_admission(revision, 2, "PRIMARY", lambda: ("PRIMARY", 2), 2)
            )
        except Exception as exc:
            errors.append(exc)
        finally:
            open_completed.set()

    closer = threading.Thread(target=close_admission)
    opener: threading.Thread | None = None
    finished = False
    closer.start()
    try:
        deadline = time.monotonic() + 1
        while store.snapshot().mode != "NONE" and time.monotonic() < deadline:
            time.sleep(0.005)
        closing = store.snapshot()
        assert closing.mode == "NONE"
        assert not closing.drained
        opener = threading.Thread(target=reopen_admission, args=(closing.revision,))
        opener.start()
        assert open_attempted.wait(1)
        assert not open_completed.wait(0.05)
        store.finish_request(request_id, "COMMITTED")
        finished = True
        closer.join(2)
        opener.join(2)
        assert not closer.is_alive() and not opener.is_alive()
        assert errors == []
        assert len(closed_results) == len(opened_results) == 1
        closed = closed_results[0]
        assert closed.mode == "NONE"
        assert closed.revision == closing.revision
        assert store.snapshot().mode == "PRIMARY"
        assert store.snapshot().revision == closing.revision + 1
    finally:
        if not finished:
            store.finish_request(request_id, "UNKNOWN_COMMIT")
        closer.join(3)
        if opener:
            opener.join(3)
        store.close()
