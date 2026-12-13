"""One-action empty synthetic fixtures; no database, order commit or host rendering.

Worker execution belongs exclusively to the VERIFY broker. Authored requests and
expectations remain unchanged; fixed/oracle suites do not trust the inferred Spec
as their business oracle. Every returned case has an exclusive durable ledger.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from apps.control_plane.generation.storage import _directory_safe, _write_file
from packages.contracts.common import canonical_bytes, contract_digest
from packages.contracts.models import CanonicalOrderRequest, OrderField, TestCase, WorkerRequest
from packages.contracts.ordering import OrderValidationError, price_order

from .broker import DockerBroker, WorkerExecution, validate_worker_response
from .contracts import MAX_WORKER_STDERR_BYTES, MAX_WORKER_STDOUT_BYTES, RunnerError, VerifyRequest
from .evaluation_types import CaseResult
from .registry import RegisteredCandidate
from .spec_evaluation import check_authored_case

_SCOPE = "empty_synthetic_no_database"
_PAGES = frozenset({"index", "checkout", "confirmation"})
_ORDER_FIELDS = frozenset({"order_ref", "idempotency_key", "request_digest", "total_amount_krw", "status", "replayed"})


def _code(value: object, default: str = "HARNESS_WORKER_ERROR") -> str:
    return value if isinstance(value, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", value) else default


@dataclass
class _CheckoutForm:
    target_ok: bool
    names: set[str] = field(default_factory=set)
    submit: bool = False
    closed: bool = False


class _FormNames(HTMLParser):
    """Inspect already-rendered bytes as text; never execute HTML or templates."""

    def __init__(self, products: set[str]) -> None:
        super().__init__(convert_charrefs=True)
        self.products = products
        self.names: set[str] = set()
        self.form_depth = 0
        self.disabled_depth = 0
        self.enabled_names: set[str] = set()
        self.submit_control = False
        self.post_checkout_form = False
        self._forms: list[_CheckoutForm] = []
        self._current_form: _CheckoutForm | None = None
        self._fieldsets: list[bool] = []
        self._nested_form = False

    def usable_checkout(self, required_names: set[str]) -> bool:
        return not self._nested_form and not self._fieldsets and any(
            form.target_ok and form.closed and form.submit and required_names <= form.names
            for form in self._forms
        )

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "form":
            self.form_depth += 1
            target_ok = attributes.get("action") == "/checkout" and (attributes.get("method") or "").upper() == "POST"
            self.post_checkout_form |= target_ok
            if self._current_form is not None:
                self._nested_form = True
            else:
                self._current_form = _CheckoutForm(target_ok=target_ok)
                self._forms.append(self._current_form)
        if tag == "fieldset":
            disabled = "disabled" in attributes
            self._fieldsets.append(disabled)
            self.disabled_depth += int(disabled)
        if self.form_depth and not self.disabled_depth and "disabled" not in attributes:
            if tag == "button" and (attributes.get("type") or "submit").lower() == "submit" or tag == "input" and attributes.get("type") == "submit":
                self.submit_control = True
                if self._current_form is not None:
                    self._current_form.submit = True
            if tag in {"input", "select", "textarea"} and attributes.get("name"):
                self.enabled_names.add(str(attributes["name"]))
                if self._current_form is not None:
                    self._current_form.names.add(str(attributes["name"]))
        if tag not in {"input", "select", "textarea"}:
            return
        name = dict(attrs).get("name")
        if not isinstance(name, str) or len(name) > 100:
            return
        if name.startswith("quantity__") and name.removeprefix("quantity__") in self.products:
            self.names.add("quantity")
        else:
            self.names.add(name)

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self.form_depth = max(0, self.form_depth - 1)
            if self.form_depth == 0 and self._current_form is not None:
                self._current_form.closed = True
                self._current_form = None
        if tag == "fieldset":
            if self._fieldsets:
                self.disabled_depth -= int(self._fieldsets.pop())


def _inspect(info: dict[str, Any] | None) -> dict[str, Any] | None:
    if info is None:
        return None
    raw = json.dumps(info, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(raw) > MAX_WORKER_STDOUT_BYTES:
        raise RunnerError("HARNESS_INSPECT_SIZE_INVALID")
    state, host, config = info.get("State") or {}, info.get("HostConfig") or {}, info.get("Config") or {}
    return {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "id": str(info.get("Id", ""))[:64], "image": str(info.get("Image", ""))[:80],
        "running": state.get("Running") if type(state.get("Running")) is bool else None,
        "exit_code": state.get("ExitCode") if type(state.get("ExitCode")) is int else None,
        "oom_killed": state.get("OOMKilled") if type(state.get("OOMKilled")) is bool else None,
        "network_mode": str(host.get("NetworkMode", ""))[:32],
        "readonly_rootfs": host.get("ReadonlyRootfs") if type(host.get("ReadonlyRootfs")) is bool else None,
        "user": str(config.get("User", ""))[:32],
    }


def _worker_evidence(result: WorkerExecution) -> dict[str, Any]:
    command = result.command
    if command is not None and (
        len(command.stdout) > MAX_WORKER_STDOUT_BYTES or len(command.stderr) > MAX_WORKER_STDERR_BYTES
    ):
        raise RunnerError("HARNESS_WORKER_OUTPUT_LIMIT")
    return {
        "container_id": result.container_id, "duration_ms": result.duration_ms,
        "failure_stage": result.failure_stage,
        "container_name": result.container_name, "owner": result.owner,
        "creation_state": result.creation_state,
        "create": None if result.create_command is None else {
            "duration_ms": result.create_command.duration_ms, "failure": result.create_command.failure,
            "exit_code": result.create_command.exit_code, "stdout_bytes": len(result.create_command.stdout),
            "stderr_bytes": len(result.create_command.stderr), "stdout_sha256": hashlib.sha256(result.create_command.stdout).hexdigest(),
            "stderr_sha256": hashlib.sha256(result.create_command.stderr).hexdigest(),
        },
        "error_code": _code(result.error_code) if result.error_code else None,
        "cleanup_complete": result.cleanup_complete,
        "inspect_before": _inspect(result.inspect_before), "inspect_after": _inspect(result.inspect_after),
        "stdout_sha256": hashlib.sha256(command.stdout).hexdigest() if command else None,
        "stderr_sha256": hashlib.sha256(command.stderr).hexdigest() if command else None,
        "stdout_bytes": len(command.stdout) if command else None,
        "stderr_bytes": len(command.stderr) if command else None,
        "exit_code": command.exit_code if command else None,
        "command_failure": _code(command.failure) if command and command.failure else None,
    }


def _canonical(case: TestCase, candidate: RegisteredCandidate) -> tuple[CanonicalOrderRequest | None, str | None]:
    assert case.request is not None
    raw = case.request.model_dump(mode="json", exclude={"key_label"})
    raw.update(schema_version="1.0", catalog_version=candidate.catalog.catalog_version)
    try:
        order = CanonicalOrderRequest.model_validate_json(json.dumps(raw, allow_nan=False))
    except (ValueError, TypeError):
        return None, "INVALID_REQUEST"
    try:
        price_order(order, candidate.catalog)
    except OrderValidationError as error:
        return None, "PRODUCT_UNAVAILABLE" if error.code == "PRODUCT_UNAVAILABLE" else "INVALID_REQUEST"
    declared: dict[str, OrderField] = {field.name: field for field in candidate.spec.order_fields}
    for name, value in order.fields.model_dump(mode="python").items():
        if value is None:
            continue  # Required/null is generated business behavior, never a host decision.
        field = declared.get(name)
        if field is None:
            return None, "INVALID_REQUEST"
        if field.value_type in {"string", "local_time", "enum"} and not isinstance(value, str):
            return None, "INVALID_REQUEST"
        if field.value_type == "integer" and type(value) is not int:
            return None, "INVALID_REQUEST"
        if field.enum_values is not None and value not in field.enum_values:
            return None, "INVALID_REQUEST"
        if field.max_length is not None and isinstance(value, str) and len(value) > field.max_length:
            return None, "INVALID_REQUEST"
    return order, None


def run_cases(
    cases: Sequence[TestCase], candidate: RegisteredCandidate, broker: DockerBroker,
    selection: VerifyRequest, *, suite: Literal["fixed", "authored", "oracle"],
    output: Path, semantic_preflight: bool = True,
) -> list[CaseResult]:
    directory = _directory_safe(output.absolute(), create=True)
    paths = [directory / f"{suite}_{case.case_id}.json" for case in cases]
    if len(set(paths)) != len(paths):
        raise RunnerError("HARNESS_DUPLICATE_CASE_ID")
    if any(path.exists() or path.is_symlink() for path in paths):
        raise RunnerError("CASE_EVIDENCE_ALREADY_EXISTS")
    results: list[CaseResult] = []
    bound = (selection.run_id, selection.job_id, selection.candidate_id, selection.candidate_sha256) == (
        candidate.record.run_id, candidate.record.job_id, candidate.record.candidate_id, candidate.record.candidate_sha256
    )
    for case, path in zip(cases, paths, strict=True):
        started = time.monotonic()
        status: Literal["pass", "fail", "error", "blocked"] = "pass"
        code: str | None = None
        actual: dict[str, Any] | None = None
        evidence: dict[str, Any] = {
            "fixture_scope": _SCOPE, "action": case.action, "case_sha256": contract_digest(case),
            "expected": case.expected.model_dump(mode="json"), "worker": None,
            "binding": {"run_id": str(selection.run_id), "job_id": str(selection.job_id),
                        "candidate_id": str(selection.candidate_id), "candidate_sha256": selection.candidate_sha256},
        }
        try:
            if not bound:
                raise RunnerError("HARNESS_SELECTION_BINDING_INVALID")
            if not candidate.record.diagnostic_only and candidate.record.deadline_at <= datetime.now(UTC):
                raise RunnerError("GENERATION_DEADLINE_EXPIRED")
            semantic_error = check_authored_case(case, candidate.spec, candidate.catalog) if suite == "authored" and semantic_preflight else None
            if semantic_error:
                status, code = "fail", semantic_error
            elif case.action == "catalog_get":
                names = {name for product in candidate.catalog.products for name in product.model_dump(mode="json")}
                actual = {"status": 200, "error_code": None, "field_names": sorted(names), "order_count_delta": 0}
            elif case.action == "order_get":
                actual = {"status": 404, "error_code": "ORDER_NOT_FOUND", "field_names": [], "order_count_delta": 0}
            elif case.action == "page_get" and case.page_id not in _PAGES:
                actual = {"status": 404, "error_code": "NOT_FOUND", "field_names": [], "order_count_delta": 0}
            else:
                order = None
                core_error = None
                if case.action == "order_submit":
                    order, core_error = _canonical(case, candidate)
                if core_error:
                    actual = {"status": 422, "error_code": core_error, "field_names": [], "order_count_delta": 0}
                else:
                    request = WorkerRequest(
                        schema_version="1.0", request_id=uuid4(), candidate_id=selection.candidate_id,
                        operation="render_page" if case.action == "page_get" else "validate_order",
                        method="GET" if case.action == "page_get" else "POST",
                        page_id=case.page_id, order=order, catalog=candidate.catalog,
                        spec_sha256=candidate.record.spec_sha256,
                    )
                    execution = broker.execute(selection, request)
                    evidence["worker"] = _worker_evidence(execution)
                    evidence["worker"]["request_id"] = str(request.request_id)
                    # Persist bounded raw streams/inspect for later independent
                    # report loading; SHA strings alone are not raw evidence.
                    prefix = f"{suite}_{case.case_id}"
                    if execution.command is not None:
                        _write_file(directory / (prefix + ".stdout"), execution.command.stdout)
                        _write_file(directory / (prefix + ".stderr"), execution.command.stderr)
                    for suffix, info in (("before", execution.inspect_before), ("after", execution.inspect_after)):
                        if info is not None:
                            _write_file(directory / (prefix + f".inspect-{suffix}.json"), json.dumps(info, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())
                    if execution.error_code is not None:
                        raise RunnerError(_code(execution.error_code))
                    if not execution.cleanup_complete:
                        raise RunnerError("WORKER_CLEANUP_INCOMPLETE")
                    if execution.response is None or execution.command is None or execution.inspect_before is None or execution.inspect_after is None or execution.container_id is None:
                        raise RunnerError("WORKER_EVIDENCE_INCOMPLETE")
                    if execution.command.failure or execution.command.exit_code != 0:
                        raise RunnerError(_code(execution.command.failure, "WORKER_EXECUTION_FAILED"))
                    response = execution.response
                    validate_worker_response(response, request)
                    if case.action == "page_get":
                        assert response.html is not None
                        parser = _FormNames({product.product_id for product in candidate.catalog.products})
                        parser.feed(response.html)
                        parser.close()
                        if suite == "fixed" and case.case_id in {"f01_index", "f02_checkout"}:
                            required_names = {"customer_alias", *[field.name for field in candidate.spec.order_fields if field.required],
                                *["quantity__" + product.product_id for product in candidate.catalog.products if product.available]}
                            if not parser.usable_checkout(required_names):
                                raise RunnerError("GENERATED_ORDER_FORM_INCOMPLETE")
                        if suite == "fixed" and case.case_id == "f03_confirmation" and parser.names & _ORDER_FIELDS:
                            raise RunnerError("GENERATED_CONFIRMATION_FORGED_RECEIPT")
                        evidence["html_sha256"] = hashlib.sha256(response.html.encode("utf-8")).hexdigest()
                        actual = {"status": 200, "error_code": None, "field_names": sorted(parser.names), "order_count_delta": 0}
                    else:
                        accepted = response.accepted is True
                        actual = {"status": 201 if accepted else 422, "error_code": None if accepted else "BUSINESS_RULE_VIOLATION", "field_names": sorted(_ORDER_FIELDS) if accepted else [], "order_count_delta": 1 if accepted else 0}
            if actual is not None:
                expected = case.expected
                if (actual["status"] != expected.status or actual["error_code"] != expected.error_code
                        or actual["order_count_delta"] != expected.order_count_delta
                        or not set(expected.contains_field_names) <= set(actual["field_names"])):
                    status, code = "fail", "CASE_EXPECTATION_MISMATCH"
        except RunnerError as error:
            code = _code(error.code)
            status = "blocked" if code == "GENERATION_DEADLINE_EXPIRED" else "error"
        except Exception:
            status, code = "error", "HARNESS_CASE_ERROR"
        evidence["actual"] = actual
        result = CaseResult(case_id=case.case_id, suite=suite, status=status, code=code,
                            duration_ms=max(0, int((time.monotonic() - started) * 1000)), evidence=evidence)
        try:
            _write_file(path, canonical_bytes(result))
        except Exception:
            raise RunnerError("CASE_EVIDENCE_WRITE_FAILED") from None
        results.append(result)
    return results
