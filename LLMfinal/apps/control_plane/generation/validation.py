"""Validate evidence links and model DTOs without importing or executing generated code."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ValidationError

from packages.contracts.models import (
    CatalogSnapshot,
    EvidenceBundle,
    EvidenceRef,
    GenerationOutput,
    RecoverySpec,
    TestPlan,
    validate_spec_against_bundle,
    validate_test_plan_against_spec,
)
from packages.contracts.ordering import load_catalog_json

from ..evidence import EvidenceValidationError, read_registered_bundle
from .types import MAX_AUTHORED_CASES_PER_JOB, GenerationError


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise GenerationError("DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def _constant(value: str) -> None:
    raise GenerationError("NONFINITE_JSON")


def parse_role_output[T: BaseModel](text: str, model_type: type[T]) -> T:
    try:
        if len(text.encode("utf-8")) > 1048576:
            raise GenerationError("OUTPUT_TOO_LARGE")
        raw = json.loads(text, object_pairs_hook=_object, parse_constant=_constant)
        return model_type.model_validate_json(json.dumps(raw, ensure_ascii=False, allow_nan=False))
    except GenerationError:
        raise
    except (ValueError, TypeError, UnicodeError, RecursionError, ValidationError):
        raise GenerationError("INVALID_OUTPUT_SCHEMA") from None


@dataclass(frozen=True)
class FrozenContext:
    bundle: EvidenceBundle
    run_id: UUID
    catalog: CatalogSnapshot
    content: Mapping[str, str]


def load_context(
    registry_root: Path,
    run_id: UUID,
    bundle_sha256: str,
    *,
    now: datetime | None = None,
    incident_id: UUID | None = None,
) -> FrozenContext:
    try:
        bundle, raw = read_registered_bundle(
            registry_root,
            run_id,
            bundle_sha256,
            incident_id,
            now,
        )
        content = {name: value.decode("utf-8") for name, value in raw.items()}
        return FrozenContext(
            bundle, run_id, load_catalog_json(content["catalog.json"]), MappingProxyType(content)
        )
    except (EvidenceValidationError, OSError, ValueError, KeyError, UnicodeError):
        raise GenerationError("INVALID_REGISTERED_EVIDENCE") from None


def _quote(ref: EvidenceRef, context: FrozenContext) -> None:
    artifact = next((a for a in context.bundle.artifacts if a.artifact_id == ref.artifact_id), None)
    if artifact is None:
        raise GenerationError("UNKNOWN_EVIDENCE_REF")
    text = context.content[artifact.relative_path]
    if ref.locator.startswith("lines:"):
        start, end = map(int, ref.locator[6:].split("-"))
        lines = text.splitlines()
        if end > len(lines):
            raise GenerationError("EVIDENCE_LOCATOR_RANGE")
        selected = "\n".join(lines[start - 1 : end])
    else:
        if artifact.media_type != "application/json":
            raise GenerationError("EVIDENCE_LOCATOR_TYPE")
        value: Any = json.loads(text)
        try:
            for part in ref.locator.split("/")[1:] if ref.locator else []:
                if "~" in part.replace("~0", "").replace("~1", ""):
                    raise ValueError("invalid pointer escape")
                key = part.replace("~1", "/").replace("~0", "~")
                if isinstance(value, list):
                    if not key.isascii() or not key.isdecimal() or str(int(key)) != key:
                        raise ValueError("invalid array index")
                    value = value[int(key)]
                elif isinstance(value, dict):
                    value = value[key]
                else:
                    raise ValueError("pointer traverses scalar")
        except (KeyError, IndexError, ValueError, TypeError):
            raise GenerationError("EVIDENCE_LOCATOR_RANGE") from None
        selected = (
            value
            if isinstance(value, str)
            else json.dumps(value, ensure_ascii=False, sort_keys=True)
        )
    if ref.quote not in selected:
        raise GenerationError("EVIDENCE_QUOTE_MISMATCH")


def _validate_spec_lexical(spec: RecoverySpec, context: FrozenContext) -> None:
    """Historical lexical policy only; current generation must call validate_spec."""
    try:
        validate_spec_against_bundle(spec, context.bundle)
    except ValueError:
        if any(u.severity == "blocking" for u in spec.unknowns):
            raise GenerationError("BLOCKING_UNKNOWN") from None
        raise GenerationError("INVALID_SPEC_BINDING") from None
    if spec.run_id != context.run_id or spec.catalog_version != context.catalog.catalog_version:
        raise GenerationError("INVALID_SPEC_BINDING")
    if {f.feature_id for f in spec.features} != {
        "catalog_view",
        "cart",
        "order_submit",
        "order_confirmation",
    }:
        raise GenerationError("MISSING_CORE_FEATURE")
    fields = {f.name: f for f in spec.order_fields}
    expected_types = {
        "pickup_time": "local_time",
        "table_number": "integer",
        "allergy_memo": "string",
    }
    if any(f.value_type != expected_types[f.name] for f in fields.values()):
        raise GenerationError("UNSUPPORTED_FIELD_TYPE")
    rules: dict[tuple[str, str | None], object] = {}
    required = set()
    for rule in spec.business_rules:
        key = (rule.kind, rule.target_field)
        if key in rules:
            raise GenerationError("CONFLICTING_RULES")
        rules[key] = rule
        if rule.kind == "required_field":
            required.add(rule.target_field)
    if required != {f.name for f in fields.values() if f.required}:
        raise GenerationError("REQUIRED_RULE_MISMATCH")
    refs = [ref for item in spec.features for ref in item.evidence_refs]
    refs += [ref for field in spec.order_fields for ref in field.evidence_refs]
    refs += [ref for rule in spec.business_rules for ref in rule.evidence_refs]
    refs += [ref for unknown in spec.unknowns for ref in unknown.evidence_refs]
    for ref in refs:
        _quote(ref, context)


_FIELD_TERMS = {
    "pickup_time": r"pickup(?:_|\s+)time",
    "table_number": r"table(?:_|\s+)number",
    "allergy_memo": r"allergy(?:_|\s+)memo",
}


def _field_grounding(name: str, required: bool, refs: list[EvidenceRef]) -> None:
    # A bounded check for the P0 English vocabulary, not general entailment.
    term = _FIELD_TERMS[name]
    anchor = re.compile(r"(?<!\w)" + term + r"(?!\w)", re.IGNORECASE)
    excluded = re.compile(r"(?<!\w)no\s+" + term + r"(?!\w)", re.IGNORECASE)
    optional = re.compile(r"(?<!\w)" + term + r"\s+is\s+optional\b", re.IGNORECASE)
    mandatory = re.compile(r"(?<!\w)" + term + r"\s+is\s+required\b", re.IGNORECASE)
    for ref in refs:
        if anchor.search(ref.quote) is None:
            raise GenerationError("FIELD_EVIDENCE_MISMATCH")
        if excluded.search(ref.quote) is not None:
            raise GenerationError("FIELD_EXCLUDED_BY_EVIDENCE")
        if (required and optional.search(ref.quote)) or (
            not required and mandatory.search(ref.quote)
        ):
            raise GenerationError("FIELD_REQUIRED_EVIDENCE_MISMATCH")


def validate_spec(spec: RecoverySpec, context: FrozenContext) -> None:
    """Validate current source bindings and bounded P0 field/evidence consistency."""
    _validate_spec_lexical(spec, context)
    for field in spec.order_fields:
        _field_grounding(field.name, field.required, field.evidence_refs)
    for rule in spec.business_rules:
        if rule.kind == "required_field":
            assert rule.target_field is not None
            _field_grounding(rule.target_field, True, rule.evidence_refs)


def validate_test_plan(plan: TestPlan, spec: RecoverySpec, spec_sha256: str) -> None:
    """Bound new-job inference work while preserving all existing coverage/binding checks."""
    if len(plan.cases) > MAX_AUTHORED_CASES_PER_JOB:
        raise GenerationError("TEST_PLAN_JOB_CASE_LIMIT")
    validate_test_plan_against_spec(plan, spec, spec_sha256)


def validate_generated(output: GenerationOutput, spec: RecoverySpec) -> None:
    from packages.contracts.common import contract_digest

    required = {f.feature_id for f in spec.features} | {r.rule_id for r in spec.business_rules}
    if output.run_id != spec.run_id or output.recovery_spec_sha256 != contract_digest(spec):
        raise GenerationError("GENERATION_BINDING_MISMATCH")
    if set(output.implemented_requirement_ids) != required or output.unresolved_requirement_ids:
        raise GenerationError("UNRESOLVED_REQUIREMENTS")
    if any(not file.content_utf8.strip() for file in output.files):
        raise GenerationError("EMPTY_GENERATED_FILE")
