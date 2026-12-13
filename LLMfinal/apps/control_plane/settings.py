"""Explicit Phase 3 host configuration; no secrets or I/O at module import."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from .client import GatewayClient
from .fence import FenceController
from .probes import PrimaryProber

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class ControlSettings:
    source_root: Path
    registry_root: Path
    gateway_base_url: str
    primary_base_url: str
    gateway_token: str = field(repr=False)
    controller_token: str = field(repr=False)
    fault_token: str = field(repr=False)
    operator_token: str = field(repr=False)
    fence_dsn: str = field(repr=False)

    def __post_init__(self) -> None:
        tokens = (self.gateway_token, self.controller_token, self.fault_token, self.operator_token)
        if len(set(tokens)) != 4 or any(not value.isascii() or len(value) < 32 for value in tokens):
            raise ValueError("Four distinct explicit ASCII capability tokens are required")
        source, registry = self.source_root.resolve(), self.registry_root.resolve()
        if (
            not source.is_relative_to(ROOT)
            or not registry.is_relative_to(ROOT)
            or source == registry
            or source in registry.parents
            or registry in source.parents
        ):
            raise ValueError("Separate source and registry paths inside this project are required")
        GatewayClient(self.gateway_base_url, self.controller_token)
        PrimaryProber(self.primary_base_url, self.gateway_token)
        FenceController(self.fence_dsn)

    @classmethod
    def from_env(cls) -> ControlSettings:
        return cls(
            source_root=Path(os.environ["CONTROL_SOURCE_ROOT"]),
            registry_root=Path(os.environ["EVIDENCE_REGISTRY_PATH"]),
            gateway_base_url=os.environ["GATEWAY_BASE_URL"],
            primary_base_url=os.environ["PRIMARY_BASE_URL"],
            gateway_token=os.environ["GATEWAY_TOKEN"],
            controller_token=os.environ["CONTROLLER_TOKEN"],
            fault_token=os.environ["PRIMARY_FAULT_TOKEN"],
            operator_token=os.environ["CONTROL_OPERATOR_TOKEN"],
            fence_dsn=os.environ["CONTROL_FENCE_DSN"],
        )
