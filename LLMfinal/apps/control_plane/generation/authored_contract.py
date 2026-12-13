"""P16 fail-fast consistency check against public Spec and catalog only.

This never reads candidate source, private human oracles or execution results.
It rejects the unchanged model-authored plan; it does not generate test inputs,
repair assertions, or pick product/quantity values for the model.
"""

from __future__ import annotations

import json
from typing import cast

from pydantic import JsonValue

from apps.runner.spec_evaluation import check_authored_case, evaluate_test_request
from packages.contracts.models import CatalogSnapshot, RecoverySpec, TestPlan

from .types import GenerationError

MAX_FEEDBACK_CASES = 8
MAX_FEEDBACK_BYTES = 65536


def validate_authored_contract(
    plan: TestPlan, spec: RecoverySpec, catalog: CatalogSnapshot
) -> None:
    if any(check_authored_case(case, spec, catalog) is not None for case in plan.cases):
        # Retry feedback is a general category, never a private oracle answer.
        raise GenerationError("AUTHORED_CONTRACT_INCONSISTENT")


def public_author_feedback(
    plan: TestPlan, spec: RecoverySpec, catalog: CatalogSnapshot
) -> list[dict[str, JsonValue]]:
    """Report facts about the author's own requests under the supplied Spec.

    No request, assertion, product, quantity or corrected payload is chosen or
    returned. These facts do not establish that the model-inferred Spec matches
    the original service; independent private oracles remain outside this input.
    Non-submit actions have no order evaluation in the closed TestPlan facade.
    """
    if len(plan.cases) > MAX_FEEDBACK_CASES:
        raise GenerationError("AUTHOR_FEEDBACK_CASE_LIMIT")
    rule_ids = {rule.rule_id for rule in spec.business_rules}
    feedback: list[dict[str, JsonValue]] = []
    for case in plan.cases:
        error = check_authored_case(case, spec, catalog)
        if error is None:
            continue
        evaluation = (
            evaluate_test_request(case.request, spec, catalog)
            if case.action == "order_submit" and case.request is not None
            else None
        )
        fields = sorted(evaluation.field_errors) if evaluation is not None else []
        if len(fields) > 3:
            raise GenerationError("AUTHOR_FEEDBACK_FIELD_LIMIT")
        entry: dict[str, JsonValue] = {
            "case_id": case.case_id,
            "action": case.action,
            "error_code": error,
            "intended_rule_ids": cast(JsonValue, sorted(set(case.requirement_ids) & rule_ids)),
            "observed_total_krw": evaluation.total_krw if evaluation is not None else None,
            "actual_violated_rule_ids": cast(JsonValue, sorted(evaluation.violated_rules) if evaluation is not None else []),
            "field_errors": cast(JsonValue, fields),
            "core_error": evaluation.core_error if evaluation is not None else None,
        }
        feedback.append(entry)
    if len(json.dumps(feedback, ensure_ascii=False, allow_nan=False).encode("utf-8")) > MAX_FEEDBACK_BYTES:
        raise GenerationError("AUTHOR_FEEDBACK_TOO_LARGE")
    return feedback
