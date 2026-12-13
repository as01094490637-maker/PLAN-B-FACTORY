"""Trusted primary API, with a no-credential Phase 1 health profile."""

from __future__ import annotations

import asyncio
import hmac
import json
import re
import threading
from pathlib import Path
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import ClientDisconnect
from starlette.responses import JSONResponse, Response

from apps.primary.service import OrderRepository, PrimaryError, PrimaryRepository
from apps.primary.settings import PrimarySettings
from packages.contracts.models import (
    CanonicalOrderRequest,
    DevFaultRequest,
    ErrorResponse,
    OrderResponse,
    StoredOrder,
)
from packages.contracts.ordering import OrderValidationError, load_catalog_json

MAX_BODY = 128 * 1024


class LivenessHealth(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    status: Literal["alive"] = "alive"
    phase: Literal[1] = 1
    service: Literal["primary"] = "primary"
    scope: Literal["health_scaffold"] = "health_scaffold"


class ReadinessHealth(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    status: Literal["not_ready"] = "not_ready"
    phase: Literal[1] = 1
    service: Literal["primary"] = "primary"
    reason: Literal["phase1_business_not_implemented"] = "phase1_business_not_implemented"


def _error(
    request: Request, code: str, message: str, status: int, retryable: bool = False
) -> JSONResponse:
    result = ErrorResponse(
        code=code,
        message=message,
        request_id=getattr(request.state, "request_id", uuid4()),
        retryable=retryable,
    )
    return JSONResponse(result.model_dump(mode="json"), status_code=status)


def _key(request: Request) -> UUID:
    values = request.headers.getlist("Idempotency-Key")
    try:
        if len(values) != 1:
            raise ValueError("one key required")
        key = UUID(values[0])
        if str(key) != values[0]:
            raise ValueError("canonical UUID required")
        return key
    except ValueError as error:
        raise PrimaryError(
            "INVALID_IDEMPOTENCY_KEY", "A canonical UUID key is required", 422, False
        ) from error


def _epoch(request: Request) -> int:
    values = request.headers.getlist("X-Write-Epoch")
    if len(values) != 1 or not re.fullmatch(r"(?:0|[1-9][0-9]{0,18})", values[0]):
        raise PrimaryError("INVALID_EPOCH", "A write epoch is required", 422, False)
    value = int(values[0])
    if value > 2**63 - 1:
        raise PrimaryError("INVALID_EPOCH", "Invalid write epoch", 422, False)
    return value


def _response(order: StoredOrder, replayed: bool) -> OrderResponse:
    return OrderResponse(
        order_ref=order.order_ref,
        idempotency_key=order.idempotency_key,
        request_digest=order.request_digest,
        total_amount_krw=order.total_amount_krw,
        status="accepted",
        replayed=replayed,
    )


async def _body(request: Request) -> bytes:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise PrimaryError("INVALID_CONTENT_TYPE", "JSON input is required", 422, False)
    chunks: list[bytes] = []
    size = 0
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_BODY:
                    raise PrimaryError(
                        "BODY_TOO_LARGE", "Request exceeds the body limit", 413, False
                    )
                chunks.append(chunk)
    except ClientDisconnect as error:
        raise PrimaryError("INVALID_BODY", "Request body was incomplete", 400, False) from error
    except TimeoutError as error:
        raise PrimaryError(
            "REQUEST_TIMEOUT", "Request body deadline exceeded", 408, False
        ) from error
    return b"".join(chunks)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError("nonfinite JSON number")


def create_app(
    settings: PrimarySettings | None = None, repository: OrderRepository | None = None
) -> FastAPI:
    settings = settings if settings is not None else PrimarySettings.from_env()
    app = FastAPI(
        title="PLAN B FACTORY trusted primary",
        version="0.2.0" if settings else "0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    if settings is None:

        @app.get("/health/live", response_model=LivenessHealth)
        def scaffold_live() -> LivenessHealth:
            return LivenessHealth()

        @app.get("/health/ready", response_model=ReadinessHealth, status_code=503)
        def scaffold_ready() -> ReadinessHealth:
            return ReadinessHealth()

        return app

    catalog_file = Path(settings.catalog_path)
    if catalog_file.stat().st_size > 1_048_576:
        raise ValueError("Trusted catalog exceeds its size limit")
    catalog = load_catalog_json(catalog_file.read_text(encoding="utf-8"))
    repo = repository or PrimaryRepository(settings.database_url, catalog, settings.profile)
    token = settings.gateway_token.encode("ascii")
    fault_active = threading.Event()

    @app.middleware("http")
    async def boundary(request: Request, call_next: RequestResponseEndpoint) -> Response:
        request.state.request_id = uuid4()
        response: Response | None = None
        if request.url.path.startswith("/api/"):
            auth = request.headers.getlist("authorization")
            if (
                len(auth) != 1
                or not auth[0].startswith("Bearer ")
                or not hmac.compare_digest(auth[0][7:].encode("utf-8"), token)
            ):
                response = _error(
                    request, "UNAUTHORIZED", "Gateway authentication is required", 401
                )
            elif fault_active.is_set():
                response = _error(
                    request, "PRIMARY_DEV_FAULT", "Primary development outage is active", 503, True
                )
        if response is None:
            try:
                response = await call_next(request)
            except Exception:
                response = _error(
                    request, "PRIMARY_UNAVAILABLE", "Primary request failed", 503, True
                )
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Request-ID"] = str(request.state.request_id)
        return response

    @app.exception_handler(PrimaryError)
    async def primary_error(request: Request, error: PrimaryError) -> JSONResponse:
        return _error(request, error.code, error.message, error.status_code, error.retryable)

    @app.exception_handler(OrderValidationError)
    async def rule_error(request: Request, error: OrderValidationError) -> JSONResponse:
        return _error(request, error.code, error.message, error.status_code)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException) -> JSONResponse:
        return _error(
            request,
            "NOT_FOUND" if error.status_code == 404 else "HTTP_ERROR",
            "Request is unavailable",
            error.status_code,
        )

    @app.get("/health/live")
    def live() -> dict[str, object]:
        return {"status": "alive", "phase": 2, "service": "primary"}

    @app.get("/health/ready")
    def ready() -> JSONResponse:
        ok = not fault_active.is_set() and repo.ready()
        return JSONResponse(
            {"status": "ready" if ok else "not_ready", "phase": 2, "service": "primary"},
            status_code=200 if ok else 503,
        )

    @app.get("/api/catalog")
    def get_catalog() -> dict[str, object]:
        return catalog.model_dump(mode="json")

    @app.post("/api/orders")
    async def submit(request: Request) -> JSONResponse:
        key, epoch = _key(request), _epoch(request)
        raw = await _body(request)
        try:
            json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
            order_request = CanonicalOrderRequest.model_validate_json(raw)
        except (ValidationError, ValueError, UnicodeError, RecursionError) as error:
            raise PrimaryError("INVALID_ORDER", "Order input is invalid", 422, False) from error
        stored, replayed = await run_in_threadpool(repo.submit, order_request, key, epoch)
        return JSONResponse(
            _response(stored, replayed).model_dump(mode="json"),
            status_code=200 if replayed else 201,
        )

    @app.get("/api/orders/{order_ref}")
    async def get_order(request: Request, order_ref: str) -> JSONResponse:
        key = _key(request)
        try:
            ref = UUID(order_ref)
        except ValueError as error:
            raise PrimaryError(
                "INVALID_ORDER_REF", "A UUID order reference is required", 422, False
            ) from error
        stored = await run_in_threadpool(repo.get, ref)
        if stored is None or stored.idempotency_key != key:
            return _error(request, "NOT_FOUND", "Order was not found", 404)
        return JSONResponse(_response(stored, True).model_dump(mode="json"))

    if settings.enable_dev_faults:
        fault_token = settings.fault_token.encode("ascii")

        @app.post("/internal/dev/fault")
        async def development_fault(request: Request) -> JSONResponse:
            auth = request.headers.getlist("authorization")
            if (
                len(auth) != 1
                or not auth[0].startswith("Bearer ")
                or not hmac.compare_digest(auth[0][7:].encode("utf-8"), fault_token)
            ):
                return _error(
                    request, "UNAUTHORIZED", "Development fault capability is required", 401
                )
            raw = await _body(request)
            try:
                json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
                change = DevFaultRequest.model_validate_json(raw)
            except (ValidationError, ValueError, UnicodeError, RecursionError) as error:
                raise PrimaryError(
                    "INVALID_FAULT", "Fault scenario is unsupported", 422, False
                ) from error
            if change.scenario == "readiness_failure":
                fault_active.set()
            else:
                fault_active.clear()
            return JSONResponse(
                {"scenario": change.scenario, "fault_active": fault_active.is_set()}
            )

    return app
