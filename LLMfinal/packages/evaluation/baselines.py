"""Frozen deterministic comparison validators; never imported by a generated worker."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from packages.contracts.models import CanonicalOrderRequest, CatalogSnapshot, RecoverySpec
from packages.contracts.ordering import OrderValidationError, price_order

BASELINE_VERSION = "baseline-v1"


@dataclass(frozen=True)
class BaselineDecision:
    condition: Literal["S0", "S1"]
    accepted: bool
    errors: tuple[str, ...]
    version: str = BASELINE_VERSION


def evaluate_baseline(
    condition: Literal["S0", "S1"],
    request: CanonicalOrderRequest,
    catalog: CatalogSnapshot,
    spec: RecoverySpec | None = None,
) -> BaselineDecision:
    """Validation component only; admission, durable storage and UI come separately."""
    if condition not in {"S0", "S1"}:
        raise ValueError("unknown baseline condition")
    errors: list[str] = []
    try:
        _, total = price_order(request, catalog)
    except OrderValidationError as exc:
        return BaselineDecision(condition, False, (exc.code,))
    values = request.fields.model_dump()
    if condition == "S0":
        # S0's fixed original form supports no dynamic fields. This is frozen now.
        if any(value is not None for value in values.values()):
            errors.append("UNSUPPORTED_FIELD")
        return BaselineDecision(condition, not errors, tuple(errors))
    if spec is None:
        raise ValueError("S1 requires an explicit frozen specification")
    if spec.catalog_version != catalog.catalog_version or any(
        unknown.severity == "blocking" for unknown in spec.unknowns
    ):
        return BaselineDecision(condition, False, ("INVALID_SPEC",))
    declared = {field.name: field for field in spec.order_fields}
    supported_types = {
        "pickup_time": {"local_time", "enum"},
        "table_number": {"integer"},
        "allergy_memo": {"string", "enum"},
    }
    if any(field.value_type not in supported_types[name] for name, field in declared.items()):
        return BaselineDecision(condition, False, ("INVALID_SPEC",))
    if any(value is not None and key not in declared for key, value in values.items()):
        errors.append("UNDECLARED_FIELD")
    for name, field in declared.items():
        value = values[name]
        if field.required and value is None:
            errors.append("REQUIRED_" + name.upper())
        if value is not None:
            if (
                field.max_length is not None
                and isinstance(value, str)
                and len(value) > field.max_length
            ):
                errors.append("FIELD_LENGTH")
            if field.enum_values is not None and value not in field.enum_values:
                errors.append("FIELD_ENUM")
    for rule in spec.business_rules:
        parameters = rule.parameters
        if rule.kind == "required_field" and rule.target_field is not None:
            passed = values[rule.target_field] is not None
        elif rule.kind == "min_total" and parameters.min_total_krw is not None:
            passed = total >= parameters.min_total_krw
        elif rule.kind == "max_quantity" and parameters.max_per_item is not None:
            passed = all(item.quantity <= parameters.max_per_item for item in request.items)
        elif rule.kind == "allowed_time_window":
            pickup = request.fields.pickup_time
            passed = (
                pickup is not None
                and parameters.time_start is not None
                and parameters.time_end is not None
                and parameters.time_start <= pickup <= parameters.time_end
            )
        else:
            raise ValueError("unsupported rule")
        if not passed:
            errors.append("RULE_" + rule.rule_id.upper())
    return BaselineDecision(condition, not errors, tuple(errors))
