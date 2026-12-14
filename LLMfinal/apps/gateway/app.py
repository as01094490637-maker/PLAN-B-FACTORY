"""Trusted normal-order ingress with opt-in, verified fallback recovery."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import sqlite3
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, TypeVar
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import ClientDisconnect
from starlette.responses import Response

from packages.contracts.models import (
    AdmissionRequest,
    CanonicalOrderRequest,
    CatalogSnapshot,
    ErrorResponse,
    OrderResponse,
    WorkflowCommand,
)
from packages.contracts.ordering import request_digest

from .settings import GatewaySettings
from .store import EvidenceVerifier, FenceObserver, GatewayError, GatewayStore, Outcome
from .transport import (
    MAX_RESPONSE_BYTES,
    HTTPPrimaryTransport,
    PostgresFenceObserver,
    PrimaryTransport,
)

if TYPE_CHECKING:
    from .recovery_runtime import RecoveryRuntime

T = TypeVar("T")

MAX_BODY_BYTES = 131_072
BODY_TIMEOUT_SECONDS = 5.0


def _reject_evidence(_run_id: UUID, _sha256: str) -> bool:
    return False


def _error(error: GatewayError) -> JSONResponse:
    body = ErrorResponse(
        code=error.code, message=error.message, request_id=uuid4(), retryable=error.retryable
    )
    return JSONResponse(body.model_dump(mode="json"), status_code=error.status)


def _key(request: Request) -> UUID:
    try:
        raw = request.headers.getlist("Idempotency-Key")
        if len(raw) != 1:
            raise ValueError("one key required")
        key = UUID(raw[0])
        if str(key) != raw[0].lower():
            raise ValueError("canonical UUID required")
        return key
    except ValueError as exc:
        raise GatewayError(
            "INVALID_IDEMPOTENCY_KEY", 422, "One UUID Idempotency-Key is required"
        ) from exc


async def _body(request: Request) -> bytes:
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/json"
    ):
        raise GatewayError("JSON_REQUIRED", 422, "Content-Type must be application/json")
    output = bytearray()
    try:
        async with asyncio.timeout(BODY_TIMEOUT_SECONDS):
            async for chunk in request.stream():
                output.extend(chunk)
                if len(output) > MAX_BODY_BYTES:
                    raise GatewayError("BODY_TOO_LARGE", 413, "Request body exceeds 128 KiB")
    except TimeoutError as exc:
        raise GatewayError("BODY_TIMEOUT", 408, "Request body deadline exceeded") from exc
    except ClientDisconnect as exc:
        raise GatewayError("CLIENT_DISCONNECTED", 400, "Request body was incomplete") from exc
    payload = bytes(output)

    def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
        value: dict[str, object] = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("duplicate JSON property")
            value[key] = item
        return value

    def reject_constant(_value: str) -> None:
        raise ValueError("non-finite JSON number")

    try:
        json.loads(
            payload,
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise GatewayError("INVALID_REQUEST", 422, "Body must be unambiguous finite JSON") from exc
    return payload


def create_app(
    settings: GatewaySettings | None = None,
    transport: PrimaryTransport | None = None,
    fence_observer: FenceObserver | None = None,
    store: GatewayStore | None = None,
    evidence_verifier: EvidenceVerifier | None = None,
) -> FastAPI:
    config = settings or GatewaySettings.from_env()
    writer = store or GatewayStore(config.database_path)
    primary = transport or HTTPPrimaryTransport(config)
    observe_fence = fence_observer or PostgresFenceObserver(config.fence_dsn)
    recovery: RecoveryRuntime | None = None
    recovery_token: str | None = None
    if os.environ.get("PBF_RECOVERY_ENABLED") == "1":
        from .recovery_runtime import RecoveryRuntime

        recovery_token = os.environ["PBF_RECOVERY_OPERATOR_TOKEN"]
        if len(recovery_token) < 32 or recovery_token in {config.gateway_token, config.controller_token}:
            raise ValueError("Use an independent recovery operator credential")
        recovery = RecoveryRuntime.from_env(writer, observe_fence)
    verify_evidence = evidence_verifier
    if verify_evidence is None and config.evidence_registry_path is not None:
        from apps.control_plane.evidence import verify_registered_bundle

        registry_path = config.evidence_registry_path

        def configured_verifier(run_id: UUID, sha256: str) -> bool:
            run = writer.get_run(run_id)
            if run is None:
                return False
            return verify_registered_bundle(
                registry_path, run_id, sha256, incident_id=UUID(str(run["incident_id"]))
            )

        verify_evidence = configured_verifier
    if verify_evidence is None:
        verify_evidence = _reject_evidence

    def require_controller(request: Request) -> None:
        values = request.headers.getlist("authorization")
        expected = ("Bearer " + config.controller_token).encode("utf-8")
        if len(values) != 1 or not secrets.compare_digest(values[0].encode("utf-8"), expected):
            raise GatewayError("UNAUTHORIZED", 401, "Controller authorization is required")

    def recovery_call(fn: Callable[..., T], *args: object) -> T:
        try:
            return fn(*args)
        except GatewayError:
            raise
        except Exception as exc:
            raise GatewayError("RECOVERY_OPERATION_FAILED", 503,
                "Recovery blocked; inspect local runtime diagnostics", True) from exc

    def require_recovery_operator(request: Request) -> None:
        values = request.headers.getlist("authorization")
        if recovery_token is None or len(values) != 1 or not secrets.compare_digest(
            values[0].encode("utf8"), ("Bearer " + recovery_token).encode("utf8")
        ):
            raise GatewayError("UNAUTHORIZED", 401, "Recovery operator authorization is required")

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        writer.start()
        try:
            yield
        finally:
            writer.close()

    app = FastAPI(
        title="PLAN B FACTORY trusted gateway",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.store = writer

    @app.exception_handler(GatewayError)
    async def gateway_error(_request: Request, exc: GatewayError) -> JSONResponse:
        return _error(exc)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        return _error(GatewayError("INVALID_REQUEST", 422, "Request does not match the contract"))

    @app.exception_handler(sqlite3.Error)
    async def database_error(_request: Request, _exc: sqlite3.Error) -> JSONResponse:
        return _error(
            GatewayError("JOURNAL_UNAVAILABLE", 503, "Durable request journal is unavailable", True)
        )

    @app.middleware("http")
    async def local_boundary(request: Request, call_next: RequestResponseEndpoint) -> Response:
        host = request.headers.get("host", "").split(":", 1)[0].lower()
        if host not in config.allowed_hosts:
            return _error(GatewayError("HOST_NOT_ALLOWED", 403, "Host is not allowed"))
        if request.method not in {"GET", "HEAD"} and request.headers.get("origin"):
            return _error(
                GatewayError(
                    "ORIGIN_NOT_ALLOWED", 403, "Browser cross-origin writes are not allowed"
                )
            )
        length = request.headers.get("content-length")
        if length:
            try:
                if int(length) < 0 or int(length) > MAX_BODY_BYTES:
                    return _error(
                        GatewayError("BODY_TOO_LARGE", 413, "Request body exceeds 128 KiB")
                    )
            except ValueError:
                return _error(GatewayError("INVALID_REQUEST", 422, "Invalid Content-Length"))
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        return response

    @app.get("/health/live")
    def live() -> dict[str, str | int]:
        return {"status": "alive", "phase": 2, "service": "gateway"}

    @app.get("/health/ready")
    def ready() -> JSONResponse:
        snapshot = writer.snapshot()
        if recovery is not None and snapshot.mode == "FALLBACK":
            try:
                recovery.catalog()
                healthy = True
            except Exception:
                healthy = False
            return JSONResponse({"status":"ready" if healthy else "not_ready", "mode":snapshot.mode,
                "epoch":snapshot.epoch}, status_code=200 if healthy else 503)
        try:
            healthy = (
                snapshot.mode == "PRIMARY"
                and observe_fence() == ("PRIMARY", snapshot.epoch)
                and primary.ready()
            )
        except Exception:
            healthy = False
        return JSONResponse(
            {
                "status": "ready" if healthy else "not_ready",
                "mode": snapshot.mode,
                "epoch": snapshot.epoch,
            },
            status_code=200 if healthy else 503,
        )

    @app.get("/api/catalog")
    def catalog() -> JSONResponse:
        if recovery is not None and writer.snapshot().mode == "FALLBACK":
            return JSONResponse(recovery_call(recovery.catalog).model_dump(mode="json"))
        try:
            result = primary.catalog()
            if result.status_code != 200 or len(result.body) > MAX_RESPONSE_BYTES:
                raise ValueError("catalog unavailable")
            parsed = CatalogSnapshot.model_validate_json(result.body)
            return JSONResponse(parsed.model_dump(mode="json"))
        except (httpx.HTTPError, ValueError):
            return _error(
                GatewayError("PRIMARY_UNAVAILABLE", 503, "Primary catalog is unavailable", True)
            )

    @app.post("/api/orders")
    async def submit(request: Request) -> JSONResponse:
        key = _key(request)
        try:
            order = CanonicalOrderRequest.model_validate_json(await _body(request))
        except ValidationError as exc:
            raise GatewayError("INVALID_REQUEST", 422, "Order does not match the contract") from exc
        if recovery is not None and writer.snapshot().mode == "FALLBACK":
            from .recovery_runtime import order_response

            saved, replayed = await run_in_threadpool(recovery_call, recovery.submit, order, key)
            return JSONResponse(order_response(saved, replayed).model_dump(mode="json"), status_code=200 if replayed else 201)
        digest = request_digest(order)
        request_id, epoch = await run_in_threadpool(writer.begin_request, key, digest)
        outcome: Outcome = "UNKNOWN_COMMIT"
        result_response: JSONResponse
        try:
            result = await run_in_threadpool(primary.submit, order, key, epoch)
            if len(result.body) > MAX_RESPONSE_BYTES:
                raise ValueError("primary response too large")
            if result.status_code in {200, 201}:
                accepted = OrderResponse.model_validate_json(result.body)
                if accepted.idempotency_key != key or accepted.request_digest != digest:
                    raise ValueError("primary response binding mismatch")
                if accepted.replayed != (result.status_code == 200):
                    raise ValueError("primary response status mismatch")
                outcome = "COMMITTED"
                result_response = JSONResponse(
                    accepted.model_dump(mode="json"), status_code=result.status_code
                )
            elif result.status_code in {401, 403, 409, 422}:
                error = ErrorResponse.model_validate_json(result.body)
                outcome = "FAILED"
                result_response = JSONResponse(
                    error.model_dump(mode="json"), status_code=result.status_code
                )
            elif result.status_code == 503:
                error = ErrorResponse.model_validate_json(result.body)
                if error.code in {"FENCE_CLOSED", "FENCE_MISMATCH", "STALE_EPOCH"}:
                    outcome = "FAILED"
                result_response = JSONResponse(error.model_dump(mode="json"), status_code=503)
            else:
                raise ValueError("unexpected primary response")
        except Exception:
            result_response = _error(
                GatewayError(
                    "PRIMARY_RESULT_UNKNOWN",
                    503,
                    "Primary commit result is unknown; retain the same key",
                    True,
                )
            )
        finally:
            await run_in_threadpool(writer.finish_request, request_id, outcome)
        return result_response

    @app.get("/api/orders/{order_ref}")
    def get_order(order_ref: UUID, request: Request) -> JSONResponse:
        key = _key(request)
        if recovery is not None:
            from .recovery_runtime import order_response

            saved = recovery_call(recovery.lookup, order_ref, key)
            if saved is not None:
                return JSONResponse(order_response(saved, True).model_dump(mode="json"))
        try:
            result = primary.get(order_ref, key)
            if len(result.body) > MAX_RESPONSE_BYTES:
                raise ValueError("primary response too large")
            if result.status_code == 200:
                parsed = OrderResponse.model_validate_json(result.body)
                if parsed.order_ref != order_ref or parsed.idempotency_key != key:
                    raise ValueError("primary response identity mismatch")
                return JSONResponse(parsed.model_dump(mode="json"))
            if result.status_code == 404:
                parsed_error = ErrorResponse.model_validate_json(result.body)
                return JSONResponse(parsed_error.model_dump(mode="json"), status_code=404)
            raise ValueError("primary lookup unavailable")
        except (httpx.HTTPError, ValueError):
            return _error(
                GatewayError("PRIMARY_UNAVAILABLE", 503, "Primary lookup is unavailable", True)
            )

    if recovery is not None:
        from .recovery_runtime import (
            ApproveRecovery, PrepareRecovery, SyncRecovery, _events, snapshot_digest,
        )
        from .failback import FailbackCoordinator, PostgresReturnFence

        return_dsn = os.environ.get("PBF_RECOVERY_RETURN_DSN")
        final_return = FailbackCoordinator(
            recovery, PostgresReturnFence(return_dsn), primary.ready,
            events_reader=_events, snapshot_digest=snapshot_digest,
        ) if return_dsn else None

        @app.post("/internal/recovery/prepare-return")
        async def recovery_prepare_return(request: Request) -> JSONResponse:
            require_recovery_operator(request)
            if final_return is None:
                raise GatewayError("RETURN_DISABLED", 503, "Final return is not configured")
            try:
                payload = SyncRecovery.model_validate_json(await _body(request))
            except ValidationError as exc:
                raise GatewayError("INVALID_REQUEST", 422, "Invalid return target") from exc
            result = await run_in_threadpool(
                recovery_call, final_return.prepare, payload.run_id, payload.expected_revision
            )
            return JSONResponse(result)

        @app.post("/internal/recovery/return")
        async def recovery_return(request: Request) -> JSONResponse:
            require_recovery_operator(request)
            if final_return is None:
                raise GatewayError("RETURN_DISABLED", 503, "Final return is not configured")
            try:
                payload = ApproveRecovery.model_validate_json(await _body(request))
            except ValidationError as exc:
                raise GatewayError("INVALID_REQUEST", 422, "Invalid final approval") from exc
            result = await run_in_threadpool(
                recovery_call, final_return.complete, payload.run_id, payload.approval_id,
                payload.expected_revision,
            )
            return JSONResponse(result)

        @app.post("/internal/recovery/prepare")
        async def recovery_prepare(request: Request) -> JSONResponse:
            require_recovery_operator(request)
            assert recovery is not None
            try:
                payload = PrepareRecovery.model_validate_json(await _body(request))
            except ValidationError as exc:
                raise GatewayError("INVALID_REQUEST", 422, "Invalid recovery selection") from exc
            result = await run_in_threadpool(recovery_call, recovery.prepare, payload)
            return JSONResponse(result)

        @app.post("/internal/recovery/activate")
        async def recovery_activate(request: Request) -> JSONResponse:
            require_recovery_operator(request)
            assert recovery is not None
            try:
                payload = ApproveRecovery.model_validate_json(await _body(request))
            except ValidationError as exc:
                raise GatewayError("INVALID_REQUEST", 422, "Invalid approval target") from exc
            result = await run_in_threadpool(recovery_call, recovery.activate, payload)
            return JSONResponse(result)

        @app.post("/internal/recovery/sync")
        async def recovery_sync(request: Request) -> JSONResponse:
            require_recovery_operator(request)
            assert recovery is not None
            try:
                payload = SyncRecovery.model_validate_json(await _body(request))
            except ValidationError as exc:
                raise GatewayError("INVALID_REQUEST", 422, "Invalid sync target") from exc
            stable = await run_in_threadpool(primary.ready)
            result = await run_in_threadpool(recovery_call, recovery.sync, payload, stable)
            return JSONResponse(result)

    @app.post("/internal/admission")
    async def admission(request: Request) -> JSONResponse:
        require_controller(request)
        try:
            change = AdmissionRequest.model_validate_json(await _body(request))
        except ValidationError as exc:
            raise GatewayError(
                "INVALID_REQUEST", 422, "Admission request does not match the contract"
            ) from exc
        snapshot = await run_in_threadpool(
            writer.set_admission,
            change.expected_revision,
            change.epoch,
            change.mode,
            observe_fence,
            config.drain_timeout_seconds,
        )
        return JSONResponse(snapshot.to_dict())

    @app.get("/internal/admission")
    def get_admission(request: Request) -> JSONResponse:
        require_controller(request)
        return JSONResponse(writer.snapshot().to_dict())

    @app.post("/internal/workflow/commands")
    async def workflow_command(request: Request) -> JSONResponse:
        require_controller(request)
        try:
            command = WorkflowCommand.model_validate_json(await _body(request))
        except ValidationError as exc:
            raise GatewayError(
                "INVALID_REQUEST", 422, "Workflow command does not match the contract"
            ) from exc
        result = await run_in_threadpool(
            writer.apply_command, command, observe_fence, verify_evidence
        )
        return JSONResponse(result)

    @app.get("/internal/workflow/active")
    def active_workflow(request: Request) -> JSONResponse:
        require_controller(request)
        return JSONResponse(writer.active_run())

    @app.get("/internal/runs/{run_id}")
    def get_run(run_id: UUID, request: Request) -> JSONResponse:
        require_controller(request)
        result = writer.get_run(run_id)
        if result is None:
            raise GatewayError("RUN_NOT_FOUND", 404, "Recovery run was not found")
        return JSONResponse(result)

    @app.get("/internal/runs/{run_id}/events")
    def get_run_events(run_id: UUID, request: Request) -> JSONResponse:
        require_controller(request)
        if writer.get_run(run_id) is None:
            raise GatewayError("RUN_NOT_FOUND", 404, "Recovery run was not found")
        return JSONResponse(writer.events(run_id))

    return app
