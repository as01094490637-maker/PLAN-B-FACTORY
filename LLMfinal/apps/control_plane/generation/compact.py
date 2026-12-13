"""Opt-in compact transport DTOs compiled mechanically into unchanged wire contracts.

The model still selects every business decision, value, citation and file content.
Only fixed structure, duplicate declarations and host-owned identity are compiled here.
No candidate source is imported, executed, repaired or replaced.
"""

from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Annotated, Any, Literal, cast

from pydantic import BaseModel, Field

from packages.contracts.common import (
    LocalTime,
    Money,
    Slug,
    StrictModel,
    canonical_bytes,
    contract_digest,
)
from packages.contracts.models import (
    CORE_RESPONSE_FIELDS,
    GENERATED_PATHS,
    CatalogSnapshot,
    EvidenceBundle,
    EvidenceRef,
    ExpectedResponse,
    GenerationOutput,
    RecoverySpec,
    TestPlan,
    TestRequest,
    Unknown,
)

from .public_framework import PUBLIC_SCAFFOLD_VERSION, SCAFFOLD_FILES
from .types import MAX_AUTHORED_CASES_PER_JOB, GenerationError, RoleRequest, json_bytes
from .validation import _FIELD_TERMS, parse_role_output, validate_test_plan

PROFILE = "compact-local-v1"
PROMPT_VERSION = "phase4-v16-authored-contracts"
ITEM_ABI_PROMPT_VERSION = "phase4-v18-item-abi"
THINKING_EVIDENCE_PROMPT_VERSION = "phase4-v19-thinking-evidence"
NONTHINKING_EVIDENCE_PROMPT_VERSION = "phase4-v20-bounded-evidence"
PUBLIC_FEEDBACK_PROMPT_VERSION = "phase4-v21-public-feedback"
SINGLE_ITEM_TESTS_PROMPT_VERSION = "phase4-v22-single-item-tests"
CALCULATED_TESTS_PROMPT_VERSION = "phase4-v23-calculated-tests"
# P22 hypothesis, not a measured result: one chosen item may reduce Author arithmetic
# errors. This narrows authored fixtures only, never app/oracle multi-item coverage.
BOUNDED_PROMPT_VERSION = "phase4-v15-bounded-runtime"
STATUS_PROMPT_VERSION = "phase4-v14-requirement-status"
ABI_PROMPT_VERSION = "phase4-v13-platform-abi"
TESTS_PROMPT_VERSION = "phase4-v12-compact-tests"
PREVIOUS_PROMPT_VERSION = "phase4-v11-exact-refs"
LEGACY_PROMPT_VERSION = "phase4-v10-compact-transport"
SUPPORTED_PROMPT_VERSIONS = frozenset(
    {
        PROMPT_VERSION,
        PUBLIC_SCAFFOLD_VERSION,
        ITEM_ABI_PROMPT_VERSION,
        THINKING_EVIDENCE_PROMPT_VERSION, NONTHINKING_EVIDENCE_PROMPT_VERSION,
        PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
        BOUNDED_PROMPT_VERSION,
        STATUS_PROMPT_VERSION,
        ABI_PROMPT_VERSION,
        TESTS_PROMPT_VERSION,
        PREVIOUS_PROMPT_VERSION,
        LEGACY_PROMPT_VERSION,
    }
)
_STATUS_PROMPT_VERSIONS = frozenset(
    {
        PROMPT_VERSION, PUBLIC_SCAFFOLD_VERSION, ITEM_ABI_PROMPT_VERSION,
        THINKING_EVIDENCE_PROMPT_VERSION, NONTHINKING_EVIDENCE_PROMPT_VERSION,
        PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
        BOUNDED_PROMPT_VERSION, STATUS_PROMPT_VERSION,
    }
)
_BASE_PROMPT_VERSION = "phase4-v9-grounded-refs"
_PROMPT_ROOT = Path(__file__).resolve().parents[3] / "prompts" / "phase4"
_FEATURES = ("catalog_view", "cart", "order_submit", "order_confirmation")
_FIELD_TYPES = {"pickup_time": "local_time", "table_number": "integer", "allergy_memo": "string"}
_CANONICAL: dict[str, type[BaseModel]] = {
    "planner": RecoverySpec,
    "test_author": TestPlan,
    "generator": GenerationOutput,
}
_Refs = Annotated[list[EvidenceRef], Field(max_length=20)]
_PositiveRefs = Annotated[list[EvidenceRef], Field(min_length=1, max_length=20)]
_MAX_GLOBAL_REFS = 64
_EXACT_REF_INSTRUCTION = (
    "\nFor this P11 request, generic evidence_refs select an exact artifact_id/locator/quote triple "
    "from the schema. Keep its punctuation and text unchanged; do not mix fields from different "
    "triples. Long-line quotes are already bounded original prefixes. Select evidence; never "
    "transcribe, shorten or repair its quote. Field-specific citation choices remain stricter.\n"
)
_PLATFORM_INSTRUCTION = (
    "\nTrusted P0 platform facts: canonical core items contain only product_id and quantity. "
    "The trusted host owns catalog pricing, idempotency, persistence and database mapping; "
    "no dedicated SQL order-item table is required. Explicitly excluded fields, optional "
    "nonrequired fields and forbidden payment/contact data being absent are not blocking unknowns. "
    "Declare a pickup_window only from explicit start/end evidence and when pickup_time is enabled. "
    "Essential unresolved or conflicting business requirements still block the job. You must "
    "choose every business state and value from evidence; the host does not choose them for you.\n"
)
_GENERATOR_ABI_INSTRUCTION = (
    "\nTrusted P0 ABI clarification: each order item has product_id and quantity, with no "
    "price_krw. Look up the matching product_id in catalog.products and use integer quantity "
    "times its catalog price_krw. All three dynamic field keys are always present and nullable; "
    "required-field absence is null, so check the value rather than key membership. Error codes "
    "must match ValidationIssue's uppercase pattern ^[A-Z][A-Z0-9_]{0,63}$. Every render_page "
    "has order null, including checkout and confirmation; form every page context from the "
    "catalog and declared fields. RouteResult context keys remain limited to catalog, products, "
    "order, fields, errors, title and message. The trusted host owns persistence and receipt identity.\n"
)
_GENERATOR_SHAPE_INSTRUCTION = """
Public argument shapes (type declarations, not implementation code):
OrderItem = {product_id: str, quantity: int}
OrderDynamicFields = {pickup_time: str|null, table_number: int|null, allergy_memo: str|null}
CanonicalOrderRequest = {schema_version: '1.0', catalog_version: str, items: list[OrderItem],
customer_alias: str, fields: OrderDynamicFields}
CatalogProduct = {product_id: str, name: str, price_krw: int, available: bool}
CatalogSnapshot = {catalog_version: str, captured_at: str, currency: 'KRW',
products: list[CatalogProduct], sha256: str}
WorkerRequest = {schema_version: '1.0', request_id: str, candidate_id: str,
operation: 'render_page'|'validate_order', method: 'GET'|'POST', page_id: str|null,
order: CanonicalOrderRequest|null, catalog: CatalogSnapshot, spec_sha256: str}
RouteResult = {template_id: 'index'|'checkout'|'confirmation', context: object}
ValidationResult = {accepted: bool, errors: list[{field: str, code: str}]}
routes.handle receives WorkerRequest. validation.validate_order receives order and catalog separately.
Inputs are plain dictionaries and lists, not attribute objects; access named properties by dictionary key.
order.items and catalog.products are lists; dynamic values are nested in order.fields.
WorkerRequest has exactly the keys above, with no top-level fields, required_fields or rule_ids.
Field definitions, required-field metadata and rule IDs come from the frozen RecoverySpec;
declare the metadata needed by your generated routes/templates in your generated source.
Templates receive your returned context, so include only the catalog/products and your declared
field metadata that they use. Do not assume WorkerRequest supplies field-definition metadata.
RouteResult.context permits only catalog, products, order, fields, errors, title and message.
All render_page calls have order null. accepted is true exactly when errors is empty, and false
whenever any validation error exists. These public shapes supply no business values or test oracle.
"""


class _FeatureDecision(StrictModel):
    supported: bool
    evidence_refs: _Refs


class _Features(StrictModel):
    catalog_view: _FeatureDecision
    cart: _FeatureDecision
    order_submit: _FeatureDecision
    order_confirmation: _FeatureDecision


class _FieldDecision(StrictModel):
    status: Literal["required", "optional", "excluded", "not_evidenced"]
    evidence_refs: _Refs
    max_length: Annotated[int, Field(gt=0, le=200)] | None


class _NonStringDecision(_FieldDecision):
    max_length: None


class _Fields(StrictModel):
    pickup_time: _NonStringDecision
    table_number: _NonStringDecision
    allergy_memo: _FieldDecision


class _MinTotal(StrictModel):
    value: Money
    evidence_refs: _PositiveRefs


class _MaxQuantity(StrictModel):
    value: Annotated[int, Field(ge=1, le=99)]
    evidence_refs: _PositiveRefs


class _PickupWindow(StrictModel):
    time_start: LocalTime
    time_end: LocalTime
    evidence_refs: _PositiveRefs


class _Constraints(StrictModel):
    min_total: _MinTotal | None
    max_quantity: _MaxQuantity | None
    pickup_window: _PickupWindow | None


class _PlannerOutput(StrictModel):
    fields: _Fields
    features: _Features
    constraints: _Constraints
    unknowns: Annotated[list[Unknown], Field(max_length=30)]


class _Files(StrictModel):
    routes: str = Field(alias="generated/routes.py")
    validation: str = Field(alias="generated/validation.py")
    mapping: str = Field(alias="generated/mapping.json")
    index: str = Field(alias="generated/templates/index.html")
    checkout: str = Field(alias="generated/templates/checkout.html")
    confirmation: str = Field(alias="generated/templates/confirmation.html")
    css: str = Field(alias="generated/static/generated.css")


class _GeneratorOutput(StrictModel):
    files: _Files
    implemented_requirement_ids: Annotated[list[Slug], Field(min_length=1, max_length=34)]
    unresolved_requirement_ids: Annotated[list[Slug], Field(max_length=34)]


class _GeneratorStatusOutput(StrictModel):
    files: _Files
    requirement_status: dict[str, Literal["implemented", "unresolved"]]


class _OrderCase(StrictModel):
    request: TestRequest
    expected: ExpectedResponse


class _AuthorOutput(StrictModel):
    catalog: ExpectedResponse
    cart: ExpectedResponse
    confirmation: ExpectedResponse
    valid_order: _OrderCase
    rule_rejections: dict[str, _OrderCase]


class _OrderCheck(StrictModel):
    a_product_id: Slug
    b_quantity: Annotated[int, Field(ge=1, le=99)]
    c_unit_price_krw: Money
    d_total_krw: Money
    e_violated_rule_ids: Annotated[list[Slug], Field(max_length=30)]


class _CalculatedOrderCase(StrictModel):
    a_check: _OrderCheck
    b_case: _OrderCase


class _CalculatedAuthorOutput(StrictModel):
    catalog: ExpectedResponse
    cart: ExpectedResponse
    confirmation: ExpectedResponse
    valid_order: _CalculatedOrderCase
    rule_rejections: dict[str, _CalculatedOrderCase]


def _strict_schema(value: Any) -> Any:
    if isinstance(value, dict):
        result = {key: _strict_schema(item) for key, item in value.items() if key != "default"}
        if "properties" in result:
            result["required"] = list(result["properties"])
            result["additionalProperties"] = False
        return result
    if isinstance(value, list):
        return [_strict_schema(item) for item in value]
    return value


def _input_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise GenerationError("COMPACT_PROFILE_MISMATCH")
        result[key] = value
    return result


def _payload(request: RoleRequest) -> dict[str, Any]:
    try:
        value = json.loads(request.input_json, object_pairs_hook=_input_object)
        if not isinstance(value, dict) or value["run_id"] != str(request.run_id):
            raise ValueError("request identity")
        catalog = CatalogSnapshot.model_validate_json(json_bytes(value["catalog"]))
        if request.role == "planner":
            bundle = EvidenceBundle.model_validate_json(json_bytes(value["evidence_bundle"]))
            expected = [bundle.bundle_sha256, catalog.sha256]
        else:
            spec = RecoverySpec.model_validate_json(json_bytes(value["recovery_spec"]))
            if (
                spec.run_id != request.run_id
                or spec.catalog_version != catalog.catalog_version
                or value["recovery_spec_sha256"] != contract_digest(spec)
            ):
                raise ValueError("spec identity")
            expected = [value["recovery_spec_sha256"], catalog.sha256]
        if request.input_artifact_hashes != expected:
            raise ValueError("input hashes")
        return value
    except GenerationError:
        raise
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise GenerationError("COMPACT_PROFILE_MISMATCH") from None


def _global_evidence_candidates(payload: dict[str, Any]) -> list[dict[str, str]]:
    """Retrieve bounded original line prefixes without selecting any facts or decisions."""
    try:
        artifacts = payload["evidence_bundle"]["artifacts"]
        entries = {entry["artifact_id"]: entry for entry in payload["untrusted_evidence"]}
        if len(entries) != len(payload["untrusted_evidence"]) or set(entries) != {
            artifact["artifact_id"] for artifact in artifacts
        }:
            raise ValueError("evidence identity")
        maximum = EvidenceRef.model_json_schema()["properties"]["quote"]["maxLength"]
        refs: list[dict[str, str]] = []
        for artifact in artifacts:
            if artifact["media_type"] == "image/png":
                continue
            entry = entries[artifact["artifact_id"]]
            content = entry["content"]
            raw = content.encode("utf-8")
            if (
                entry["path"] != artifact["relative_path"]
                or len(raw) != artifact["bytes"]
                or hashlib.sha256(raw).hexdigest() != artifact["sha256"]
            ):
                raise ValueError("evidence bytes")
            for number, line in enumerate(content.splitlines(), 1):
                if line and len(refs) < _MAX_GLOBAL_REFS:
                    refs.append(
                        {
                            "artifact_id": artifact["artifact_id"],
                            "locator": f"lines:{number}-{number}",
                            "quote": line[:maximum],
                        }
                    )
        if not refs:
            raise ValueError("no citation options")
        return refs
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
        raise GenerationError("COMPACT_PROFILE_MISMATCH") from None


def _planner_schema(
    base: RoleRequest, payload: dict[str, Any], *, exact_refs: bool
) -> dict[str, Any]:
    schema = _strict_schema(_PlannerOutput.model_json_schema())
    schema["$defs"]["EvidenceRef"] = deepcopy(base.response_schema["$defs"]["EvidenceRef"])
    fields = schema["$defs"]["_Fields"]["properties"]
    for variant in base.response_schema["$defs"]["OrderField"]["anyOf"]:
        properties = variant["properties"]
        name = properties["name"]["enum"][0]
        decision = deepcopy(schema["$defs"][fields[name]["$ref"].split("/")[-1]])
        decision["properties"]["evidence_refs"] = deepcopy(properties["evidence_refs"])
        decision["properties"]["evidence_refs"]["minItems"] = 0
        fields[name] = decision
    if exact_refs:
        variants = []
        for candidate in _global_evidence_candidates(payload):
            variant = deepcopy(base.response_schema["$defs"]["EvidenceRef"])
            for name, value in candidate.items():
                variant["properties"][name]["enum"] = [value]
            variants.append(variant)
        schema["$defs"]["EvidenceRef"] = {"anyOf": variants}
    return cast(dict[str, Any], schema)


def _generator_schema(base: RoleRequest) -> dict[str, Any]:
    schema = _strict_schema(_GeneratorOutput.model_json_schema())
    # Canonical GeneratedFile owns UTF-8 byte bounds; this also bounds raw strings during decoding.
    for value in schema["$defs"]["_Files"]["properties"].values():
        value["maxLength"] = 65536
    for name in ("implemented_requirement_ids", "unresolved_requirement_ids"):
        schema["properties"][name] = deepcopy(base.response_schema["properties"][name])
    return cast(dict[str, Any], schema)


def _generator_requirement_ids(payload: dict[str, Any]) -> list[str]:
    return [feature["feature_id"] for feature in payload["recovery_spec"]["features"]] + [
        rule["rule_id"] for rule in payload["recovery_spec"]["business_rules"]
    ]


def _generator_status_schema(payload: dict[str, Any]) -> dict[str, Any]:
    schema = _strict_schema(_GeneratorStatusOutput.model_json_schema())
    for value in schema["$defs"]["_Files"]["properties"].values():
        value["maxLength"] = 65536
    required = _generator_requirement_ids(payload)
    schema["properties"]["requirement_status"] = {
        "type": "object",
        "properties": {
            requirement: {"type": "string", "enum": ["implemented", "unresolved"]}
            for requirement in required
        },
        "required": required,
        "additionalProperties": False,
    }
    return cast(dict[str, Any], schema)


def _author_rule_ids(payload: dict[str, Any]) -> list[str]:
    rule_ids = [rule["rule_id"] for rule in payload["recovery_spec"]["business_rules"]]
    if 4 + len(rule_ids) > MAX_AUTHORED_CASES_PER_JOB:
        raise GenerationError("TEST_PLAN_JOB_CASE_LIMIT")
    return rule_ids


def _expected_schema(
    base: RoleRequest,
    *,
    status: int,
    error_code: str | None,
    delta: int,
    empty_fields: bool = False,
) -> dict[str, Any]:
    expected = deepcopy(base.response_schema["$defs"]["ExpectedResponse"])
    properties = expected["properties"]
    properties["status"]["enum"] = [status]
    properties["error_code"] = (
        {"type": "null"}
        if error_code is None
        else {
            "type": "string",
            "enum": [error_code],
        }
    )
    properties["order_count_delta"] = {"type": "integer", "enum": [delta]}
    if empty_fields:
        properties["contains_field_names"].update(minItems=0, maxItems=0)
    return cast(dict[str, Any], expected)


def _author_request_schema(
    schema: dict[str, Any], payload: dict[str, Any], missing_required: str | None = None,
    *, single_item: bool = False,
) -> dict[str, Any]:
    """Public field types; optional P22 narrows fixture scope without choosing answers."""
    request = deepcopy(schema["$defs"]["TestRequest"])
    fields = deepcopy(schema["$defs"]["OrderDynamicFields"])
    declared = {field["name"]: field for field in payload["recovery_spec"]["order_fields"]}
    for name, original in fields["properties"].items():
        field = declared.get(name)
        if field is None or name == missing_required:
            fields["properties"][name] = {"type": "null"}
            continue
        choices = [part for part in original["anyOf"] if part.get("type") != "null"]
        if len(choices) != 1:
            raise GenerationError("COMPACT_PROFILE_MISMATCH")
        value = deepcopy(choices[0])
        if field["max_length"] is not None:
            value["maxLength"] = min(value.get("maxLength", field["max_length"]), field["max_length"])
        if field["enum_values"] is not None:
            value["enum"] = list(field["enum_values"])
        fields["properties"][name] = (
            value if field["required"] else {"anyOf": [value, {"type": "null"}]}
        )
    request["properties"]["fields"] = fields
    if single_item:
        available = [p["product_id"] for p in payload["catalog"]["products"] if p["available"]]
        if not available:
            raise GenerationError("COMPACT_PROFILE_MISMATCH")
        item = deepcopy(schema["$defs"]["TestOrderItem"])
        item["properties"]["product_id"]["enum"] = available
        item["properties"]["quantity"].update(minimum=1, maximum=99)
        request["properties"]["items"].update(items=item, minItems=1, maxItems=1)
    return cast(dict[str, Any], request)


def _author_schema(
    base: RoleRequest, payload: dict[str, Any], *, action_contracts: bool = False,
    single_item: bool = False, calculated: bool = False,
) -> dict[str, Any]:
    rule_ids = _author_rule_ids(payload)
    schema = _strict_schema(_AuthorOutput.model_json_schema())
    for name in ("TestRequest", "TestOrderItem", "OrderDynamicFields", "ExpectedResponse"):
        schema["$defs"][name] = deepcopy(base.response_schema["$defs"][name])
    allowed_fields = CORE_RESPONSE_FIELDS | {
        field["name"] for field in payload["recovery_spec"]["order_fields"]
    }

    def expected(
        status: int, error: str | None, delta: int, *, empty: bool = False,
        names: set[str] | None = None,
    ) -> dict[str, Any]:
        result = _expected_schema(
            base, status=status, error_code=error, delta=delta, empty_fields=empty
        )
        result["properties"]["contains_field_names"]["items"]["enum"] = sorted(
            allowed_fields if names is None else names
        )
        return result

    for name in ("catalog", "cart", "confirmation"):
        schema["properties"][name] = expected(200, None, 0)
    if action_contracts:
        schema["properties"]["catalog"] = expected(
            200, None, 0, names={"product_id", "name", "price_krw", "available"}
        )
        schema["properties"]["cart"] = expected(
            200, None, 0,
            names={"quantity"} | {field["name"] for field in payload["recovery_spec"]["order_fields"]},
        )
        schema["properties"]["confirmation"] = expected(200, None, 0, empty=True)
    valid = deepcopy(schema["$defs"]["_OrderCase"])
    valid["properties"]["expected"] = expected(201, None, 1)
    if action_contracts:
        valid["properties"]["expected"] = expected(
            201, None, 1,
            names={"order_ref", "idempotency_key", "request_digest", "total_amount_krw", "status", "replayed"},
        )
        valid["properties"]["request"] = _author_request_schema(schema, payload, single_item=single_item)
    schema["properties"]["valid_order"] = valid
    rejected = deepcopy(schema["$defs"]["_OrderCase"])
    rejected["properties"]["expected"] = expected(422, "BUSINESS_RULE_VIOLATION", 0, empty=True)
    schema["properties"]["rule_rejections"] = {
        "type": "object",
        "properties": {rule_id: deepcopy(rejected) for rule_id in rule_ids},
        "required": rule_ids,
        "additionalProperties": False,
    }
    if action_contracts:
        rules = {rule["rule_id"]: rule for rule in payload["recovery_spec"]["business_rules"]}
        for rule_id, case in schema["properties"]["rule_rejections"]["properties"].items():
            rule = rules[rule_id]
            missing = rule["target_field"] if rule["kind"] == "required_field" else None
            case["properties"]["request"] = _author_request_schema(schema, payload, missing, single_item=single_item)
    if calculated:
        check = _strict_schema(_OrderCheck.model_json_schema())
        check["properties"]["a_product_id"]["enum"] = [
            product["product_id"] for product in payload["catalog"]["products"] if product["available"]
        ]
        check["properties"]["e_violated_rule_ids"]["maxItems"] = len(rule_ids)
        if rule_ids:
            check["properties"]["e_violated_rule_ids"]["items"]["enum"] = rule_ids

        def checked(case: dict[str, Any]) -> dict[str, Any]:
            return {
                "type": "object", "properties": {"a_check": deepcopy(check), "b_case": case},
                "required": ["a_check", "b_case"], "additionalProperties": False,
            }

        schema["properties"]["valid_order"] = checked(schema["properties"]["valid_order"])
        rejections = schema["properties"]["rule_rejections"]["properties"]
        for rule_id, case in rejections.items():
            rejections[rule_id] = checked(case)
    return cast(dict[str, Any], schema)


def make_request(
    base: RoleRequest,
    *,
    prompt_version: str = PROMPT_VERSION,
    public_feedback: list[dict[str, Any]] | None = None,
) -> RoleRequest:
    """Change only the explicitly selected transport profile, keeping all inputs intact."""
    if (
        base.prompt_version != _BASE_PROMPT_VERSION
        or base.role not in _CANONICAL
        or prompt_version not in SUPPORTED_PROMPT_VERSIONS
        or (
            public_feedback is not None
            and (
                not isinstance(public_feedback, list)
                or any(not isinstance(item, dict) for item in public_feedback)
                or (
                    bool(public_feedback)
                    and (
                        prompt_version not in {
                            PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
                        }
                        or base.role != "test_author"
                    )
                )
            )
        )
    ):
        raise GenerationError("COMPACT_PROFILE_MISMATCH")
    payload = _payload(base)
    updates: dict[str, Any] = {"prompt_version": prompt_version}
    try:
        if base.role != "test_author":
            prompt_name = (
                "planner_evidence_compact.md"
                if base.role == "planner" and prompt_version in {
                    THINKING_EVIDENCE_PROMPT_VERSION, NONTHINKING_EVIDENCE_PROMPT_VERSION,
                    PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
                }
                else "generator_item_abi_compact.md"
                if base.role == "generator"
                and prompt_version in {
                    ITEM_ABI_PROMPT_VERSION, THINKING_EVIDENCE_PROMPT_VERSION,
                    NONTHINKING_EVIDENCE_PROMPT_VERSION, PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
                }
                else "generator_scaffold_compact.md"
                if base.role == "generator" and prompt_version == PUBLIC_SCAFFOLD_VERSION
                else
                "generator_contract_compact.md"
                if base.role == "generator" and prompt_version == PROMPT_VERSION
                else "generator_runtime_compact.md"
                if base.role == "generator" and prompt_version == BOUNDED_PROMPT_VERSION
                else "generator_status_compact.md"
                if base.role == "generator" and prompt_version == STATUS_PROMPT_VERSION
                else f"{base.role}_compact.md"
            )
            updates["system_prompt"] = (_PROMPT_ROOT / prompt_name).read_text("utf-8")
            updates["response_schema"] = (
                _planner_schema(base, payload, exact_refs=prompt_version != LEGACY_PROMPT_VERSION)
                if base.role == "planner"
                else _generator_status_schema(payload)
                if prompt_version in _STATUS_PROMPT_VERSIONS
                else _generator_schema(base)
            )
            if base.role == "generator" and prompt_version in {
                PUBLIC_SCAFFOLD_VERSION, ITEM_ABI_PROMPT_VERSION, THINKING_EVIDENCE_PROMPT_VERSION, NONTHINKING_EVIDENCE_PROMPT_VERSION,
                PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
            }:
                payload["public_framework"] = SCAFFOLD_FILES
                updates["input_json"] = json_bytes(payload).decode("utf-8")
                for name, content in SCAFFOLD_FILES.items():
                    updates["response_schema"]["$defs"]["_Files"]["properties"][name]["enum"] = [content]
            if base.role == "planner" and prompt_version != LEGACY_PROMPT_VERSION:
                updates["system_prompt"] += _EXACT_REF_INSTRUCTION
            if prompt_version in {
                PROMPT_VERSION, PUBLIC_SCAFFOLD_VERSION, ITEM_ABI_PROMPT_VERSION,
                THINKING_EVIDENCE_PROMPT_VERSION, NONTHINKING_EVIDENCE_PROMPT_VERSION,
                PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
                BOUNDED_PROMPT_VERSION, STATUS_PROMPT_VERSION, ABI_PROMPT_VERSION,
            }:
                updates["system_prompt"] += (
                    _PLATFORM_INSTRUCTION
                    if base.role == "planner"
                    else ""
                    if prompt_version in {
                        PROMPT_VERSION, PUBLIC_SCAFFOLD_VERSION, ITEM_ABI_PROMPT_VERSION,
                        THINKING_EVIDENCE_PROMPT_VERSION, NONTHINKING_EVIDENCE_PROMPT_VERSION,
                        PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
                        BOUNDED_PROMPT_VERSION,
                    }
                    else _GENERATOR_ABI_INSTRUCTION
                )
            if base.role == "generator" and prompt_version == STATUS_PROMPT_VERSION:
                updates["system_prompt"] += _GENERATOR_SHAPE_INSTRUCTION
        elif prompt_version in {
            PROMPT_VERSION, PUBLIC_SCAFFOLD_VERSION, ITEM_ABI_PROMPT_VERSION,
            THINKING_EVIDENCE_PROMPT_VERSION, NONTHINKING_EVIDENCE_PROMPT_VERSION,
            PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
            BOUNDED_PROMPT_VERSION, STATUS_PROMPT_VERSION,
            ABI_PROMPT_VERSION, TESTS_PROMPT_VERSION,
        }:
            prompt_name = (
                "test_author_calculated_compact.md"
                if prompt_version == CALCULATED_TESTS_PROMPT_VERSION
                else "test_author_single_item_compact.md"
                if prompt_version == SINGLE_ITEM_TESTS_PROMPT_VERSION
                else "test_author_feedback_compact.md"
                if prompt_version == PUBLIC_FEEDBACK_PROMPT_VERSION
                else "test_author_contract_compact.md"
                if prompt_version in {
                    PROMPT_VERSION, PUBLIC_SCAFFOLD_VERSION, ITEM_ABI_PROMPT_VERSION,
                    THINKING_EVIDENCE_PROMPT_VERSION, NONTHINKING_EVIDENCE_PROMPT_VERSION,
                    PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
                }
                else "test_author_runtime_compact.md"
                if prompt_version == BOUNDED_PROMPT_VERSION
                else "test_author_compact.md"
            )
            updates["system_prompt"] = (_PROMPT_ROOT / prompt_name).read_text("utf-8")
            updates["response_schema"] = _author_schema(
                base, payload,
                single_item=prompt_version in {SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION},
                calculated=prompt_version == CALCULATED_TESTS_PROMPT_VERSION,
                action_contracts=prompt_version in {
                    PROMPT_VERSION, PUBLIC_SCAFFOLD_VERSION, ITEM_ABI_PROMPT_VERSION,
                    THINKING_EVIDENCE_PROMPT_VERSION, NONTHINKING_EVIDENCE_PROMPT_VERSION,
                    PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
                },
            )
            if prompt_version in {
                PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
            }:
                payload["public_consistency_feedback"] = public_feedback or []
                payload["public_catalog_prices_krw"] = {
                    product["product_id"]: product["price_krw"]
                    for product in payload["catalog"]["products"]
                }
                encoded_payload = json_bytes(payload)
                if len(encoded_payload) > 131072:
                    raise GenerationError("REQUEST_TOO_LARGE")
                updates["input_json"] = encoded_payload.decode("utf-8")
        result = RoleRequest.model_validate(
            base.model_copy(deep=True, update=updates).model_dump(mode="python")
        )
        if len(canonical_bytes(result)) > 131072:
            raise GenerationError("REQUEST_TOO_LARGE")
        return result
    except GenerationError:
        raise
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise GenerationError("COMPACT_PROFILE_MISMATCH") from None


def _compile_planner(
    raw: _PlannerOutput,
    payload: dict[str, Any],
    *,
    exact_refs: bool,
) -> RecoverySpec:
    data = raw.model_dump(mode="json")
    bundle = payload["evidence_bundle"]
    known_ids = {artifact["artifact_id"] for artifact in bundle["artifacts"]}
    declared_items = list(data["fields"].values()) + list(data["features"].values())
    declared_items += [item for item in data["constraints"].values() if item is not None]
    declared_items += data["unknowns"]
    if any(
        ref["artifact_id"] not in known_ids
        for item in declared_items
        for ref in item["evidence_refs"]
    ):
        raise GenerationError("INVALID_SPEC_BINDING")
    if exact_refs:
        global_refs = _global_evidence_candidates(payload)
        generic_items = (
            list(data["features"].values())
            + [item for item in data["constraints"].values() if item is not None]
            + data["unknowns"]
        )
        generic_items += [
            decision
            for name, decision in data["fields"].items()
            if not payload["field_evidence_candidates"][name]
        ]
        if any(ref not in global_refs for item in generic_items for ref in item["evidence_refs"]):
            raise GenerationError("EVIDENCE_QUOTE_MISMATCH")
    for name, decision in data["fields"].items():
        candidates = payload["field_evidence_candidates"][name]
        if candidates and any(ref not in candidates for ref in decision["evidence_refs"]):
            raise GenerationError("FIELD_EVIDENCE_MISMATCH")
        if decision["status"] == "not_evidenced" and (candidates or decision["evidence_refs"]):
            raise GenerationError("FIELD_EVIDENCE_MISMATCH")
        if decision["status"] == "excluded":
            if not decision["evidence_refs"]:
                raise GenerationError("FIELD_EVIDENCE_MISMATCH")
            # Reject only this explicit P0 English contradiction; never correct a model decision.
            affirmative = re.compile(
                r"(?<!\w)" + _FIELD_TERMS[name] + r"\s+is\s+(?:required|optional)\b",
                re.IGNORECASE,
            )
            if any(affirmative.search(ref["quote"]) for ref in decision["evidence_refs"]):
                raise GenerationError("FIELD_REQUIRED_EVIDENCE_MISMATCH")
    features = []
    fields = []
    rules = []
    for name in _FEATURES:
        decision = data["features"][name]
        if not decision["supported"]:
            raise GenerationError("BLOCKING_UNKNOWN")
        features.append({"feature_id": name, "evidence_refs": decision["evidence_refs"]})
    empty_parameters = {
        "min_total_krw": None,
        "max_per_item": None,
        "time_start": None,
        "time_end": None,
    }
    for name, value_type in _FIELD_TYPES.items():
        decision = data["fields"][name]
        if decision["status"] in {"excluded", "not_evidenced"}:
            continue
        required = decision["status"] == "required"
        fields.append(
            {
                "name": name,
                "value_type": value_type,
                "required": required,
                "enum_values": None,
                "max_length": decision["max_length"],
                "evidence_refs": decision["evidence_refs"],
            }
        )
        if required:
            rules.append(
                {
                    "rule_id": f"required_{name}",
                    "kind": "required_field",
                    "target_field": name,
                    "parameters": dict(empty_parameters),
                    "statement": f"Required field: {name}.",
                    "evidence_refs": decision["evidence_refs"],
                }
            )
    for name, decision in data["constraints"].items():
        if decision is None:
            continue
        parameters = dict(empty_parameters)
        if name == "min_total":
            kind, target = "min_total", None
            parameters["min_total_krw"] = decision["value"]
            statement = f"Minimum total: {decision['value']} KRW."
        elif name == "max_quantity":
            kind, target = "max_quantity", None
            parameters["max_per_item"] = decision["value"]
            statement = f"Maximum quantity per item: {decision['value']}."
        else:
            kind, target = "allowed_time_window", "pickup_time"
            parameters.update(time_start=decision["time_start"], time_end=decision["time_end"])
            statement = f"Pickup window: {decision['time_start']} to {decision['time_end']}."
        rules.append(
            {
                "rule_id": kind,
                "kind": kind,
                "target_field": target,
                "parameters": parameters,
                "statement": statement,
                "evidence_refs": decision["evidence_refs"],
            }
        )
    source_ids: dict[str, None] = {}
    for item in features + fields + rules + data["unknowns"]:
        for ref in item["evidence_refs"]:
            if ref["artifact_id"] not in known_ids:
                raise GenerationError("INVALID_SPEC_BINDING")
            source_ids[ref["artifact_id"]] = None
    return parse_role_output(
        json_bytes(
            {
                "schema_version": "1.0",
                "run_id": payload["run_id"],
                "domain": "food_ordering",
                "catalog_version": payload["catalog"]["catalog_version"],
                "evidence_bundle_sha256": bundle["bundle_sha256"],
                "features": features,
                "order_fields": fields,
                "business_rules": rules,
                "source_evidence_ids": list(source_ids),
                "unknowns": data["unknowns"],
            }
        ).decode("utf-8"),
        RecoverySpec,
    )


def _compile_generator(raw: _GeneratorOutput, payload: dict[str, Any]) -> GenerationOutput:
    files = raw.files.model_dump(mode="json", by_alias=True)
    required = {feature["feature_id"] for feature in payload["recovery_spec"]["features"]} | {
        rule["rule_id"] for rule in payload["recovery_spec"]["business_rules"]
    }
    if not set(raw.implemented_requirement_ids + raw.unresolved_requirement_ids).issubset(required):
        raise GenerationError("UNRESOLVED_REQUIREMENTS")
    return parse_role_output(
        json_bytes(
            {
                "schema_version": "1.0",
                "run_id": payload["run_id"],
                "recovery_spec_sha256": payload["recovery_spec_sha256"],
                "files": [{"path": path, "content_utf8": files[path]} for path in GENERATED_PATHS],
                "implemented_requirement_ids": raw.implemented_requirement_ids,
                "unresolved_requirement_ids": raw.unresolved_requirement_ids,
            }
        ).decode("utf-8"),
        GenerationOutput,
    )


def _compile_generator_status(
    raw: _GeneratorStatusOutput, payload: dict[str, Any]
) -> GenerationOutput:
    required = _generator_requirement_ids(payload)
    if set(raw.requirement_status) != set(required):
        raise GenerationError("INVALID_OUTPUT_SCHEMA")
    implemented = [
        requirement
        for requirement in required
        if raw.requirement_status[requirement] == "implemented"
    ]
    unresolved = [
        requirement
        for requirement in required
        if raw.requirement_status[requirement] == "unresolved"
    ]
    if not implemented:
        raise GenerationError("UNRESOLVED_REQUIREMENTS")
    return _compile_generator(
        _GeneratorOutput(
            files=raw.files,
            implemented_requirement_ids=implemented,
            unresolved_requirement_ids=unresolved,
        ),
        payload,
    )


def _author_expected(
    value: ExpectedResponse,
    *,
    status: int,
    error: str | None,
    delta: int,
    empty_fields: bool = False,
) -> dict[str, Any]:
    if (
        value.status != status
        or value.error_code != error
        or value.order_count_delta != delta
        or (empty_fields and value.contains_field_names)
    ):
        raise GenerationError("INVALID_OUTPUT_SCHEMA")
    return value.model_dump(mode="json")


def _compile_author(
    raw: _AuthorOutput, payload: dict[str, Any], *, single_item: bool = False
) -> TestPlan:
    if single_item:
        available = {p["product_id"] for p in payload["catalog"]["products"] if p["available"]}
        for case in [raw.valid_order, *raw.rule_rejections.values()]:
            if (
                len(case.request.items) != 1
                or case.request.items[0].product_id not in available
                or not 1 <= case.request.items[0].quantity <= 99
            ):
                raise GenerationError("INVALID_OUTPUT_SCHEMA")
    rule_ids = _author_rule_ids(payload)
    if set(raw.rule_rejections) != set(rule_ids):
        raise GenerationError("INVALID_OUTPUT_SCHEMA")
    cases: list[dict[str, Any]] = []
    for key, case_id, action, page_id, requirement in (
        ("catalog", "compact_catalog", "catalog_get", None, "catalog_view"),
        ("cart", "compact_cart", "page_get", "index", "cart"),
        ("confirmation", "compact_confirmation", "page_get", "confirmation", "order_confirmation"),
    ):
        value = getattr(raw, key)
        cases.append(
            {
                "case_id": case_id,
                "action": action,
                "page_id": page_id,
                "request": None,
                "requirement_ids": [requirement],
                "expected": _author_expected(value, status=200, error=None, delta=0),
            }
        )
    cases.append(
        {
            "case_id": "compact_valid_order",
            "action": "order_submit",
            "page_id": None,
            "request": raw.valid_order.request.model_dump(mode="json"),
            "requirement_ids": ["order_submit", *rule_ids],
            "expected": _author_expected(raw.valid_order.expected, status=201, error=None, delta=1),
        }
    )
    for index, rule_id in enumerate(rule_ids, 1):
        value = raw.rule_rejections[rule_id]
        cases.append(
            {
                "case_id": f"compact_rule_{index:02d}",
                "action": "order_submit",
                "page_id": None,
                "request": value.request.model_dump(mode="json"),
                "requirement_ids": [rule_id],
                "expected": _author_expected(
                    value.expected,
                    status=422,
                    error="BUSINESS_RULE_VIOLATION",
                    delta=0,
                    empty_fields=True,
                ),
            }
        )
    result = parse_role_output(
        json_bytes(
            {
                "schema_version": "1.0",
                "run_id": payload["run_id"],
                "recovery_spec_sha256": payload["recovery_spec_sha256"],
                "cases": cases,
            }
        ).decode("utf-8"),
        TestPlan,
    )
    spec = parse_role_output(json_bytes(payload["recovery_spec"]).decode("utf-8"), RecoverySpec)
    validate_test_plan(result, spec, payload["recovery_spec_sha256"])
    return result


def _compile_calculated_author(raw: _CalculatedAuthorOutput, payload: dict[str, Any]) -> TestPlan:
    """Copy model b_case values unchanged; public worksheet checks happen separately."""
    return _compile_author(
        _AuthorOutput(
            catalog=raw.catalog, cart=raw.cart, confirmation=raw.confirmation,
            valid_order=raw.valid_order.b_case,
            rule_rejections={key: value.b_case for key, value in raw.rule_rejections.items()},
        ),
        payload, single_item=True,
    )


def _calculation_failures(
    raw: _CalculatedAuthorOutput, payload: dict[str, Any], plan: TestPlan,
    spec: RecoverySpec, catalog: CatalogSnapshot,
) -> set[str]:
    from apps.runner.spec_evaluation import evaluate_test_request

    checks = {"compact_valid_order": raw.valid_order.a_check}
    checks.update({
        f"compact_rule_{index:02d}": raw.rule_rejections[rule_id].a_check
        for index, rule_id in enumerate(_author_rule_ids(payload), 1)
    })
    prices = {product.product_id: product.price_krw for product in catalog.products}
    failed: set[str] = set()
    for case in plan.cases:
        if case.case_id not in checks:
            continue
        assert case.request is not None
        item, check = case.request.items[0], checks[case.case_id]
        actual = evaluate_test_request(case.request, spec, catalog)
        if (
            check.a_product_id != item.product_id or check.b_quantity != item.quantity
            or check.c_unit_price_krw != prices[item.product_id]
            or check.d_total_krw != check.c_unit_price_krw * check.b_quantity
            or check.d_total_krw != actual.total_krw
            or len(check.e_violated_rule_ids) != len(set(check.e_violated_rule_ids))
            or set(check.e_violated_rule_ids) != actual.violated_rules
        ):
            failed.add(case.case_id)
    return failed


def feedback_from_author_output(text: str, request: RoleRequest) -> list[dict[str, Any]]:
    """Diagnose unchanged model-authored cases using only public Spec/catalog facts."""
    if request.prompt_version not in {
        PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
    } or request.role != "test_author":
        raise GenerationError("COMPACT_PROFILE_MISMATCH")
    payload = _payload(request)
    try:
        calculated = (
            parse_role_output(text, _CalculatedAuthorOutput)
            if request.prompt_version == CALCULATED_TESTS_PROMPT_VERSION else None
        )
        plan = (
            _compile_calculated_author(calculated, payload) if calculated is not None else
            _compile_author(parse_role_output(text, _AuthorOutput), payload,
                single_item=request.prompt_version == SINGLE_ITEM_TESTS_PROMPT_VERSION)
        )
        spec = parse_role_output(json_bytes(payload["recovery_spec"]).decode("utf-8"), RecoverySpec)
        catalog = parse_role_output(json_bytes(payload["catalog"]).decode("utf-8"), CatalogSnapshot)
        from .authored_contract import public_author_feedback

        feedback: list[dict[str, Any]] = public_author_feedback(plan, spec, catalog)
        if calculated is not None:
            from apps.runner.spec_evaluation import evaluate_test_request

            failed = _calculation_failures(calculated, payload, plan, spec, catalog)
            reported = {item["case_id"] for item in feedback}
            rule_ids = {rule.rule_id for rule in spec.business_rules}
            for case in plan.cases:
                if case.case_id not in failed or case.case_id in reported:
                    continue
                assert case.request is not None
                actual = evaluate_test_request(case.request, spec, catalog)
                feedback.append({
                    "case_id": case.case_id, "action": case.action,
                    "error_code": "AUTHORED_CALCULATION_INCONSISTENT",
                    "intended_rule_ids": sorted(set(case.requirement_ids) & rule_ids),
                    "observed_total_krw": actual.total_krw,
                    "actual_violated_rule_ids": sorted(actual.violated_rules),
                    "field_errors": sorted(actual.field_errors), "core_error": actual.core_error,
                })
            if len(feedback) > MAX_AUTHORED_CASES_PER_JOB:
                raise GenerationError("AUTHOR_FEEDBACK_CASE_LIMIT")
            if len(json_bytes(feedback)) > 65536:
                raise GenerationError("AUTHOR_FEEDBACK_TOO_LARGE")
        return feedback
    except GenerationError:
        raise
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise GenerationError("INVALID_OUTPUT_SCHEMA") from None


def parse_output[T: BaseModel](text: str, canonical: type[T], request: RoleRequest) -> T:
    """Parse raw output unchanged, then compile only host metadata and fixed structure."""
    if (
        request.prompt_version not in SUPPORTED_PROMPT_VERSIONS
        or _CANONICAL.get(request.role) is not canonical
    ):
        raise GenerationError("COMPACT_PROFILE_MISMATCH")
    payload = _payload(request)
    if request.role == "test_author" and request.prompt_version not in {
        PROMPT_VERSION,
        PUBLIC_SCAFFOLD_VERSION,
        ITEM_ABI_PROMPT_VERSION,
        THINKING_EVIDENCE_PROMPT_VERSION, NONTHINKING_EVIDENCE_PROMPT_VERSION,
        PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
        BOUNDED_PROMPT_VERSION,
        STATUS_PROMPT_VERSION,
        ABI_PROMPT_VERSION,
        TESTS_PROMPT_VERSION,
    }:
        return parse_role_output(text, canonical)
    try:
        result: BaseModel
        if request.role == "planner":
            result = _compile_planner(
                parse_role_output(text, _PlannerOutput),
                payload,
                exact_refs=request.prompt_version != LEGACY_PROMPT_VERSION,
            )
        elif request.role == "test_author":
            calculated = (
                parse_role_output(text, _CalculatedAuthorOutput)
                if request.prompt_version == CALCULATED_TESTS_PROMPT_VERSION else None
            )
            result = (
                _compile_calculated_author(calculated, payload) if calculated is not None else
                _compile_author(parse_role_output(text, _AuthorOutput), payload,
                    single_item=request.prompt_version == SINGLE_ITEM_TESTS_PROMPT_VERSION)
            )
            if request.prompt_version in {
                PROMPT_VERSION, PUBLIC_SCAFFOLD_VERSION, ITEM_ABI_PROMPT_VERSION,
                THINKING_EVIDENCE_PROMPT_VERSION, NONTHINKING_EVIDENCE_PROMPT_VERSION,
                PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
            }:
                from .authored_contract import validate_authored_contract

                spec = parse_role_output(
                    json_bytes(payload["recovery_spec"]).decode("utf-8"), RecoverySpec
                )
                catalog = parse_role_output(
                    json_bytes(payload["catalog"]).decode("utf-8"), CatalogSnapshot
                )
                if calculated is not None and _calculation_failures(calculated, payload, result, spec, catalog):
                    raise GenerationError("AUTHORED_CONTRACT_INCONSISTENT")
                validate_authored_contract(result, spec, catalog)
        elif request.prompt_version in _STATUS_PROMPT_VERSIONS:
            result = _compile_generator_status(
                parse_role_output(text, _GeneratorStatusOutput), payload
            )
            if request.prompt_version in {
                PUBLIC_SCAFFOLD_VERSION, ITEM_ABI_PROMPT_VERSION, THINKING_EVIDENCE_PROMPT_VERSION, NONTHINKING_EVIDENCE_PROMPT_VERSION,
                PUBLIC_FEEDBACK_PROMPT_VERSION, SINGLE_ITEM_TESTS_PROMPT_VERSION, CALCULATED_TESTS_PROMPT_VERSION,
            } and any(
                source.content_utf8 != SCAFFOLD_FILES[source.path]
                for source in result.files if source.path in SCAFFOLD_FILES
            ):
                raise GenerationError("GENERATED_FRAMEWORK_MISMATCH")
        else:
            result = _compile_generator(parse_role_output(text, _GeneratorOutput), payload)
        return cast(T, result)
    except GenerationError:
        raise
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise GenerationError("INVALID_OUTPUT_SCHEMA") from None
