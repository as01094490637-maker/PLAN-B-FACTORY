"""Internal trusted case ledger; these are measured results, never model claims."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import Field, JsonValue, model_validator

from packages.contracts.common import NonEmpty, Slug, StrictModel, canonical_bytes


class CaseResult(StrictModel):
    case_id: Slug
    suite: Literal["fixed", "authored", "oracle", "sandbox"]
    status: Literal["pass", "fail", "error", "blocked"]
    code: NonEmpty | None
    duration_ms: Annotated[int, Field(ge=0)]
    evidence: Annotated[dict[str, JsonValue], Field(max_length=20)]

    @model_validator(mode="after")
    def bounded_evidence(self) -> Self:
        if len(canonical_bytes(self)) > 131072:
            raise ValueError("case ledger entry exceeds 128 KiB")
        if self.status == "pass" and self.code is not None:
            raise ValueError("passing case cannot carry an error code")
        return self
