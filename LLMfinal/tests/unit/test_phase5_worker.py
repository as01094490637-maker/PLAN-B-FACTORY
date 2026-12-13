"""Trusted worker helpers only: never execute or render generated content on the host."""

from __future__ import annotations

import ast
import hashlib
import io
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from jinja2 import DictLoader, StrictUndefined
from jinja2.exceptions import SecurityError as JinjaSecurityError
from pydantic import ValidationError

from apps.generated_runtime.rendering import make_environment
from apps.generated_runtime.validation_result import ValidationResult
from apps.generated_runtime.worker import (
    WorkerError,
    _safe_builtins,
    parse_invocation,
    read_frame,
    response_frame,
    verify_source_bytes,
)
from apps.runner.contracts import (
    MAX_INVOCATION_BYTES,
    MAX_WORKER_STDOUT_BYTES,
    WorkerInvocation,
    candidate_matrix_digest,
)
from packages.contracts.common import canonical_bytes
from packages.contracts.models import GENERATED_PATHS, WorkerResponse
from packages.contracts.ordering import load_catalog_json
from packages.security.html_policy import validate_template_source
from packages.security.policy import JINJA_FILTERS, JINJA_TESTS, SecurityError

pytestmark = pytest.mark.phase5
ROOT = Path(__file__).resolve().parents[2]


def sources() -> dict[str, bytes]:
    # Arbitrary UTF-8 hash fixtures, never compiled, imported or treated as a passing candidate.
    return {
        path: f"Inert hash fixture {path}\r\n한글 e\u0301\n".encode() for path in GENERATED_PATHS
    }


def invocation_data(files: dict[str, bytes]) -> dict[str, Any]:
    catalog = load_catalog_json((ROOT / "evidence/dev_a/catalog.json").read_text("utf-8"))
    return {
        "request": {
            "schema_version": "1.0",
            "request_id": str(uuid4()),
            "candidate_id": str(uuid4()),
            "operation": "render_page",
            "method": "GET",
            "page_id": "index",
            "order": None,
            "catalog": catalog.model_dump(mode="json"),
            "spec_sha256": "a" * 64,
        },
        "expected_file_sha256": {
            path: hashlib.sha256(raw).hexdigest() for path, raw in files.items()
        },
        "candidate_sha256": candidate_matrix_digest(files),
    }


def invocation(files: dict[str, bytes]) -> WorkerInvocation:
    return WorkerInvocation.model_validate_json(json.dumps(invocation_data(files)))


def test_private_frame_preserves_exact_public_request_without_injecting_fields() -> None:
    data = invocation_data(sources())
    data["request"]["catalog"]["captured_at"] = data["request"]["catalog"]["captured_at"].replace(
        "Z", "+00:00"
    )
    frame = json.dumps(data, ensure_ascii=False).encode() + b"\n"
    parsed, public = parse_invocation(frame)
    assert public == data["request"]
    assert "fields" not in public and "expected_file_sha256" not in public
    assert str(parsed.request.request_id) == data["request"]["request_id"]
    assert "+00:00" in public["catalog"]["captured_at"]


class NoEOFReader(io.BytesIO):
    def __init__(self, frame: bytes) -> None:
        super().__init__(frame)
        self.calls = 0

    def readline(self, size: int | None = -1) -> bytes:
        assert size == MAX_INVOCATION_BYTES + 1
        self.calls += 1
        if self.calls > 1:
            raise AssertionError("A second frame/EOF must not be awaited")
        return super().readline(size)

    def read(self, size: int | None = -1) -> bytes:
        raise AssertionError("Worker framing must not read until EOF")


def test_reader_consumes_one_bounded_line_and_never_waits_for_eof_or_second_frame() -> None:
    frame = json.dumps(invocation_data(sources())).encode() + b"\n"
    stream = NoEOFReader(frame + b"extra invocation is never executed\n")
    assert read_frame(stream) == frame and stream.calls == 1
    parse_invocation(frame)


@pytest.mark.parametrize(
    "raw,code",
    [
        (b"", "WORKER_INVALID_FRAME"),
        (b"{}", "WORKER_INVALID_FRAME"),
        (b"{}\n{}\n", "WORKER_INVALID_FRAME"),
        (b"{}{}\n", "WORKER_INVALID_JSON"),
        (b"{} garbage\n", "WORKER_INVALID_JSON"),
        (b'{"request":{},"request":{}}\n', "WORKER_DUPLICATE_JSON_KEY"),
        (b'{"x":NaN}\n', "WORKER_NONFINITE_JSON"),
        (b"\xff\n", "WORKER_INVALID_JSON"),
        (b"x" * MAX_INVOCATION_BYTES + b"\n", "WORKER_INVALID_FRAME"),
    ],
)
def test_frame_failures_do_not_reach_candidate_execution(raw: bytes, code: str) -> None:
    with pytest.raises(WorkerError, match=f"^{code}$"):
        parse_invocation(raw)


def test_frame_limit_includes_final_lf_and_allows_json_whitespace() -> None:
    body = json.dumps(invocation_data(sources())).encode()
    frame = body + b" " * (MAX_INVOCATION_BYTES - len(body) - 1) + b"\n"
    assert len(frame) == MAX_INVOCATION_BYTES
    parse_invocation(read_frame(io.BytesIO(frame)))
    with pytest.raises(WorkerError, match="^WORKER_INVALID_FRAME$"):
        read_frame(io.BytesIO(frame[:-1] + b" \n"))


@pytest.mark.parametrize("change", ["extra", "missing", "hash", "path"])
def test_private_invocation_is_closed_and_hash_map_is_exact(change: str) -> None:
    data = invocation_data(sources())
    if change == "extra":
        data["command"] = "arbitrary"
    elif change == "missing":
        del data["expected_file_sha256"]["generated/routes.py"]
    elif change == "hash":
        data["candidate_sha256"] = "not-a-hash"
    else:
        data["expected_file_sha256"]["../routes.py"] = data["expected_file_sha256"].pop(
            "generated/routes.py"
        )
    with pytest.raises(WorkerError, match="^WORKER_INVALID_INVOCATION$"):
        parse_invocation(json.dumps(data).encode() + b"\n")


def test_private_catalog_hash_cannot_cover_modified_prices() -> None:
    data = invocation_data(sources())
    data["request"]["catalog"]["products"][0]["price_krw"] += 1
    with pytest.raises(WorkerError, match="^WORKER_INVALID_INVOCATION$"):
        parse_invocation(json.dumps(data).encode() + b"\n")


def test_verified_byte_snapshot_is_immutable_and_bound_to_matrix_and_hashes() -> None:
    files = sources()
    request = invocation(files)
    retained = verify_source_bytes(files, request)
    assert dict(retained) == files
    before = retained["generated/routes.py"]
    files["generated/routes.py"] = b"changed after snapshot"
    assert retained["generated/routes.py"] == before
    with pytest.raises(TypeError):
        retained["generated/routes.py"] = b"cannot mutate"  # type: ignore[index]
    with pytest.raises(WorkerError, match="^WORKER_SOURCE_HASH_MISMATCH$"):
        verify_source_bytes(files, request)


@pytest.mark.parametrize(
    "change,code",
    [
        ("missing", "WORKER_SOURCE_SET_MISMATCH"),
        ("extra", "WORKER_SOURCE_SET_MISMATCH"),
        ("file_size", "WORKER_SOURCE_SIZE_LIMIT"),
        ("total_size", "WORKER_SOURCE_SIZE_LIMIT"),
        ("matrix", "WORKER_CANDIDATE_HASH_MISMATCH"),
        ("encoding", "WORKER_SOURCE_ENCODING"),
    ],
)
def test_verified_bytes_reject_path_size_hash_or_encoding_failures(change: str, code: str) -> None:
    files = sources()
    request = invocation(files)
    if change == "missing":
        del files["generated/routes.py"]
    elif change == "extra":
        files["generated/extra.py"] = b"extra"
    elif change == "file_size":
        files["generated/routes.py"] = b"x" * 65537
    elif change == "total_size":
        files = {path: b"x" * 40000 for path in GENERATED_PATHS}
    elif change == "matrix":
        request.candidate_sha256 = "f" * 64
    else:
        files["generated/routes.py"] = b"\xff"
        request = invocation(files)
    with pytest.raises(WorkerError, match=f"^{code}$"):
        verify_source_bytes(files, request)


@pytest.mark.parametrize(
    "accepted,errors,valid",
    [
        (True, [], True),
        (False, [{"field": "pickup_time", "code": "REQUIRED_FIELD"}], True),
        (False, [], False),
        (True, [{"field": "pickup_time", "code": "REQUIRED_FIELD"}], False),
        (1, [], False),
        ("true", [], False),
        (False, [{"field": "x", "code": "lowercase"}], False),
    ],
)
def test_validation_result_checks_boolean_error_consistency_without_generated_calls(
    accepted: Any,
    errors: Any,
    valid: bool,
) -> None:
    text = json.dumps({"accepted": accepted, "errors": errors})
    if valid:
        assert ValidationResult.model_validate_json(text).model_dump(mode="json") == json.loads(
            text
        )
    else:
        with pytest.raises(ValidationError):
            ValidationResult.model_validate_json(text)


def test_response_frame_preserves_identity_and_bounds_lf() -> None:
    request_id = uuid4()
    response = WorkerResponse(
        schema_version="1.0",
        request_id=request_id,
        outcome="ok",
        html="",
        accepted=None,
        errors=[],
        implemented_route="/fallback/index",
    )
    frame = response_frame(response)
    assert frame.endswith(b"\n") and frame.count(b"\n") == 1
    assert json.loads(frame)["request_id"] == str(request_id)
    extra = MAX_WORKER_STDOUT_BYTES - len(canonical_bytes(response))
    oversized = response.model_copy(update={"html": "x" * extra})
    assert len(canonical_bytes(oversized)) == MAX_WORKER_STDOUT_BYTES
    with pytest.raises(WorkerError, match="^WORKER_RESPONSE_SIZE_LIMIT$"):
        response_frame(oversized)


def test_environment_has_only_verified_dict_loader_and_no_callable_or_unsafe_globals() -> None:
    source = "<p>{{ title|escape }}</p>"
    environment = make_environment({"index": source})
    assert isinstance(environment.loader, DictLoader)
    assert environment.loader.mapping == {"index": source}
    assert environment.autoescape is True and environment.undefined is StrictUndefined
    assert environment.globals == {}
    assert set(environment.filters) == set(JINJA_FILTERS)
    assert set(environment.tests) == set(JINJA_TESTS)
    assert not {"safe", "attr", "format", "map", "selectattr"} & environment.filters.keys()
    assert environment.is_safe_callable(lambda: None) is False
    assert environment.getattr({"items": [1]}, "items") == [1]
    assert isinstance(environment.getattr("text", "upper"), StrictUndefined)
    with pytest.raises(JinjaSecurityError):
        environment.getattr({"__class__": "data"}, "__class__")


@pytest.mark.parametrize(
    "source",
    [
        "{{ range(3) }}",
        "{{ value.__class__ }}",
        "{{ value['__class__'] }}",
        "{{ value|safe }}",
        "{% include 'other.html' %}",
        "{% import 'other.html' as other %}",
        "{% extends 'other.html' %}",
        "{% set x = 1 %}",
    ],
)
def test_unsafe_template_policy_is_checked_by_ast_only(source: str) -> None:
    with pytest.raises(SecurityError):
        validate_template_source(source)


def test_safe_template_ast_is_parsed_without_compiling_or_rendering() -> None:
    validate_template_source(
        "{% for product in products %}<p>{{ product.name|escape }}</p>{% endfor %}"
    )


def test_loader_and_renderer_are_container_guarded_and_use_only_captured_bytes() -> None:
    worker = ast.parse((ROOT / "apps/generated_runtime/worker.py").read_text("utf-8"))
    functions = {node.name: node for node in worker.body if isinstance(node, ast.FunctionDef)}
    for name in ("_load_function", "_read_sources", "execute_invocation"):
        first = functions[name].body[0]
        assert isinstance(first, ast.Expr) and isinstance(first.value, ast.Call)
        assert (
            isinstance(first.value.func, ast.Name)
            and first.value.func.id == "require_isolated_runtime"
        )
    calls = [node for node in ast.walk(functions["_load_function"]) if isinstance(node, ast.Call)]
    assert any(
        isinstance(node.func, ast.Name)
        and node.func.id == "compile"
        and isinstance(node.args[0], ast.Call)
        and isinstance(node.args[0].func, ast.Attribute)
        and isinstance(node.args[0].func.value, ast.Name)
        and node.args[0].func.value.id == "raw"
        and node.args[0].func.attr == "decode"
        and isinstance(node.args[0].args[0], ast.Constant)
        and node.args[0].args[0].value == "utf-8"
        for node in calls
    )
    assert not any(
        isinstance(node.func, ast.Attribute)
        and node.func.attr in {"read_bytes", "read_text", "open"}
        for node in calls
    )
    rendering = (ROOT / "apps/generated_runtime/rendering.py").read_text("utf-8")
    assert "FileSystemLoader" not in rendering and "DictLoader" in rendering


def test_runtime_builtins_and_imports_match_the_closed_public_policy() -> None:
    allowed = _safe_builtins()
    assert (
        not {"open", "eval", "exec", "compile", "getattr", "type", "object", "print"}
        & allowed.keys()
    )
    importer = allowed["__import__"]
    assert importer("json").__name__ == "json"
    for module, names, level in (
        ("os", (), 0),
        ("typing", ("sys",), 0),
        ("json", ("__dict__",), 0),
        ("json", (), 1),
    ):
        with pytest.raises(WorkerError, match="^WORKER_IMPORT_FORBIDDEN$"):
            importer(module, fromlist=names, level=level)


def test_fixed_image_copies_only_trusted_sources_and_keeps_nonroot_isolated_entrypoint() -> None:
    docker = (ROOT / "apps/generated_runtime/Dockerfile").read_text("utf-8")
    primary = (ROOT / "apps/primary/Dockerfile").read_text("utf-8")
    assert next(line for line in docker.splitlines() if line.startswith("FROM ")) == next(
        line for line in primary.splitlines() if line.startswith("FROM ")
    )
    assert "--require-hashes" in docker and "--only-binary=:all:" in docker
    assert "USER 10001:10001" in docker
    assert '["python", "-I", "-B", "-u", "-m", "apps.generated_runtime.worker"]' in docker
    assert not any(
        "candidate" in line.lower() or "generation_workspace" in line
        for line in docker.splitlines()
        if line.startswith("COPY ")
    )
    ignore = (ROOT / "apps/generated_runtime/Dockerfile.dockerignore").read_text("utf-8")
    assert next(line for line in ignore.splitlines() if line and not line.startswith("#")) == "**"
    assert (
        "!.local" not in ignore and "!tmp" not in ignore and "!generation_workspace" not in ignore
    )
