"""Fixed loopback primary probes with per-probe deadlines and bounded raw responses."""

from __future__ import annotations

import asyncio
import json
import math
from collections.abc import Callable
from time import monotonic
from urllib.parse import urlsplit

import httpx

from packages.contracts.models import CatalogSnapshot, ProbeCheck
from packages.contracts.ordering import load_catalog_json

MAX_PROBE_BYTES = 131_072


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON property")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError("nonfinite JSON number")


class PrimaryProber:
    def __init__(
        self,
        primary_base_url: str,
        gateway_token: str,
        timeout_seconds: float = 1.0,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        parsed = urlsplit(primary_base_url)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "localhost"}
            or parsed.port is None
            or parsed.port < 1
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise ValueError("Probe destination must be an explicit local HTTP endpoint")
        if len(gateway_token) < 32 or not gateway_token.isascii():
            raise ValueError("An ASCII gateway capability of at least 32 characters is required")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 1
        ):
            raise ValueError("Probe timeout must be finite, positive and at most one second")
        self._base_url = primary_base_url.rstrip("/")
        self._token = gateway_token
        self.timeout_seconds = timeout_seconds
        self._transport = transport
        self._clock = clock

    def sample(self) -> list[ProbeCheck]:
        """Synchronous entry point for the deterministic control loop."""
        return asyncio.run(self.sample_async())

    async def sample_async(self) -> list[ProbeCheck]:
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"Authorization": "Bearer " + self._token, "Accept-Encoding": "identity"},
            timeout=self.timeout_seconds,
            follow_redirects=False,
            trust_env=False,
            transport=self._transport,
        ) as client:
            return [
                await self._probe(client, "readiness", "/health/ready"),
                await self._probe(client, "catalog", "/api/catalog"),
            ]

    async def _probe(self, client: httpx.AsyncClient, name: str, path: str) -> ProbeCheck:
        started = self._clock()
        status: int | None = None
        ok = False
        try:
            async with asyncio.timeout(self.timeout_seconds):
                async with client.stream("GET", path) as response:
                    raw_status = response.status_code
                    status = raw_status if 100 <= raw_status <= 599 else None
                    if raw_status != 200:
                        raise ValueError("Primary probe was unsuccessful")
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise ValueError("Compressed probe responses are not accepted")
                    body = bytearray()
                    if response.is_stream_consumed:
                        body.extend(response.content)
                    else:
                        async for chunk in response.aiter_raw():
                            body.extend(chunk)
                            if len(body) > MAX_PROBE_BYTES:
                                raise ValueError("Primary probe response exceeds its byte limit")
                    if len(body) > MAX_PROBE_BYTES:
                        raise ValueError("Primary probe response exceeds its byte limit")
                    text = bytes(body).decode("utf-8")
                    parsed = json.loads(
                        text, object_pairs_hook=_unique_object, parse_constant=_reject_constant
                    )
                    if name == "readiness":
                        ok = (
                            isinstance(parsed, dict)
                            and type(parsed.get("phase")) is int
                            and parsed == {"status": "ready", "phase": 2, "service": "primary"}
                        )
                    else:
                        # Wire snapshots require their supplied hash; the loader
                        # recomputes it instead of trusting the declaration.
                        CatalogSnapshot.model_validate_json(text)
                        load_catalog_json(text)
                        ok = True
        except (
            httpx.HTTPError,
            httpx.StreamError,
            TimeoutError,
            ValueError,
            UnicodeError,
            RecursionError,
        ):
            ok = False
        elapsed = max(0, int((self._clock() - started) * 1000))
        if name == "readiness":
            return ProbeCheck(probe="readiness", ok=ok, status=status, latency_ms=elapsed)
        return ProbeCheck(probe="catalog", ok=ok, status=status, latency_ms=elapsed)
