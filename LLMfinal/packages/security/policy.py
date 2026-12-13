"""Fixed P0 static policy; source policy hashes are consistency evidence only."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import MappingProxyType

POLICY_VERSION = "phase5-static-v1"
ALLOWED_IMPORTS = frozenset({"typing", "datetime", "decimal", "json"})
ALLOWED_BUILTINS = frozenset({
    "abs", "all", "any", "bool", "dict", "enumerate", "int", "isinstance", "len",
    "list", "max", "min", "range", "reversed", "set", "sorted", "str", "sum", "tuple",
    "zip", "Exception", "ValueError", "TypeError", "KeyError", "OverflowError",
})
IMPORT_NAMES = MappingProxyType({
    "typing": frozenset({"Any", "Dict", "List", "Tuple", "Optional", "Union", "Mapping", "Sequence", "Iterable", "Literal"}),
    "datetime": frozenset({"datetime", "date", "time", "timedelta"}),
    "decimal": frozenset({"Decimal"}),
    "json": frozenset({"loads", "dumps"}),
})
PYTHON_METHODS = frozenset({
    "get", "items", "keys", "values", "append", "extend", "pop", "setdefault", "copy",
    "strip", "lstrip", "rstrip", "lower", "upper", "split", "rsplit", "join", "replace",
    "startswith", "endswith", "isdigit", "isdecimal", "isalnum", "isalpha", "count",
    "index", "find", "update", "add", "discard", "intersection", "issubset", "isdisjoint",
    "difference", "union", "clear", "sort", "reverse", "strptime", "fromisoformat",
    "isoformat", "strftime", "time", "date", "total_seconds",
})
PYTHON_ATTRIBUTES = PYTHON_METHODS | frozenset({
    "hour", "minute", "second", "year", "month", "day", "datetime", "date", "time",
    "timedelta", "Decimal", "loads", "dumps", *IMPORT_NAMES["typing"],
})
FORBIDDEN_NAMES = frozenset({
    "eval", "exec", "compile", "open", "getattr", "setattr", "delattr", "globals", "locals",
    "vars", "dir", "type", "object", "super", "input", "print", "help", "breakpoint",
    "builtins", "importlib", "os", "sys", "socket", "subprocess", "memoryview",
})
JINJA_FILTERS = frozenset({"escape", "e", "default", "length", "lower", "upper", "trim", "join", "int", "string", "capitalize", "title"})
JINJA_TESTS = frozenset({"defined", "undefined", "none", "boolean", "true", "false", "equalto", "in", "string", "number", "mapping", "sequence", "iterable"})
JINJA_LOOP_ATTRIBUTES = frozenset({"index", "index0", "first", "last", "length", "revindex", "revindex0"})
HTML_TAGS = frozenset({
    "html", "head", "title", "body", "main", "section", "header", "footer", "nav", "div",
    "span", "h1", "h2", "h3", "h4", "h5", "h6", "p", "ul", "ol", "li", "dl", "dt",
    "dd", "table", "thead", "tbody", "tr", "th", "td", "form", "label", "input", "select",
    "option", "textarea", "button", "strong", "em", "b", "i", "small", "br", "hr", "link", "a",
})
HTML_ATTRIBUTES = frozenset({
    "id", "class", "title", "role", "lang", "aria-label", "aria-describedby", "aria-required",
    "for", "name", "type", "value", "min", "max", "step", "maxlength", "placeholder", "required",
    "disabled", "readonly", "checked", "selected", "multiple", "rows", "cols", "action", "method",
    "href", "rel", "scope", "colspan", "rowspan",
})
CSS_PROPERTIES = frozenset({
    "display", "color", "background", "background-color", "font-family", "font-size", "font-weight",
    "line-height", "margin", "margin-top", "margin-right", "margin-bottom", "margin-left", "padding",
    "padding-top", "padding-right", "padding-bottom", "padding-left", "border", "border-color",
    "border-width", "border-style", "border-radius", "width", "min-width", "max-width", "height",
    "min-height", "max-height", "text-align", "text-decoration", "box-sizing", "gap", "align-items",
    "justify-content", "flex", "flex-direction", "flex-wrap", "grid-template-columns", "overflow",
    "white-space", "cursor",
})
CHECK_IDS = (
    "file_tree", "file_bytes", "mapping", "python_routes", "python_validation",
    "template_index", "template_checkout", "template_confirmation", "css", "secrets",
)
REQUIRED_CHECK_IDS = frozenset(CHECK_IDS)
MAX_FILE_BYTES = 65536
MAX_CANDIDATE_BYTES = 262144
MAX_HTML_BYTES = 262144
MAX_AST_NODES = 12000


class SecurityError(ValueError):
    """Stable machine code without an untrusted source snippet or exception text."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def policy_sha256() -> str:
    """Bind immutable policy data and every trusted implementation source file."""
    definitions = {
        name: sorted(value)
        for name, value in globals().items()
        if name.isupper() and isinstance(value, frozenset)
    }
    payload = json.dumps(
        {"version": POLICY_VERSION, "definitions": definitions, "checks": CHECK_IDS},
        sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    hasher = hashlib.sha256(payload)
    for name in ("__init__.py", "policy.py", "scanner.py", "html_policy.py"):
        raw = Path(__file__).with_name(name).read_bytes()
        hasher.update(name.encode("ascii") + b"\x00" + len(raw).to_bytes(8, "big") + raw)
    return hasher.hexdigest()
