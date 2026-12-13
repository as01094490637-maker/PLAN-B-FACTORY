"""One bounded private invocation; generated execution is restricted to the worker container.

Importing this module does not open, compile, import or execute candidate source.
"""

from __future__ import annotations

import builtins
import contextlib
import hashlib
import hmac
import importlib
import json
import os
import stat
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import FunctionType, MappingProxyType, ModuleType
from typing import Any, BinaryIO, cast

from pydantic import BaseModel

from apps.runner.contracts import (
    MAX_INVOCATION_BYTES,
    MAX_WORKER_STDOUT_BYTES,
    WorkerInvocation,
    candidate_matrix_digest,
)
from packages.contracts.common import canonical_bytes
from packages.contracts.models import (
    GENERATED_PATHS,
    GeneratedPath,
    ValidationIssue,
    WorkerResponse,
)
from packages.contracts.ordering import load_catalog_json

from .contracts import GeneratedMapping, RouteResult
from .rendering import render_verified_template, require_isolated_runtime
from .validation_result import ValidationResult

_ROOT = Path("/candidate")
_FILE_LIMIT = 65536
_CANDIDATE_LIMIT = 262144
_PAGES = frozenset({"index", "checkout", "confirmation"})
_DANGEROUS_BUILTINS = frozenset(
    {
        "open",
        "eval",
        "exec",
        "compile",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "type",
        "object",
        "print",
        "input",
        "help",
        "dir",
        "breakpoint",
    }
)


class WorkerError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise WorkerError("WORKER_DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def _constant(value: str) -> None:
    raise WorkerError("WORKER_NONFINITE_JSON")


def _json(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant)
    except WorkerError:
        raise
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise WorkerError("WORKER_INVALID_JSON") from None


def read_frame(stream: BinaryIO) -> bytes:
    frame = stream.readline(MAX_INVOCATION_BYTES + 1)
    if not frame or len(frame) > MAX_INVOCATION_BYTES or not frame.endswith(b"\n"):
        raise WorkerError("WORKER_INVALID_FRAME")
    return frame


def parse_invocation(frame: bytes) -> tuple[WorkerInvocation, dict[str, Any]]:
    if (
        not frame
        or len(frame) > MAX_INVOCATION_BYTES
        or not frame.endswith(b"\n")
        or frame.count(b"\n") != 1
    ):
        raise WorkerError("WORKER_INVALID_FRAME")
    document = _json(frame[:-1])
    try:
        invocation = WorkerInvocation.model_validate_json(json.dumps(document, allow_nan=False))
        request = document["request"]
        if not isinstance(request, dict):
            raise ValueError("request must be an object")
        load_catalog_json(json.dumps(request["catalog"], ensure_ascii=False, allow_nan=False))
        return invocation, request
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise WorkerError("WORKER_INVALID_INVOCATION") from None


def verify_source_bytes(
    files: Mapping[str, bytes], invocation: WorkerInvocation
) -> Mapping[str, bytes]:
    retained = dict(files)
    if set(retained) != set(GENERATED_PATHS) or set(invocation.expected_file_sha256) != set(
        GENERATED_PATHS
    ):
        raise WorkerError("WORKER_SOURCE_SET_MISMATCH")
    if (
        any(type(raw) is not bytes or len(raw) > _FILE_LIMIT for raw in retained.values())
        or sum(map(len, retained.values())) > _CANDIDATE_LIMIT
    ):
        raise WorkerError("WORKER_SOURCE_SIZE_LIMIT")
    for path, raw in retained.items():
        if not hmac.compare_digest(
            hashlib.sha256(raw).hexdigest(),
            invocation.expected_file_sha256[cast(GeneratedPath, path)],
        ):
            raise WorkerError("WORKER_SOURCE_HASH_MISMATCH")
        try:
            raw.decode("utf-8")
        except UnicodeError:
            raise WorkerError("WORKER_SOURCE_ENCODING") from None
    if not hmac.compare_digest(candidate_matrix_digest(retained), invocation.candidate_sha256):
        raise WorkerError("WORKER_CANDIDATE_HASH_MISMATCH")
    return MappingProxyType(retained)


def _os_flag(name: str) -> int:
    return int(getattr(os, name))


def _read_sources(invocation: WorkerInvocation) -> Mapping[str, bytes]:
    require_isolated_runtime()
    no_follow = _os_flag("O_NOFOLLOW")
    directory_flag = _os_flag("O_DIRECTORY")
    nonblock = _os_flag("O_NONBLOCK")
    root_fd = os.open(_ROOT, os.O_RDONLY | directory_flag | no_follow)
    files: dict[str, bytes] = {}
    try:
        for path in GENERATED_PATHS:
            opened: list[int] = []
            parent = root_fd
            try:
                for directory in path.split("/")[:-1]:
                    parent = os.open(
                        directory, os.O_RDONLY | directory_flag | no_follow, dir_fd=parent
                    )
                    opened.append(parent)
                descriptor = os.open(
                    path.split("/")[-1], os.O_RDONLY | no_follow | nonblock, dir_fd=parent
                )
                opened.append(descriptor)
                before = os.fstat(descriptor)
                if (
                    not stat.S_ISREG(before.st_mode)
                    or before.st_nlink != 1
                    or before.st_size > _FILE_LIMIT
                ):
                    raise WorkerError("WORKER_UNSAFE_SOURCE")
                chunks = bytearray()
                while len(chunks) <= _FILE_LIMIT:
                    chunk = os.read(descriptor, min(65536, _FILE_LIMIT + 1 - len(chunks)))
                    if not chunk:
                        break
                    chunks.extend(chunk)
                after = os.fstat(descriptor)
                if len(chunks) != before.st_size or (
                    before.st_dev,
                    before.st_ino,
                    before.st_size,
                    before.st_mtime_ns,
                ) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
                    raise WorkerError("WORKER_SOURCE_CHANGED")
                files[path] = bytes(chunks)
            finally:
                for descriptor in reversed(opened):
                    os.close(descriptor)
    finally:
        os.close(root_fd)
    return verify_source_bytes(files, invocation)


def _safe_builtins() -> dict[str, Any]:
    from packages.security.policy import ALLOWED_BUILTINS, ALLOWED_IMPORTS, IMPORT_NAMES

    if set(ALLOWED_BUILTINS) & _DANGEROUS_BUILTINS or any(
        name.startswith("_") for name in ALLOWED_BUILTINS
    ):
        raise WorkerError("WORKER_POLICY_INVALID")

    def limited_import(
        name: str,
        globals: Any = None,
        locals: Any = None,
        fromlist: Sequence[str] | None = (),
        level: int = 0,
    ) -> ModuleType:
        if (
            level
            or name not in ALLOWED_IMPORTS
            or any(item not in IMPORT_NAMES[name] for item in fromlist or ())
        ):
            raise WorkerError("WORKER_IMPORT_FORBIDDEN")
        return importlib.import_module(name)

    result = {name: getattr(builtins, name) for name in ALLOWED_BUILTINS}
    result["__import__"] = limited_import
    return result


def _load_function(raw: bytes, path: str, name: str) -> FunctionType:
    require_isolated_runtime()
    namespace: dict[str, Any] = {"__builtins__": _safe_builtins(), "__name__": "verified_candidate"}
    # Compile the same UTF-8 text parsed by the scanner; byte compilation would honor PEP263 cookies.
    exec(
        compile(raw.decode("utf-8"), f"<verified:{path}>", "exec", dont_inherit=True),
        namespace,
        namespace,
    )
    function = namespace.get(name)
    if not isinstance(function, FunctionType) or function.__globals__ is not namespace:
        raise WorkerError("WORKER_FUNCTION_MISSING")
    return function


def _result[T: BaseModel](value: Any, kind: type[T]) -> T:
    return kind.model_validate_json(json.dumps(value, ensure_ascii=False, allow_nan=False))


def execute_invocation(
    invocation: WorkerInvocation, public_request: dict[str, Any]
) -> WorkerResponse:
    require_isolated_runtime()
    files = _read_sources(invocation)
    mapping = GeneratedMapping.model_validate_json(
        json.dumps(_json(files["generated/mapping.json"]))
    )
    request = invocation.request
    if request.operation == "render_page":
        if request.page_id not in _PAGES:
            raise WorkerError("WORKER_UNKNOWN_PAGE")
        function = _load_function(files["generated/routes.py"], "generated/routes.py", "handle")
        result = _result(function(public_request), RouteResult)
        if result.template_id != request.page_id:
            raise WorkerError("WORKER_ROUTE_MISMATCH")
        templates = {
            page: files[f"generated/templates/{page}.html"].decode("utf-8") for page in _PAGES
        }
        fields = {"customer_alias", *mapping.fields} | {
            f"quantity__{product.product_id}" for product in request.catalog.products
        }
        html = render_verified_template(
            result.template_id,
            templates,
            result.context,
            form_field_names=fields,
            max_bytes=MAX_WORKER_STDOUT_BYTES,
        )
        return WorkerResponse(
            schema_version="1.0",
            request_id=request.request_id,
            outcome="ok",
            html=html,
            accepted=None,
            errors=[],
            implemented_route=f"/fallback/{request.page_id}",
        )
    function = _load_function(
        files["generated/validation.py"], "generated/validation.py", "validate_order"
    )
    validation = _result(
        function(public_request["order"], public_request["catalog"]), ValidationResult
    )
    return WorkerResponse(
        schema_version="1.0",
        request_id=request.request_id,
        outcome="ok" if validation.accepted else "invalid",
        html=None,
        accepted=validation.accepted,
        errors=validation.errors,
        implemented_route=None,
    )


def response_frame(response: WorkerResponse) -> bytes:
    frame = canonical_bytes(response) + b"\n"
    if len(frame) > MAX_WORKER_STDOUT_BYTES:
        raise WorkerError("WORKER_RESPONSE_SIZE_LIMIT")
    return frame


def main() -> int:
    output = sys.stdout.buffer
    try:
        invocation, public_request = parse_invocation(read_frame(sys.stdin.buffer))
    except Exception:
        sys.stderr.write("WORKER_INVALID_INVOCATION\n")
        return 2
    exit_code = 0
    try:
        with contextlib.redirect_stdout(sys.stderr):
            response = execute_invocation(invocation, public_request)
        frame = response_frame(response)
    except BaseException:
        exit_code = 1
        response = WorkerResponse(
            schema_version="1.0",
            request_id=invocation.request.request_id,
            outcome="invalid",
            html=None,
            accepted=False,
            errors=[ValidationIssue(field="worker", code="WORKER_EXECUTION_ERROR")],
            implemented_route=None,
        )
        frame = response_frame(response)
        sys.stderr.write("WORKER_EXECUTION_ERROR\n")
    output.write(frame)
    output.flush()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
