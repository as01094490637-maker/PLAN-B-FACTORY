"""Explicit trusted primary configuration; no import-time I/O."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class PrimarySettings:
    database_url: str = field(repr=False)
    gateway_token: str = field(repr=False)
    catalog_path: Path
    profile: str = "dev_a"
    enable_dev_faults: bool = False
    fault_token: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        if not self.database_url.strip():
            raise ValueError("Primary database configuration is required")
        if len(self.gateway_token) < 32 or not self.gateway_token.isascii():
            raise ValueError("Use a separate ASCII gateway token of at least 32 characters")
        if self.profile not in {"dev_a", "dev_b"}:
            raise ValueError("Unknown trusted primary rule profile")
        if type(self.enable_dev_faults) is not bool:
            raise ValueError("Development fault flag must be a boolean")
        if self.enable_dev_faults and (
            len(self.fault_token) < 32
            or not self.fault_token.isascii()
            or self.fault_token == self.gateway_token
        ):
            raise ValueError("Enabled development faults require a separate ASCII fault capability")

    @classmethod
    def from_env(cls) -> PrimarySettings | None:
        names = ("PRIMARY_DATABASE_URL", "PRIMARY_GATEWAY_TOKEN", "PRIMARY_CATALOG_PATH")
        values = [os.environ.get(name) for name in names]
        flag = os.environ.get("PRIMARY_ENABLE_DEV_FAULTS", "false")
        if flag not in {"true", "false"}:
            raise ValueError("PRIMARY_ENABLE_DEV_FAULTS must be exactly true or false")
        if all(value is None for value in values):
            if flag == "true":
                raise ValueError("Development faults require an explicitly configured runtime")
            return None
        if not all(values):
            raise ValueError("Incomplete primary configuration")
        database_url, gateway_token, catalog_path = values
        assert database_url is not None and gateway_token is not None and catalog_path is not None
        return cls(
            database_url,
            gateway_token,
            Path(catalog_path),
            os.environ.get("PRIMARY_RULE_PROFILE", "dev_a"),
            flag == "true",
            os.environ.get("PRIMARY_FAULT_TOKEN", ""),
        )
