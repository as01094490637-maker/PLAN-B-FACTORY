"""Bounded fixed-destination controller requests; no arbitrary URLs or retries."""

from __future__ import annotations

import json
import time
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from packages.contracts.models import WorkflowCommand


class ControlError(RuntimeError):
    def __init__(self, code: str = "GATEWAY_UNAVAILABLE") -> None:
        super().__init__(code)
        self.code = code


class GatewayClient:
    def __init__(self, base_url: str, token: str) -> None:
        parsed = urlsplit(base_url)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "localhost"}
            or parsed.port is None
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise ValueError("A fixed loopback gateway URL is required")
        if len(token) < 32 or not token.isascii():
            raise ValueError("An explicit ASCII controller token is required")
        self._url, self._token = base_url.rstrip("/"), token

    def _request(self, method: str, path: str, payload: object = None) -> object:
        try:
            started = time.monotonic()
            with httpx.Client(
                base_url=self._url, timeout=8, follow_redirects=False, trust_env=False
            ) as client:
                with client.stream(
                    method,
                    path,
                    json=payload if method != "GET" else None,
                    headers={"Authorization": "Bearer " + self._token},
                ) as response:
                    data = bytearray()
                    for chunk in response.iter_bytes():
                        data.extend(chunk)
                        if len(data) > 131_072 or time.monotonic() - started > 8:
                            raise ControlError("CONTROL_RESPONSE_LIMIT")
                    if response.status_code != 200:
                        raise ControlError("GATEWAY_COMMAND_REJECTED")
                    return json.loads(data)
        except (httpx.HTTPError, ValueError) as exc:
            raise ControlError() from exc

    def admission(self) -> dict[str, object]:
        value = self._request("GET", "/internal/admission")
        if not isinstance(value, dict):
            raise ControlError("INVALID_ADMISSION_RESPONSE")
        return value

    def close(self, revision: int, epoch: int) -> dict[str, object]:
        value = self._request(
            "POST",
            "/internal/admission",
            {"expected_revision": revision, "epoch": epoch, "mode": "NONE"},
        )
        if (
            not isinstance(value, dict)
            or value.get("mode") != "NONE"
            or value.get("epoch") != epoch
            or value.get("drained") is not True
        ):
            raise ControlError("GATEWAY_NOT_DRAINED")
        return value

    def active_run(self) -> dict[str, object] | None:
        value = self._request("GET", "/internal/workflow/active")
        if value is not None and not isinstance(value, dict):
            raise ControlError("INVALID_RUN_RESPONSE")
        return value

    def command(self, command: WorkflowCommand) -> dict[str, object]:
        value = self._request(
            "POST", "/internal/workflow/commands", command.model_dump(mode="json")
        )
        if not isinstance(value, dict):
            raise ControlError("INVALID_COMMAND_RESPONSE")
        return value

    def run(self, run_id: UUID) -> object:
        return self._request("GET", "/internal/runs/" + str(run_id))

    def events(self, run_id: UUID) -> object:
        return self._request("GET", "/internal/runs/" + str(run_id) + "/events")
