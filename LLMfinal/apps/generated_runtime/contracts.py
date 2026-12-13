"""Public fixed ABI data contracts only; no generated imports or code execution."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import Field, JsonValue, model_validator

from packages.contracts.common import Slug, StrictModel, canonical_bytes
from packages.contracts.models import DynamicFieldName, RecoverySpec


class PageMapping(StrictModel):
    index: Literal["index"]
    checkout: Literal["checkout"]
    confirmation: Literal["confirmation"]


class GeneratedMapping(StrictModel):
    schema_version: Literal["1.0"]
    fields: Annotated[list[DynamicFieldName], Field(max_length=3)]
    required_fields: Annotated[list[DynamicFieldName], Field(max_length=3)]
    rule_ids: Annotated[list[Slug], Field(max_length=30)]
    pages: PageMapping

    @model_validator(mode="after")
    def unique_mapping(self) -> Self:
        for values in (self.fields, self.required_fields, self.rule_ids):
            if len(values) != len(set(values)):
                raise ValueError("duplicate mapping identifier")
        if not set(self.required_fields).issubset(self.fields):
            raise ValueError("required mapping field is undeclared")
        return self


class RouteResult(StrictModel):
    template_id: Literal["index", "checkout", "confirmation"]
    context: Annotated[dict[str, JsonValue], Field(max_length=12)]

    @model_validator(mode="after")
    def bounded_context(self) -> Self:
        if set(self.context) - {
            "catalog",
            "products",
            "order",
            "fields",
            "errors",
            "title",
            "message",
        }:
            raise ValueError("unknown route context key")
        if len(canonical_bytes(self)) > 65536:
            raise ValueError("route context exceeds 64 KiB")
        return self


def validate_mapping(mapping: GeneratedMapping, spec: RecoverySpec) -> None:
    if set(mapping.fields) != {field.name for field in spec.order_fields}:
        raise ValueError("mapping fields differ from spec")
    if set(mapping.required_fields) != {
        field.name for field in spec.order_fields if field.required
    }:
        raise ValueError("mapping required fields differ from spec")
    if set(mapping.rule_ids) != {rule.rule_id for rule in spec.business_rules}:
        raise ValueError("mapping rules differ from spec")
