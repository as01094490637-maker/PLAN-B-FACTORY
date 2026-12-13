"""Construct three separate, bounded, stateless requests from explicit inputs only."""

from __future__ import annotations

import re
from copy import deepcopy
from pathlib import Path
from typing import Any, get_args

from pydantic import BaseModel

from apps.generated_runtime.contracts import GeneratedMapping, RouteResult
from packages.contracts.common import canonical_bytes, contract_digest
from packages.contracts.models import (
    GENERATED_PATHS,
    DynamicFieldName,
    EvidenceRef,
    GenerationOutput,
    OrderResponse,
    RecoverySpec,
    TestPlan,
)

from .types import (
    MAX_AUTHORED_CASES_PER_JOB,
    OUTPUT_LIMITS,
    GenerationError,
    Role,
    RoleRequest,
    json_bytes,
)
from .validation import _FIELD_TERMS, FrozenContext

PROMPT_VERSION = "phase4-v9-grounded-refs"
PROMPT_ROOT = Path(__file__).resolve().parents[3] / "prompts" / "phase4"
RESPONSE_TYPES: dict[Role, type[BaseModel]] = {
    "planner": RecoverySpec,
    "test_author": TestPlan,
    "generator": GenerationOutput,
}
PUBLIC_RUNTIME = {
    "version": "1.0",
    "allowed_files": list(GENERATED_PATHS),
    "functions": {
        "routes.handle": "(request: dict) -> {template_id, context}",
        "validation.validate_order": "(order: dict, catalog: dict) -> {accepted, errors:[{field,code}]}",
    },
    "page_ids": ["index", "checkout", "confirmation"],
    "imports": ["typing", "datetime", "decimal", "json"],
    "max_file_bytes": 65536,
    "max_candidate_bytes": 262144,
    "persistence": "trusted host only; no generated persistence",
    "rendering": "trusted entrypoint renders template_id in isolated worker only",
    "request": {
        "schema_version": "1.0",
        "operation": "render_page or validate_order",
        "page_id": "index, checkout, confirmation, or null",
        "method": "GET or POST",
        "order": "CanonicalOrderRequest JSON or null: schema_version,catalog_version,items[{product_id,quantity}],customer_alias,fields{pickup_time,table_number,allergy_memo}",
        "catalog": "CatalogSnapshot JSON: catalog_version,captured_at,currency,products[{product_id,name,price_krw,available}],sha256",
        "identity": "request_id,candidate_id,spec_sha256 are supplied by host; do not generate or change them",
    },
    "routes_result_schema": RouteResult.model_json_schema(),
    "mapping_schema": GeneratedMapping.model_json_schema(),
    "rendering_calls": "routes.handle receives the complete WorkerRequest as a plain dict; dispatch on request['page_id'] and use request['catalog']",
    "render_page_order": "order is null for every render_page, including confirmation; never require order_ref or a receipt in worker input",
    "confirmation": "generate a generic acknowledgement template; the planned trusted gateway receipt display adds real receipt data outside generated HTML after commit and owns all receipt identity",
    "validation_calls": "validation.validate_order receives request['order'] and request['catalog']; return only accepted(bool) and errors(list of field/code)",
    "form_contract": {
        "action": "/checkout",
        "method": "POST",
        "quantity_name": "quantity__<product_id>",
        "customer_alias": "customer_alias",
        "dynamic_names": ["pickup_time", "table_number", "allergy_memo"],
        "identity": "trusted gateway owns idempotency/catalog fields, IDs and persistence",
    },
}
PUBLIC_DSL = {
    "version": "1.0",
    "actions": ["catalog_get", "page_get", "order_submit", "order_get"],
    "page_ids": ["index", "checkout", "confirmation"],
    "max_cases": MAX_AUTHORED_CASES_PER_JOB,
    "coverage": {
        "positive": "every feature_id and business rule_id",
        "negative": "every business rule_id; no fictional negative catalog case is required",
        "fixed_harness": "core malformed-input and security failure cases are separate Phase5 host-authored checks",
    },
    "assertions": ["status", "error_code", "contains_field_names", "order_count_delta"],
    "isolation": "clean empty order fixture per case; key_label names a key only within that case; no cross-case state or automatic preseed",
    "rejection": "every fields key is present; disabled or unused fields are null; represent required-field absence by null; invalid quantities/empty items/invalid alias use TestRequest",
    "limits": "single action per case; no successful order_get or idempotency replay setup; malformed time/table values outside the DTO need fixed host-authored tests, not invented DSL fields",
    "http_contract": {
        "response_fields": {
            "catalog_200_product_fields": ["product_id", "name", "price_krw", "available"],
            "page_200_form_fields": "quantity plus enabled dynamic field names; product_id is not a form input name",
            "confirmation_200_form_fields": [],
            "order_submit_201_fields": list(OrderResponse.model_fields),
            "error_contains_field_names": [],
        },
        "catalog_get": "always 200 CatalogSnapshot, error_code null, order_count_delta 0; no negative catalog case",
        "page_get": "known index/checkout/confirmation pages return 200 with error_code null; unknown page returns 404; order_count_delta 0; confirmation has no existing receipt or order_ref in this empty fixture",
        "order_submit": "201 for a new valid order with error_code null and order_count_delta 1; invalid order returns 422 and delta 0",
        "order_get": "always 404 ORDER_NOT_FOUND and order_count_delta 0 in this empty single-action fixture; no implicit order setup",
        "invalid_request": "422 INVALID_REQUEST for malformed item quantity, alias or core request shape",
        "invalid_product": "422 PRODUCT_UNAVAILABLE for an unknown or unavailable product_id; catalog_version is host-supplied and cannot be altered in this DSL",
        "business_rejection": "422 BUSINESS_RULE_VIOLATION for any generated dynamic field/rule rejection, order_count_delta 0",
        "persistence": "trusted fixture host owns orders, keys and count; generated code has no database",
        "contains_field_names": "catalog/order actions inspect JSON field names; page_get inspects rendered form input names, including dynamic names and quantity__<product_id> normalized to quantity; expected assertions never preseed order or receipt data",
    },
}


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


def _nonnull_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Retain the original nonnull type, bounds and enum when narrowing a nullable field."""
    alternatives = [item for item in schema["anyOf"] if item.get("type") != "null"]
    assert len(alternatives) == 1
    return deepcopy(alternatives[0])


def _field_evidence_candidates(context: FrozenContext) -> dict[str, list[dict[str, str]]]:
    """Retrieve exact alias-matching lines without deciding whether they enable a field."""
    candidates: dict[str, list[dict[str, str]]] = {name: [] for name in _FIELD_TERMS}
    anchors = {
        name: re.compile(r"(?<!\w)" + term + r"(?!\w)", re.IGNORECASE)
        for name, term in _FIELD_TERMS.items()
    }
    max_quote_length = EvidenceRef.model_json_schema()["properties"]["quote"]["maxLength"]
    for artifact in context.bundle.artifacts:
        if artifact.media_type == "image/png":
            continue
        for number, line in enumerate(context.content[artifact.relative_path].splitlines(), 1):
            for name, anchor in anchors.items():
                if anchor.search(line) is None:
                    continue
                if len(line) > max_quote_length:
                    raise GenerationError("FIELD_EVIDENCE_CANDIDATE_TOO_LONG")
                if len(candidates[name]) < 10:
                    candidates[name].append(
                        {
                            "artifact_id": str(artifact.artifact_id),
                            "locator": f"lines:{number}-{number}",
                            "quote": line,
                        }
                    )
    return candidates


def _bind_candidate_refs(
    properties: dict[str, Any],
    ref_schema: dict[str, Any],
    candidates: list[dict[str, str]],
) -> None:
    if not candidates:
        return
    variants = []
    for candidate in candidates:
        variant = deepcopy(ref_schema)
        for name, value in candidate.items():
            variant["properties"][name]["enum"] = [value]
        variants.append(variant)
    properties["evidence_refs"]["items"] = {"anyOf": variants}


def _typed_planner_schema(
    schema: dict[str, Any],
    candidates: dict[str, list[dict[str, str]]],
) -> None:
    """Expose existing contract relations to the decoder without selecting any requirements."""
    definitions = schema["$defs"]
    rule_schema = definitions["BusinessRule"]
    parameter_schema = definitions["RuleParams"]
    rule_variants = []
    for kind, active_parameters in (
        ("required_field", ()),
        ("min_total", ("min_total_krw",)),
        ("max_quantity", ("max_per_item",)),
        ("allowed_time_window", ("time_start", "time_end")),
    ):
        variant = deepcopy(rule_schema)
        properties = variant["properties"]
        properties["kind"]["enum"] = [kind]
        if kind == "required_field":
            properties["target_field"] = _nonnull_schema(properties["target_field"])
        elif kind == "allowed_time_window":
            properties["target_field"] = {"type": "string", "enum": ["pickup_time"]}
        else:
            properties["target_field"] = {"type": "null"}
        parameters = deepcopy(parameter_schema)
        parameters["properties"] = {
            name: _nonnull_schema(value) if name in active_parameters else {"type": "null"}
            for name, value in parameters["properties"].items()
        }
        properties["parameters"] = parameters
        if kind == "required_field":
            for name in _FIELD_TERMS:
                targeted = deepcopy(variant)
                targeted["properties"]["target_field"]["enum"] = [name]
                _bind_candidate_refs(
                    targeted["properties"],
                    definitions["EvidenceRef"],
                    candidates[name],
                )
                rule_variants.append(targeted)
        else:
            rule_variants.append(variant)
    definitions["BusinessRule"] = {"anyOf": rule_variants}

    field_schema = definitions["OrderField"]
    field_variants = []
    for name, value_type in (
        ("pickup_time", "local_time"),
        ("table_number", "integer"),
        ("allergy_memo", "string"),
    ):
        variant = deepcopy(field_schema)
        properties = variant["properties"]
        properties["name"]["enum"] = [name]
        properties["value_type"]["enum"] = [value_type]
        properties["enum_values"] = {"type": "null"}
        if value_type != "string":
            properties["max_length"] = {"type": "null"}
        _bind_candidate_refs(properties, definitions["EvidenceRef"], candidates[name])
        field_variants.append(variant)
    definitions["OrderField"] = {"anyOf": field_variants}
    schema["properties"]["features"].update(minItems=4, maxItems=4)


def _typed_test_author_schema(schema: dict[str, Any]) -> None:
    """Expose the existing action-dependent nullability contract to the decoder."""
    case_schema = schema["$defs"]["TestCase"]
    variants = []
    for action in ("catalog_get", "page_get", "order_submit", "order_get"):
        variant = deepcopy(case_schema)
        properties = variant["properties"]
        properties["action"]["enum"] = [action]
        properties["page_id"] = (
            _nonnull_schema(properties["page_id"]) if action == "page_get" else {"type": "null"}
        )
        properties["request"] = (
            _nonnull_schema(properties["request"])
            if action in {"order_submit", "order_get"}
            else {"type": "null"}
        )
        variants.append(variant)
    schema["$defs"]["TestCase"] = {"anyOf": variants}


def build_request(
    role: Role,
    context: FrozenContext,
    spec: RecoverySpec | None = None,
    feedback_code: str | None = None,
    *,
    model: str,
) -> RoleRequest:
    if role not in RESPONSE_TYPES:
        raise GenerationError("UNKNOWN_ROLE")
    if feedback_code is not None and (
        len(feedback_code) > 80
        or not all(c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789" for c in feedback_code)
    ):
        raise GenerationError("INVALID_FEEDBACK_CODE")
    system = (PROMPT_ROOT / f"{role}.md").read_text("utf-8")
    payload: dict[str, Any] = {
        "run_id": str(context.run_id),
        "catalog": context.catalog.model_dump(mode="json"),
    }
    if role == "planner":
        payload["evidence_bundle"] = context.bundle.model_dump(mode="json")
        candidates = _field_evidence_candidates(context)
        payload["field_evidence_candidates"] = candidates
        evidence = []
        for artifact in context.bundle.artifacts:
            content = context.content[artifact.relative_path]
            entry: dict[str, Any] = {
                "artifact_id": str(artifact.artifact_id),
                "path": artifact.relative_path,
                "content": content,
            }
            if artifact.media_type != "image/png":
                entry["numbered_lines"] = [
                    {"line": number, "text": line}
                    for number, line in enumerate(content.splitlines(), 1)
                ]
            evidence.append(entry)
        payload["untrusted_evidence"] = evidence
        hashes = [context.bundle.bundle_sha256, context.catalog.sha256]
    else:
        if spec is None:
            raise GenerationError("SPEC_REQUIRED")
        payload["recovery_spec"] = spec.model_dump(mode="json")
        payload["recovery_spec_sha256"] = contract_digest(spec)
        hashes = [contract_digest(spec), context.catalog.sha256]
        payload["public_contract"] = PUBLIC_DSL if role == "test_author" else PUBLIC_RUNTIME
        enabled = [field.name for field in spec.order_fields]
        payload["field_policy"] = {
            "enabled": enabled,
            "required": [field.name for field in spec.order_fields if field.required],
            "disabled": [name for name in get_args(DynamicFieldName) if name not in enabled],
        }
        if role == "test_author":
            rules = [rule.rule_id for rule in spec.business_rules]
            payload["coverage_targets"] = {
                "positive": [feature.feature_id for feature in spec.features] + rules,
                "negative": rules,
            }
    payload["feedback_code"] = feedback_code
    schema = _strict_schema(RESPONSE_TYPES[role].model_json_schema())
    # Identity fields are host bindings, not inferred business requirements.
    # Constrain them during decoding as well as validating them afterward.
    schema["properties"]["run_id"]["enum"] = [str(context.run_id)]
    if role == "planner":
        _typed_planner_schema(schema, candidates)
        schema["properties"]["evidence_bundle_sha256"]["enum"] = [context.bundle.bundle_sha256]
        schema["properties"]["catalog_version"]["enum"] = [context.catalog.catalog_version]
        evidence_ids = [str(a.artifact_id) for a in context.bundle.artifacts]
        schema["properties"]["source_evidence_ids"]["items"]["enum"] = evidence_ids
        schema["$defs"]["EvidenceRef"]["properties"]["artifact_id"]["enum"] = evidence_ids
    else:
        assert spec is not None
        schema["properties"]["recovery_spec_sha256"]["enum"] = [contract_digest(spec)]
        requirements = [feature.feature_id for feature in spec.features] + [
            rule.rule_id for rule in spec.business_rules
        ]
        if role == "test_author":
            schema["properties"]["cases"]["maxItems"] = MAX_AUTHORED_CASES_PER_JOB
            for name in get_args(DynamicFieldName):
                if name not in {field.name for field in spec.order_fields}:
                    schema["$defs"]["OrderDynamicFields"]["properties"][name] = {"type": "null"}
            schema["$defs"]["TestCase"]["properties"]["requirement_ids"]["items"]["enum"] = (
                requirements
            )
            _typed_test_author_schema(schema)
        else:
            for field in ("implemented_requirement_ids", "unresolved_requirement_ids"):
                schema["properties"][field]["items"]["enum"] = requirements
    request = RoleRequest(
        run_id=context.run_id,
        role=role,
        model=model,
        prompt_version=PROMPT_VERSION,
        system_prompt=system,
        input_json=json_bytes(payload).decode("utf-8"),
        response_schema=schema,
        input_artifact_hashes=hashes,
        max_output_tokens=OUTPUT_LIMITS[role],
    )
    if len(canonical_bytes(request)) > 131072:
        raise GenerationError("REQUEST_TOO_LARGE")
    return request
