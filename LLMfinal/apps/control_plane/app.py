"""Deterministic monitor and authenticated JSON operator endpoints, without LLMs."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import ClientDisconnect
from starlette.responses import JSONResponse, Response

from packages.contracts.models import DevFaultRequest, ErrorResponse, IncidentSignal

from .client import ControlError, GatewayClient
from .coordinator import RecoveryCoordinator
from .detector import IncidentDetector
from .fence import FenceController
from .probes import PrimaryProber
from .settings import ControlSettings


class Monitor:
    def __init__(self, settings: ControlSettings) -> None:
        self.prober = PrimaryProber(settings.primary_base_url, settings.gateway_token)
        self.gateway = GatewayClient(settings.gateway_base_url, settings.controller_token)
        self.coordinator = RecoveryCoordinator(
            self.gateway,
            FenceController(settings.fence_dsn),
            settings.source_root,
            settings.registry_root,
        )
        self.detector = IncidentDetector()
        self.phase = "HEALTHY"
        self.primary_stable = False
        self.last_error: str | None = None
        self.pending_signal: IncidentSignal | None = None
        self.pending_attempts = 0
        self._stable_reported = False

    async def cycle(self) -> None:
        try:
            checks = await self.prober.sample_async()
            observation = self.detector.observe(checks, datetime.now(UTC), time.monotonic())
            self.phase, self.primary_stable = observation.phase, observation.primary_stable
            if observation.signal is not None and self.pending_signal is None:
                self.pending_signal, self.pending_attempts = observation.signal, 0
                self._stable_reported = False
            if self.pending_signal is not None:
                if self.pending_attempts >= 3:
                    self.last_error = "CONTROL_RETRY_EXHAUSTED"
                    return
                self.pending_attempts += 1
                run = await run_in_threadpool(self.coordinator.handle_incident, self.pending_signal)
                self.pending_signal = None
                self.last_error = (
                    "RECOVERY_REQUIRED" if run.get("state") == "RECOVERY_REQUIRED" else None
                )
            if observation.primary_stable and not self._stable_reported:
                active = await run_in_threadpool(self.gateway.active_run)
                if active is not None:
                    await run_in_threadpool(
                        self.coordinator.stage, active, "primary_readiness_stable"
                    )
                self._stable_reported = True
        except Exception as exc:
            code = str(getattr(exc, "code", "CONTROL_CYCLE_FAILED"))
            self.last_error = (
                code if re.fullmatch(r"[A-Z0-9_]{1,64}", code) else "CONTROL_CYCLE_FAILED"
            )
            logging.getLogger(__name__).warning("Control cycle failed: %s", self.last_error)

    async def run(self) -> None:
        while True:
            started = time.monotonic()
            await self.cycle()
            await asyncio.sleep(max(0.01, 2 - (time.monotonic() - started)))


def create_app(settings: ControlSettings | None = None) -> FastAPI:
    config = settings or ControlSettings.from_env()
    monitor = Monitor(config)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await run_in_threadpool(monitor.coordinator.startup)
        task = asyncio.create_task(monitor.run())
        try:
            yield
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    app = FastAPI(
        title="PLAN B FACTORY deterministic control plane",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.monitor = monitor

    def error(code: str, message: str, status: int) -> JSONResponse:
        value = ErrorResponse(
            code=code, message=message, request_id=uuid4(), retryable=status >= 500
        )
        return JSONResponse(value.model_dump(mode="json"), status_code=status)

    @app.middleware("http")
    async def boundary(request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.headers.get("host", "").split(":", 1)[0].lower() not in {
            "127.0.0.1",
            "localhost",
        }:
            return error("HOST_NOT_ALLOWED", "Local Host is required", 403)
        if request.url.path.startswith("/admin/"):
            headers = request.headers.getlist("authorization")
            expected = ("Bearer " + config.operator_token).encode("ascii")
            if len(headers) != 1 or not secrets.compare_digest(
                headers[0].encode("utf-8"), expected
            ):
                return error("UNAUTHORIZED", "Operator authorization is required", 401)
            if request.method not in {"GET", "HEAD"} and request.headers.get("origin"):
                return error("ORIGIN_NOT_ALLOWED", "Browser writes are not enabled", 403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        return response

    @app.exception_handler(ControlError)
    async def control_error(_request: Request, exc: ControlError) -> JSONResponse:
        return error(exc.code, "Control dependency is unavailable", 503)

    @app.exception_handler(RequestValidationError)
    async def request_error(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        return error("INVALID_REQUEST", "Request does not match the contract", 422)

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException) -> JSONResponse:
        return error(
            "NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR",
            "Request is unavailable",
            exc.status_code,
        )

    @app.get("/health/live")
    def live() -> dict[str, object]:
        return {"status": "alive", "phase": 3, "service": "control_plane"}

    @app.get("/admin/status")
    def status() -> dict[str, object]:
        return {
            "phase": monitor.phase,
            "primary_stable": monitor.primary_stable,
            "last_error": monitor.last_error,
            "pending_incident": str(monitor.pending_signal.incident_id)
            if monitor.pending_signal is not None
            else None,
            "pending_attempts": monitor.pending_attempts,
            "active_run": monitor.gateway.active_run(),
        }

    @app.get("/admin/runs/{run_id}")
    def run(run_id: UUID) -> object:
        return monitor.gateway.run(run_id)

    @app.get("/admin/runs/{run_id}/events")
    def events(run_id: UUID) -> object:
        return monitor.gateway.events(run_id)

    @app.post("/admin/incidents/simulate")
    async def simulate(request: Request) -> JSONResponse:
        if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/json":
            return error("JSON_REQUIRED", "JSON input is required", 422)
        try:
            content = bytearray()
            async with asyncio.timeout(5):
                async for chunk in request.stream():
                    content.extend(chunk)
                    if len(content) > 4096:
                        return error(
                            "BODY_TOO_LARGE", "Development scenario exceeds its limit", 413
                        )
            body = bytes(content)

            def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
                value: dict[str, object] = {}
                for name, item in pairs:
                    if name in value:
                        raise ValueError("duplicate JSON key")
                    value[name] = item
                return value

            json.loads(body, object_pairs_hook=unique_object)
            parsed = DevFaultRequest.model_validate_json(body)
        except TimeoutError:
            return error("BODY_TIMEOUT", "Request deadline exceeded", 408)
        except ClientDisconnect:
            return error("CLIENT_DISCONNECTED", "Request was incomplete", 400)
        except (ValidationError, ValueError, UnicodeError, RecursionError):
            return error("INVALID_REQUEST", "A fixed development scenario is required", 422)
        try:
            async with httpx.AsyncClient(
                base_url=config.primary_base_url, trust_env=False, follow_redirects=False, timeout=2
            ) as client:
                async with client.stream(
                    "POST",
                    "/internal/dev/fault",
                    headers={"Authorization": "Bearer " + config.fault_token},
                    json=parsed.model_dump(),
                ) as result:
                    data = bytearray()
                    started = time.monotonic()
                    async for chunk in result.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > 4096 or time.monotonic() - started > 2:
                            raise ControlError("FAULT_INJECTION_FAILED")
                    value = json.loads(data)
                    if (
                        result.status_code != 200
                        or not isinstance(value, dict)
                        or set(value) != {"scenario", "fault_active"}
                        or value.get("scenario") != parsed.scenario
                        or type(value.get("fault_active")) is not bool
                        or value["fault_active"] != (parsed.scenario == "readiness_failure")
                    ):
                        raise ControlError("FAULT_INJECTION_FAILED")
                    return JSONResponse(value)
        except (httpx.HTTPError, ValueError) as exc:
            raise ControlError("FAULT_INJECTION_FAILED") from exc

    return app
