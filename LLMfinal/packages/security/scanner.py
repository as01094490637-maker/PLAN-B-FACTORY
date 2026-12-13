"""Source-only security checks. Parsing never imports or executes candidate code."""

from __future__ import annotations

import ast
import codecs
import json
import re
from collections.abc import Callable, Mapping
from typing import Literal

from apps.generated_runtime.contracts import GeneratedMapping, validate_mapping
from packages.contracts.models import GENERATED_PATHS, RecoverySpec, SecurityCheck

from .html_policy import check_css_source, check_template_html
from .policy import (
    ALLOWED_BUILTINS,
    ALLOWED_IMPORTS,
    CHECK_IDS,
    FORBIDDEN_NAMES,
    IMPORT_NAMES,
    MAX_AST_NODES,
    MAX_CANDIDATE_BYTES,
    MAX_FILE_BYTES,
    PYTHON_ATTRIBUTES,
    PYTHON_METHODS,
    SecurityError,
)

_NODES = frozenset({
    ast.Module, ast.Import, ast.ImportFrom, ast.alias, ast.FunctionDef, ast.arguments, ast.arg,
    ast.Return, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Expr, ast.If, ast.For, ast.Break,
    ast.Continue, ast.Pass, ast.Raise, ast.Try, ast.ExceptHandler, ast.Assert, ast.Name, ast.Load,
    ast.Store, ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set, ast.Subscript, ast.Slice,
    ast.Attribute, ast.Call, ast.keyword, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare,
    ast.IfExp, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.comprehension,
    ast.JoinedStr, ast.FormattedValue, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod,
    ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt,
    ast.GtE, ast.Is, ast.IsNot, ast.In, ast.NotIn, ast.BitOr,
})
_SECRET = re.compile(r"(?:AKIA[0-9A-Z]{16}|sk-(?:proj-)?[A-Za-z0-9_-]{20,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)")


def _identifier(name: str) -> bool:
    return not name.startswith("__") and name not in FORBIDDEN_NAMES


def _literal(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return not isinstance(node.value, (float, complex, bytes))
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return all(_literal(value) for value in node.elts)
    if isinstance(node, ast.Dict):
        return all(key is not None and _literal(key) for key in node.keys) and all(
            _literal(value) for value in node.values
        )
    return isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)) and _literal(node.operand)


def check_python_source(source: str, role: Literal["routes", "validation"]) -> None:
    if role not in {"routes", "validation"} or not isinstance(source, str):
        raise SecurityError("INVALID_PYTHON_INPUT")
    try:
        if len(source.encode("utf-8")) > MAX_FILE_BYTES or "\x00" in source:
            raise SecurityError("PYTHON_SIZE_OR_ENCODING")
        for line in source.splitlines()[:2]:
            cookie = re.match(r"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)", line)
            if cookie is not None:
                try:
                    encoding = codecs.lookup(cookie[1]).name
                except LookupError:
                    raise SecurityError("PYTHON_ENCODING_FORBIDDEN") from None
                if encoding != "utf-8":
                    raise SecurityError("PYTHON_ENCODING_FORBIDDEN")
        tree = ast.parse(source)
    except SecurityError:
        raise
    except (SyntaxError, ValueError, UnicodeError, RecursionError):
        raise SecurityError("PYTHON_SYNTAX") from None
    imports: dict[str, tuple[str, str | None]] = {}
    functions: set[str] = set()
    for statement in tree.body:
        if isinstance(statement, ast.FunctionDef):
            if statement.name in functions or not _identifier(statement.name):
                raise SecurityError("PYTHON_FUNCTION_FORBIDDEN")
            functions.add(statement.name)
        elif isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant) and isinstance(statement.value.value, str):
            continue
        elif isinstance(statement, ast.Assign):
            if not _literal(statement.value) or any(not isinstance(target, ast.Name) for target in statement.targets):
                raise SecurityError("PYTHON_TOP_LEVEL_EFFECT")
        elif isinstance(statement, ast.AnnAssign):
            if statement.value is not None and not _literal(statement.value):
                raise SecurityError("PYTHON_TOP_LEVEL_EFFECT")
            if any(isinstance(part, ast.Call) for part in ast.walk(statement.annotation)):
                raise SecurityError("PYTHON_TOP_LEVEL_EFFECT")
        elif not isinstance(statement, (ast.Import, ast.ImportFrom)):
            raise SecurityError("PYTHON_TOP_LEVEL_EFFECT")
    entry = "handle" if role == "routes" else "validate_order"
    signature = ["request"] if role == "routes" else ["order", "catalog"]
    matches = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == entry]
    if len(matches) != 1:
        raise SecurityError("PYTHON_ENTRYPOINT_MISSING")
    arguments = matches[0].args
    if (
        [arg.arg for arg in arguments.posonlyargs + arguments.args] != signature
        or arguments.vararg or arguments.kwarg or arguments.kwonlyargs or arguments.defaults
        or arguments.kw_defaults
    ):
        raise SecurityError("PYTHON_ENTRYPOINT_SIGNATURE")
    walked = list(ast.walk(tree))
    if len(walked) > MAX_AST_NODES:
        raise SecurityError("PYTHON_COMPLEXITY_LIMIT")
    for node in walked:
        if type(node) not in _NODES:
            raise SecurityError("PYTHON_NODE_FORBIDDEN")
        if isinstance(node, ast.comprehension) and node.is_async:
            raise SecurityError("PYTHON_NODE_FORBIDDEN")
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in ALLOWED_IMPORTS or not _identifier(alias.asname or alias.name):
                    raise SecurityError("PYTHON_IMPORT_FORBIDDEN")
                imports[alias.asname or alias.name] = (alias.name, None)
        if isinstance(node, ast.ImportFrom):
            if node.level or node.module not in ALLOWED_IMPORTS:
                raise SecurityError("PYTHON_IMPORT_FORBIDDEN")
            assert node.module is not None
            for alias in node.names:
                if alias.name not in IMPORT_NAMES[node.module] or not _identifier(alias.asname or alias.name):
                    raise SecurityError("PYTHON_IMPORT_FORBIDDEN")
                imports[alias.asname or alias.name] = (node.module, alias.name)
        if isinstance(node, ast.FunctionDef):
            if node.decorator_list or any(not _literal(value) for value in node.args.defaults + [v for v in node.args.kw_defaults if v is not None]):
                raise SecurityError("PYTHON_FUNCTION_FORBIDDEN")
            annotations = [arg.annotation for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs]
            annotations.append(node.returns)
            if any(isinstance(part, ast.Call) for annotation in annotations if annotation is not None for part in ast.walk(annotation)):
                raise SecurityError("PYTHON_TOP_LEVEL_EFFECT")
        if isinstance(node, ast.Name) and not _identifier(node.id):
            raise SecurityError("PYTHON_NAME_FORBIDDEN")
        if isinstance(node, ast.arg) and not _identifier(node.arg):
            raise SecurityError("PYTHON_NAME_FORBIDDEN")
        if isinstance(node, ast.Constant) and isinstance(node.value, (float, complex, bytes)):
            raise SecurityError("PYTHON_LITERAL_FORBIDDEN")
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_") or node.attr not in PYTHON_ATTRIBUTES or not isinstance(node.ctx, ast.Load):
                raise SecurityError("PYTHON_ATTRIBUTE_FORBIDDEN")
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
            if isinstance(node.slice.value, str) and node.slice.value.startswith("__"):
                raise SecurityError("PYTHON_ATTRIBUTE_FORBIDDEN")
    # All import declarations are known before validating calls; no dynamic alias calls.
    for node in walked:
        if not isinstance(node, ast.Call):
            continue
        if any(keyword.arg is None for keyword in node.keywords):
            raise SecurityError("PYTHON_DYNAMIC_CALL")
        callee = node.func
        if isinstance(callee, ast.Name):
            imported = imports.get(callee.id)
            allowed_imported = imported is not None and imported[1] is not None and imported[0] != "typing"
            if callee.id not in ALLOWED_BUILTINS | functions and not allowed_imported:
                raise SecurityError("PYTHON_CALL_FORBIDDEN")
        elif isinstance(callee, ast.Attribute):
            if isinstance(callee.value, ast.Name) and callee.value.id in imports:
                module, imported_name = imports[callee.value.id]
                allowed = IMPORT_NAMES[module] if imported_name is None else PYTHON_METHODS
                if module == "typing" or callee.attr not in allowed:
                    raise SecurityError("PYTHON_CALL_FORBIDDEN")
            elif callee.attr not in PYTHON_METHODS:
                raise SecurityError("PYTHON_CALL_FORBIDDEN")
        else:
            raise SecurityError("PYTHON_DYNAMIC_CALL")


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for name, value in pairs:
        if name in result:
            raise SecurityError("MAPPING_DUPLICATE_KEY")
        result[name] = value
    return result


def _nonfinite(_value: str) -> None:
    raise SecurityError("MAPPING_NONFINITE")


def _mapping(source: str, spec: RecoverySpec) -> None:
    try:
        raw = json.loads(source, object_pairs_hook=_unique, parse_constant=_nonfinite)
        mapping = GeneratedMapping.model_validate_json(json.dumps(raw, allow_nan=False))
        validate_mapping(mapping, spec)
    except SecurityError:
        raise
    except (ValueError, TypeError, RecursionError):
        raise SecurityError("MAPPING_INVALID") from None


def scan_candidate(files: Mapping[str, bytes], spec: RecoverySpec) -> list[SecurityCheck]:
    """Return every mandatory check, including failures; never infer behavior."""
    if not isinstance(files, Mapping) or any(not isinstance(k, str) or not isinstance(v, bytes) for k, v in files.items()):
        raise SecurityError("INVALID_SECURITY_INPUT")
    try:
        checked_spec = RecoverySpec.model_validate(spec.model_dump(mode="python", warnings="error"))
    except Exception:
        raise SecurityError("INVALID_SECURITY_SPEC") from None
    checks: list[SecurityCheck] = []
    texts: dict[str, str] = {}
    valid_bytes = sum(len(value) for value in files.values()) <= MAX_CANDIDATE_BYTES
    for path in GENERATED_PATHS:
        value = files.get(path)
        if value is None or not value or len(value) > MAX_FILE_BYTES or b"\x00" in value:
            valid_bytes = False
            continue
        try:
            texts[path] = value.decode("utf-8", errors="strict")
            if any(ord(char) < 32 and char not in "\t\r\n" or ord(char) == 127 for char in texts[path]):
                valid_bytes = False
                del texts[path]
        except UnicodeError:
            valid_bytes = False
    checks.append(SecurityCheck(
        check_id="file_tree", status="pass" if set(files) == set(GENERATED_PATHS) else "fail",
        file=None, line=None, reason="EXACT_TREE" if set(files) == set(GENERATED_PATHS) else "FILE_TREE_MISMATCH",
    ))
    checks.append(SecurityCheck(
        check_id="file_bytes", status="pass" if valid_bytes else "fail", file=None, line=None,
        reason="BOUNDED_UTF8" if valid_bytes else "FILE_BYTES_INVALID",
    ))
    actions: list[tuple[str, str, Callable[[str], None]]] = [
        ("mapping", "generated/mapping.json", lambda text: _mapping(text, checked_spec)),
        ("python_routes", "generated/routes.py", lambda text: check_python_source(text, "routes")),
        ("python_validation", "generated/validation.py", lambda text: check_python_source(text, "validation")),
        ("template_index", "generated/templates/index.html", check_template_html),
        ("template_checkout", "generated/templates/checkout.html", check_template_html),
        ("template_confirmation", "generated/templates/confirmation.html", check_template_html),
        ("css", "generated/static/generated.css", check_css_source),
    ]
    for check_id, path, action in actions:
        status: Literal["pass", "fail", "error"] = "pass"
        reason = "SOURCE_POLICY_PASS"
        try:
            if path not in texts:
                raise SecurityError("SOURCE_UNAVAILABLE")
            action(texts[path])
        except SecurityError as error:
            status, reason = "fail", error.code
        except Exception:
            status, reason = "error", "SCANNER_INTERNAL_ERROR"
        checks.append(SecurityCheck.model_validate({
            "check_id": check_id, "status": status, "file": path, "line": None, "reason": reason,
        }))
    secret = any(_SECRET.search(text) for text in texts.values())
    checks.append(SecurityCheck(
        check_id="secrets", status="fail" if secret else "pass", file=None, line=None,
        reason="SECRET_PATTERN_PRESENT" if secret else "SECRET_PATTERNS_ABSENT",
    ))
    assert tuple(check.check_id for check in checks) == CHECK_IDS
    return checks
