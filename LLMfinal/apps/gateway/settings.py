"""Explicit local gateway configuration; importing this module reads no secrets."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class GatewaySettings:
    database_path: Path
    primary_base_url: str
    gateway_token: str = field(repr=False)
    controller_token: str = field(repr=False)
    fence_dsn: str = field(default="", repr=False)
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost")
    drain_timeout_seconds: float = 5.0
    request_timeout_seconds: float = 3.0
    evidence_registry_path: Path | None = None

    def __post_init__(self) -> None:
        parsed = urlsplit(self.primary_base_url)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "localhost"}
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
            or parsed.port is None
        ):
            raise ValueError("primary URL must name a fixed local HTTP endpoint")
        if min(len(self.gateway_token), len(self.controller_token)) < 32:
            raise ValueError("gateway and controller tokens need at least 32 characters")
        if self.gateway_token == self.controller_token:
            raise ValueError("gateway and controller credentials must be distinct")
        if not 0 < self.drain_timeout_seconds <= 30:
            raise ValueError("drain timeout must be bounded")
        if not 0 < self.request_timeout_seconds <= 10:
            raise ValueError("primary request timeout must be bounded")
        if not self.allowed_hosts or not set(self.allowed_hosts) <= {"127.0.0.1", "localhost"}:
            raise ValueError("only local Host names are allowed")

    @classmethod
    def from_env(cls) -> GatewaySettings:
        return cls(
            database_path=Path(os.environ["GATEWAY_DATABASE_PATH"]),
            primary_base_url=os.environ["PRIMARY_BASE_URL"],
            gateway_token=os.environ["GATEWAY_TOKEN"],
            controller_token=os.environ["CONTROLLER_TOKEN"],
            fence_dsn=os.environ["FENCE_READ_DSN"],
            evidence_registry_path=Path(os.environ["EVIDENCE_REGISTRY_PATH"])
            if os.environ.get("EVIDENCE_REGISTRY_PATH")
            else None,
        )
