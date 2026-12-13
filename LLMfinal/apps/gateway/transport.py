"""Bounded, fixed-destination primary transport; no caller-supplied URLs or retries."""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic
from typing import Protocol
from uuid import UUID

import httpx
import psycopg

from packages.contracts.common import canonical_bytes
from packages.contracts.models import CanonicalOrderRequest

from .settings import GatewaySettings

MAX_RESPONSE_BYTES = 131_072


@dataclass(frozen=True)
class ForwardedResponse:
    status_code: int
    body: bytes


class PrimaryTransport(Protocol):
    def catalog(self) -> ForwardedResponse: ...
    def submit(
        self, request: CanonicalOrderRequest, key: UUID, epoch: int
    ) -> ForwardedResponse: ...
    def get(self, order_ref: UUID, key: UUID) -> ForwardedResponse: ...
    def ready(self) -> bool: ...


class HTTPPrimaryTransport:
    def __init__(self, settings: GatewaySettings) -> None:
        self.settings = settings

    def _request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> ForwardedResponse:
        request_headers = {"Authorization": "Bearer " + self.settings.gateway_token}
        if headers:
            request_headers.update(headers)
        if body is not None:
            request_headers["Content-Type"] = "application/json"
        request_headers["Accept-Encoding"] = "identity"
        deadline = monotonic() + self.settings.request_timeout_seconds
        with httpx.Client(
            base_url=self.settings.primary_base_url.rstrip("/"),
            timeout=self.settings.request_timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            with client.stream(method, path, content=body, headers=request_headers) as response:
                content = bytearray()
                for chunk in response.iter_bytes():
                    if monotonic() > deadline:
                        raise ValueError("primary response exceeded its total read deadline")
                    content.extend(chunk)
                    if len(content) > MAX_RESPONSE_BYTES:
                        raise ValueError("primary response exceeded its byte limit")
                return ForwardedResponse(response.status_code, bytes(content))

    def catalog(self) -> ForwardedResponse:
        return self._request("GET", "/api/catalog")

    def submit(self, request: CanonicalOrderRequest, key: UUID, epoch: int) -> ForwardedResponse:
        return self._request(
            "POST",
            "/api/orders",
            canonical_bytes(request),
            {"Idempotency-Key": str(key), "X-Write-Epoch": str(epoch)},
        )

    def get(self, order_ref: UUID, key: UUID) -> ForwardedResponse:
        return self._request(
            "GET", "/api/orders/" + str(order_ref), headers={"Idempotency-Key": str(key)}
        )

    def ready(self) -> bool:
        try:
            response = self._request("GET", "/health/ready")
            return response.status_code == 200
        except (httpx.HTTPError, ValueError):
            return False


class PostgresFenceObserver:
    """A dedicated read-only role; it cannot change the primary fence."""

    def __init__(self, dsn: str) -> None:
        if not dsn:
            raise ValueError("explicit fence read credentials are required")
        self._dsn = dsn

    def __call__(self) -> tuple[str, int]:
        with psycopg.connect(
            self._dsn,
            connect_timeout=3,
            options="-c statement_timeout=3000 -c default_transaction_read_only=on",
        ) as con:
            row = con.execute(
                "SELECT mode,epoch FROM public.service_write_fence WHERE singleton=1"
            ).fetchone()
            if row is None:
                raise ValueError("primary fence missing")
            return str(row[0]), int(row[1])
