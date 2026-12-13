"""Hand-authored FAKE source policy tests; never execute or render candidates."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from jinja2 import Environment

from packages.contracts.models import GENERATED_PATHS, RecoverySpec
from packages.security import (
    CSP,
    REQUIRED_CHECK_IDS,
    SecurityError,
    check_python_source,
    policy,
    policy_sha256,
    sanitize_html,
    scan_candidate,
    validate_template_source,
)
from packages.security.html_policy import check_css_source

pytestmark = pytest.mark.phase5


@pytest.fixture
def spec() -> RecoverySpec:
    ref = {"artifact_id": str(uuid4()), "locator": "lines:1-1", "quote": "FAKE synthetic field"}
    empty = {"min_total_krw": None, "max_per_item": None, "time_start": None, "time_end": None}
    return RecoverySpec.model_validate_json(json.dumps({
        "schema_version": "1.0", "run_id": str(uuid4()), "domain": "food_ordering",
        "catalog_version": "fake_security_v1", "evidence_bundle_sha256": "a" * 64,
        "features": [{"feature_id": name, "evidence_refs": [ref]} for name in (
            "catalog_view", "cart", "order_submit", "order_confirmation",
        )],
        "order_fields": [{"name": "pickup_time", "value_type": "local_time", "required": True,
                          "enum_values": None, "max_length": None, "evidence_refs": [ref]}],
        "business_rules": [{"rule_id": "required_pickup_time", "kind": "required_field",
                            "target_field": "pickup_time", "parameters": empty,
                            "statement": "FAKE synthetic requirement", "evidence_refs": [ref]}],
        "source_evidence_ids": [ref["artifact_id"]], "unknowns": [],
    }))


@pytest.fixture
def files(spec: RecoverySpec) -> dict[str, bytes]:
    values = {
        "generated/routes.py": (
            "# Hand-authored FAKE fixture, not inference or behavior evidence.\n"
            "def handle(request):\n"
            "    return {'template_id': request.get('page_id', 'index'), 'context': {'title': 'FAKE'}}\n"
            "def fixture_tripwire():\n"
            "    raise ValueError('FAKE_SOURCE_MUST_NOT_EXECUTE')\n"
        ),
        "generated/validation.py": (
            "# Hand-authored FAKE declaration only.\n"
            "def validate_order(order, catalog):\n"
            "    errors = []\n"
            "    for item in order.get('items', []):\n"
            "        if item.get('quantity', 0) < 1:\n"
            "            errors.append({'field': 'items', 'code': 'INVALID_QUANTITY'})\n"
            "    return {'accepted': not errors, 'errors': errors}\n"
        ),
        "generated/mapping.json": json.dumps({
            "schema_version": "1.0", "fields": ["pickup_time"], "required_fields": ["pickup_time"],
            "rule_ids": [rule.rule_id for rule in spec.business_rules],
            "pages": {"index": "index", "checkout": "checkout", "confirmation": "confirmation"},
        }),
        "generated/templates/index.html": '<p>{{ title|e }}</p><link rel="stylesheet" href="/static/generated.css">',
        "generated/templates/checkout.html": (
            '<form action="/checkout" method="POST"><input name="pickup_time" type="time" required>'
            '{% for product in products %}<input name="quantity__{{ product.product_id }}" type="number">'
            '{% endfor %}<button type="submit">FAKE</button></form>'
        ),
        "generated/templates/confirmation.html": "<p>FAKE generic acknowledgement</p>",
        "generated/static/generated.css": "/* FAKE source */ body { color: black; margin: 0; }",
    }
    assert set(values) == set(GENERATED_PATHS)
    return {name: value.encode("utf-8") for name, value in values.items()}


def test_complete_fixed_checks_accept_source_policy_without_executing_or_rendering(
    spec: RecoverySpec, files: dict[str, bytes], monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("Host must not render a generated template")

    monkeypatch.setattr(Environment, "from_string", forbidden)
    before = dict(files)
    checks = scan_candidate(files, spec)
    assert len(checks) == len(REQUIRED_CHECK_IDS) == 10
    assert {check.check_id for check in checks} == REQUIRED_CHECK_IDS
    assert all(check.status == "pass" for check in checks)
    assert files == before
    assert b"FAKE_SOURCE_MUST_NOT_EXECUTE" in files["generated/routes.py"]


@pytest.mark.parametrize("mutation", ["missing", "extra", "case", "escape", "empty", "nul", "encoding", "large"])
def test_path_and_byte_failures_keep_every_required_check(
    spec: RecoverySpec, files: dict[str, bytes], mutation: str,
) -> None:
    if mutation == "missing":
        files.pop("generated/routes.py")
    elif mutation == "extra":
        files["generated/extra.py"] = b"pass"
    elif mutation == "case":
        files["generated/Routes.py"] = files.pop("generated/routes.py")
    elif mutation == "escape":
        files["../escape.py"] = files.pop("generated/routes.py")
    else:
        files["generated/routes.py"] = {
            "empty": b"", "nul": b"\x00", "encoding": b"\xff", "large": b"a" * 65537,
        }[mutation]
    checks = scan_candidate(files, spec)
    assert {check.check_id for check in checks} == REQUIRED_CHECK_IDS
    assert any(check.status != "pass" for check in checks)


@pytest.mark.parametrize("mapping", [
    '{"schema_version":"1.0","schema_version":"1.0"}',
    '{"fields":NaN}',
    '{"index":"index.html"}',
])
def test_mapping_is_strict_and_never_inferred(
    spec: RecoverySpec, files: dict[str, bytes], mapping: str,
) -> None:
    files["generated/mapping.json"] = mapping.encode()
    checks = {check.check_id: check for check in scan_candidate(files, spec)}
    assert checks["mapping"].status == "fail"


def test_mapping_fields_and_rules_must_match_spec(spec: RecoverySpec, files: dict[str, bytes]) -> None:
    mapping = json.loads(files["generated/mapping.json"])
    mapping["fields"] = ["pickup_time", "table_number"]
    files["generated/mapping.json"] = json.dumps(mapping).encode()
    assert next(c for c in scan_candidate(files, spec) if c.check_id == "mapping").status == "fail"


def test_safe_python_imports_helpers_comprehensions_and_time_calls() -> None:
    check_python_source(
        "from datetime import datetime\nfrom typing import Any\n"
        "def handle(request: dict[str, Any]) -> dict:\n"
        "    stamp = datetime.strptime('12:30', '%H:%M').time()\n"
        "    names = [item.get('name') for item in request.get('items', [])]\n"
        "    return {'template_id': 'index', 'context': {'fields': names}}\n", "routes",
    )


@pytest.mark.parametrize("source", [
    "def handle(other):\n    return {}\n",
    "def handle(request, extra=None):\n    return {}\n",
    "async def handle(request):\n    return {}\n",
    "def handle(request, **kwargs):\n    return {}\n",
])
def test_exact_entrypoint_signature(source: str) -> None:
    with pytest.raises(SecurityError):
        check_python_source(source, "routes")


def test_rendered_html_is_unchanged_when_allowed_and_form_names_are_exact() -> None:
    html = '<form action="/checkout" method="POST"><input name="pickup_time" type="time" required><button type="submit">Go</button></form>'
    assert sanitize_html(html, form_field_names={"pickup_time"}) == html
    with pytest.raises(SecurityError, match="HTML_FORM_NAME_FORBIDDEN"):
        sanitize_html(html, form_field_names=set())
    assert "script-src 'none'" in CSP and "form-action 'self'" in CSP
    escaped = "<p>&lt;script&gt; &amp; text</p>"
    assert sanitize_html(escaped, form_field_names=set()) == escaped


def test_jinja_parse_only_accepts_json_dot_lookup_and_loop_metadata() -> None:
    validate_template_source("{% for product in products %}{{ loop.index }} {{ product.name|e }}{% endfor %}")


def test_css_positive_subset() -> None:
    check_css_source("body, .card { color: black; padding: 1rem; display: flex; }")


def test_policy_hash_binds_definitions_and_all_implementation_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    first = policy_sha256()
    assert len(first) == 64 and int(first, 16) >= 0
    assert first == policy_sha256()
    original = Path.read_bytes

    def changed(path: Path) -> bytes:
        raw = original(path)
        return raw + b"\n# synthetic policy mutation\n" if path.name == "html_policy.py" else raw

    monkeypatch.setattr(Path, "read_bytes", changed)
    assert policy_sha256() != first
    monkeypatch.undo()
    monkeypatch.setattr(policy, "ALLOWED_BUILTINS", policy.ALLOWED_BUILTINS | {"synthetic_new_builtin"})
    assert policy_sha256() != first
    assert hashlib.sha256(b"not the policy").hexdigest() != first


def test_malformed_api_input_is_an_explicit_failure(spec: RecoverySpec) -> None:
    with pytest.raises(SecurityError, match="INVALID_SECURITY_INPUT"):
        scan_candidate({"generated/routes.py": "not bytes"}, spec)  # type: ignore[dict-item]


def test_scanner_internal_failure_is_complete_error_not_silent_pass(
    spec: RecoverySpec, files: dict[str, bytes], monkeypatch: pytest.MonkeyPatch,
) -> None:
    from packages.security import scanner

    def broken(_source: str) -> None:
        raise RuntimeError("synthetic_secret_must_not_appear")

    monkeypatch.setattr(scanner, "check_template_html", broken)
    checks = scan_candidate(files, spec)
    selected = [c for c in checks if c.check_id.startswith("template_")]
    assert len(selected) == 3 and all(c.status == "error" for c in selected)
    assert {c.check_id for c in checks} == REQUIRED_CHECK_IDS
    assert all(c.reason == "SCANNER_INTERNAL_ERROR" for c in selected)
    assert "synthetic_secret" not in json.dumps([c.model_dump(mode="json") for c in checks])


def test_secret_pattern_is_reported_without_echoing_value(spec: RecoverySpec, files: dict[str, bytes]) -> None:
    sentinel = "sk-" + "synthetic" * 4
    files["generated/static/generated.css"] = ("/* " + sentinel + " */ p { color: black; }").encode()
    checks = scan_candidate(files, spec)
    assert next(c for c in checks if c.check_id == "secrets").status == "fail"
    assert sentinel not in json.dumps([c.model_dump(mode="json") for c in checks])


def test_control_bytes_are_not_accepted_as_utf8_text(spec: RecoverySpec, files: dict[str, bytes]) -> None:
    files["generated/templates/index.html"] = b"\x01<p>fake</p>"
    checks = {c.check_id: c for c in scan_candidate(files, spec)}
    assert checks["file_bytes"].status == "fail"
    assert checks["template_index"].status == "fail"


def test_explicit_utf8_cookie_is_safe_for_string_based_parsing() -> None:
    check_python_source("# coding: utf-8\ndef handle(request):\n    return {}\n", "routes")
