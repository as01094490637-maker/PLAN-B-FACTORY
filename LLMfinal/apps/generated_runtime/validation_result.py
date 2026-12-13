"""Strict generated-validator result ABI; no source loading or execution."""

from __future__ import annotations

from typing import Annotated, Self

from pydantic import Field, model_validator

from packages.contracts.common import StrictModel
from packages.contracts.models import ValidationIssue


class ValidationResult(StrictModel):
    accepted: bool
    errors: Annotated[list[ValidationIssue], Field(max_length=50)]

    @model_validator(mode="after")
    def acceptance_matches_errors(self) -> Self:
        if self.accepted != (not self.errors):
            raise ValueError("accepted must be true exactly when errors is empty")
        return self
