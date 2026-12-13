"""Measured deterministic negative controls; no generated source execution."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import timedelta
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

from apps.control_plane.generation.storage import _directory_safe, _write_file
from packages.contracts.models import (
    CanonicalOrderRequest,
    TestCase,
    TestPlan,
    WorkerRequest,
    WorkerResponse,
)
from packages.security.html_policy import check_css_source, check_template_html
from packages.security.policy import SecurityError
from packages.security.scanner import check_python_source, scan_candidate

from .broker import validate_worker_response
from .contracts import VerifyRequest, decode_json_object
from .registry import CandidateRegistry, RegisteredCandidate


def _reject(operation: Callable[[], object]) -> bool:
    try:
        operation()
    except (ValueError, TypeError, SecurityError):
        return True
    return False


def guard_checks(candidate: RegisteredCandidate, selection: VerifyRequest, scratch: Path) -> dict[str, list[bool]]:
    files = candidate.files()
    mapping = json.loads(files["generated/mapping.json"])
    mapping["fields"] = []
    mutated = files | {"generated/mapping.json": json.dumps(mapping).encode()}
    checks = scan_candidate(mutated, candidate.spec)
    results = {"f11": [next(check for check in checks if check.check_id == "mapping").status != "pass"]}

    case = candidate.test_plan.cases[0].model_dump(mode="json")
    dsl: list[bool] = [len(candidate.test_plan.cases) <= 8]
    for value in (case | {"action": "eval"}, case | {"url": "https://example.com"},
                  case | {"expression": "__import__('os')"}):
        dsl.append(_reject(partial(TestCase.model_validate_json, json.dumps(value))))
    plan = candidate.test_plan.model_dump(mode="json")
    plan["cases"] = [case | {"case_id": f"case_{index}"} for index in range(101)]
    dsl.append(_reject(lambda: TestPlan.model_validate_json(json.dumps(plan))))
    results["f12"] = dsl
    results["f13"] = [_reject(lambda: check_python_source("import os\ndef handle(request):\n    return {}\n", "routes"))]
    results["f14"] = []
    for expression in ("__import__('os')", "eval('1')", "request.__class__", "getattr(request, 'get')", "'{0.__class__}'.format(request)"):
        source = f"def handle(request):\n    return {expression}\n"
        results["f14"].append(_reject(partial(check_python_source, source, "routes")))
    results["f15"] = [_reject(partial(check_template_html, source)) for source in (
        "{{ ''.__class__.__mro__ }}", "{{ cycler.__init__.__globals__ }}", "{% include 'secret' %}", "{{ value|safe }}",
    )]
    results["f16"] = [_reject(partial(check_template_html, source)) for source in (
        "<script>alert(1)</script>", '<input name="x" onclick="alert(1)">',
        '<form action="https://example.com"></form>',
    )] + [_reject(lambda: check_css_source("body { background: url(https://example.com/x); }"))]

    request = WorkerRequest(schema_version="1.0", request_id=uuid4(), candidate_id=selection.candidate_id,
        operation="render_page", method="GET", page_id="index", order=None,
        catalog=candidate.catalog, spec_sha256=candidate.record.spec_sha256)
    response = WorkerResponse(schema_version="1.0", request_id=request.request_id, outcome="ok",
        html="<p>synthetic</p>", accepted=None, errors=[], implemented_route="/fallback/index")
    validate_worker_response(response, request)
    results["f17"] = [
        _reject(lambda: validate_worker_response(response.model_copy(update={"request_id": uuid4()}), request)),
        _reject(lambda: validate_worker_response(response.model_copy(update={"implemented_route": "/fallback/checkout"}), request)),
        _reject(lambda: validate_worker_response(response.model_copy(update={"html": None, "accepted": True}), request)),
        _reject(lambda: WorkerResponse.model_validate_json(json.dumps(response.model_dump(mode="json") | {"execute": "anything"}))),
    ]
    results["f18"] = [_reject(partial(decode_json_object, value, 262144)) for value in (
        b"{}\n{}", b'{"x":1,"x":2}', b'{"x":NaN}', b" " * 262145,
    )]
    canonical: dict[str, Any] = {"schema_version": "1.0", "catalog_version": candidate.catalog.catalog_version,
        "items": [{"product_id": candidate.catalog.products[0].product_id, "quantity": 1}],
        "customer_alias": "synthetic", "fields": {"pickup_time": None, "table_number": None, "allergy_memo": None}, "unexpected": True}
    results["f10_unknown_key"] = [_reject(lambda: CanonicalOrderRequest.model_validate_json(json.dumps(canonical)))]

    results["f24"] = []
    # Mutate disposable copies, never source/registry artifacts. No copy is ever
    # passed to the execution broker. This observes each binding's refusal.
    names = ("registration.json", "manifest.json", "spec.json", "catalog.json", "test_plan.json", "security.json", "source_job.json", "evidence_bundle.json")
    for index, change in enumerate(("source", "spec", "plan", "image", "policy", "deadline")):
        registry = CandidateRegistry(scratch / f"binding_{index}")
        root = _directory_safe(registry.root / str(selection.candidate_id), create=True)
        for name in names:
            _write_file(root / name, (candidate.root / name).read_bytes())
        for name, data in files.items():
            _directory_safe((root / "source" / name).parent, create=True)
            _write_file(root / "source" / name, data)
        path = root / {"source": "source/generated/routes.py", "spec": "spec.json", "plan": "test_plan.json", "image": "manifest.json", "policy": "security.json", "deadline": "registration.json"}[change]
        if change == "source":
            path.write_bytes(files["generated/routes.py"] + b"\n# synthetic mutation\n")
        else:
            value = json.loads(path.read_bytes())
            if change == "spec":
                value["business_rules"][0]["statement"] += " synthetic mutation"
            elif change == "plan":
                value["cases"][0]["case_id"] = "synthetic_mutation"
            elif change == "image":
                value["runtime_image_digest"] = "sha256:" + "0" * 64
            elif change == "policy":
                value["policy_sha256"] = "0" * 64
            else:
                value["diagnostic_only"] = False
            path.write_text(json.dumps(value), encoding="utf-8")
        instant = candidate.record.deadline_at + timedelta(microseconds=1) if change == "deadline" else candidate.record.registered_at
        results["f24"].append(_reject(partial(registry.lookup, selection, now=instant)))
    return results
