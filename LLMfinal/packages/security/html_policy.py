"""Parse templates and reject unsafe rendered HTML; never render on the host."""

from __future__ import annotations

import re
from html.parser import HTMLParser

from jinja2 import Environment, TemplateSyntaxError, nodes

from .policy import (
    CSS_PROPERTIES,
    HTML_ATTRIBUTES,
    HTML_TAGS,
    JINJA_FILTERS,
    JINJA_LOOP_ATTRIBUTES,
    JINJA_TESTS,
    MAX_AST_NODES,
    MAX_FILE_BYTES,
    MAX_HTML_BYTES,
    SecurityError,
)

CSP = (
    "default-src 'none'; script-src 'none'; style-src 'self'; form-action 'self'; "
    "base-uri 'none'; frame-ancestors 'none'; connect-src 'none'; object-src 'none'; img-src 'none'"
)
_VOID = frozenset({"input", "br", "hr", "link"})
_BOOLEAN = frozenset({"required", "disabled", "readonly", "checked", "selected", "multiple"})
_GLOBAL = frozenset({"id", "class", "title", "role", "lang", "aria-label", "aria-describedby", "aria-required"})
_PER_TAG = {
    "form": {"action", "method"}, "a": {"href"}, "link": {"href", "rel"},
    "label": {"for"},
    "input": {"name", "type", "value", "min", "max", "step", "maxlength", "placeholder", "required", "disabled", "readonly", "checked"},
    "select": {"name", "required", "disabled", "multiple"},
    "option": {"value", "selected", "disabled"},
    "textarea": {"name", "rows", "cols", "maxlength", "placeholder", "required", "readonly", "disabled"},
    "button": {"name", "type", "value", "disabled"},
    "th": {"scope", "colspan", "rowspan"}, "td": {"colspan", "rowspan"},
}
_MARKER = "PBF_TEMPLATE_VALUE"
_TOKEN = re.compile(r"{{.*?}}|{%.*?%}|{#.*?#}", re.DOTALL)
_ATTRS = re.compile(r'''\s+([a-zA-Z][a-zA-Z0-9_-]*)(?:\s*=\s*(?:"[^"]*"|'[^']*'))?''')
_JINJA_NODES = frozenset({
    "Template", "Output", "TemplateData", "Const", "Name", "Getattr", "Getitem", "Filter",
    "Test", "If", "For", "Compare", "Operand", "Add", "Sub", "Mul", "Div", "FloorDiv",
    "Mod", "Neg", "Pos", "Not", "And", "Or", "CondExpr", "List", "Tuple", "Dict", "Pair",
    "Slice", "Concat", "Keyword",
})
_INTROSPECTION = frozenset({"mro", "subclasses", "globals", "builtins", "format", "format_map"})


def _text_limit(value: str, limit: int, code: str) -> None:
    try:
        valid = isinstance(value, str) and "\x00" not in value and len(value.encode("utf-8")) <= limit
    except UnicodeError:
        valid = False
    if not valid:
        raise SecurityError(code)


def validate_template_source(source: str) -> None:
    """AST-only validation shared by scanner and fixed worker."""
    _text_limit(source, MAX_FILE_BYTES, "TEMPLATE_SIZE_OR_ENCODING")
    try:
        tree = Environment(autoescape=True).parse(source)
    except (TemplateSyntaxError, ValueError, RecursionError):
        raise SecurityError("TEMPLATE_SYNTAX") from None
    denied = (
        nodes.Call, nodes.Include, nodes.Import, nodes.FromImport, nodes.Extends,
        nodes.Macro, nodes.CallBlock, nodes.Assign, nodes.AssignBlock, nodes.Block,
        nodes.With, nodes.Scope, nodes.EvalContextModifier, nodes.ScopedEvalContextModifier,
    )
    count = 0
    for node in tree.find_all(nodes.Node):
        count += 1
        if count > MAX_AST_NODES or isinstance(node, denied) or type(node).__name__ not in _JINJA_NODES:
            raise SecurityError("TEMPLATE_NODE_FORBIDDEN")
        if isinstance(node, nodes.Name) and node.name.startswith("_"):
            raise SecurityError("TEMPLATE_NAME_FORBIDDEN")
        if isinstance(node, nodes.Getattr):
            if node.attr.startswith("_") or "__" in node.attr or node.attr in _INTROSPECTION:
                raise SecurityError("TEMPLATE_ATTRIBUTE_FORBIDDEN")
            if isinstance(node.node, nodes.Name) and node.node.name == "loop" and node.attr not in JINJA_LOOP_ATTRIBUTES:
                raise SecurityError("TEMPLATE_ATTRIBUTE_FORBIDDEN")
        if isinstance(node, nodes.Getitem) and isinstance(node.arg, nodes.Const):
            if isinstance(node.arg.value, str) and (node.arg.value.startswith("_") or "__" in node.arg.value or node.arg.value in _INTROSPECTION):
                raise SecurityError("TEMPLATE_ATTRIBUTE_FORBIDDEN")
        if isinstance(node, nodes.Filter) and node.name not in JINJA_FILTERS:
            raise SecurityError("TEMPLATE_FILTER_FORBIDDEN")
        if isinstance(node, nodes.Test) and node.name not in JINJA_TESTS:
            raise SecurityError("TEMPLATE_TEST_FORBIDDEN")


class _HTMLValidator(HTMLParser):
    def __init__(self, names: set[str] | None, template: bool) -> None:
        super().__init__(convert_charrefs=True)
        self.names, self.template = names, template
        self.stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in HTML_TAGS:
            raise SecurityError("HTML_TAG_FORBIDDEN")
        if tag == "form" and "form" in self.stack:
            raise SecurityError("HTML_NESTED_FORM")
        raw = self.get_starttag_text()
        assert raw is not None
        rest = raw[len(tag) + 1:]
        rest = re.sub(r"\s*/?>$", "", rest)
        cursor = 0
        while cursor < len(rest):
            match = _ATTRS.match(rest, cursor)
            if match is None:
                raise SecurityError("HTML_ATTRIBUTE_SYNTAX")
            cursor = match.end()
        if len({name for name, _ in attrs}) != len(attrs):
            raise SecurityError("HTML_DUPLICATE_ATTRIBUTE")
        attributes = dict(attrs)
        for name, value in attrs:
            if name not in HTML_ATTRIBUTES or name not in (_GLOBAL | _PER_TAG.get(tag, set())):
                raise SecurityError("HTML_ATTRIBUTE_FORBIDDEN")
            if value is None:
                if name not in _BOOLEAN:
                    raise SecurityError("HTML_ATTRIBUTE_VALUE")
                continue
            if any(ord(char) < 32 for char in value):
                raise SecurityError("HTML_ATTRIBUTE_VALUE")
            if self.template and _MARKER in value:
                if name not in {"id", "class", "for", "name", "value", "title", "placeholder", "min", "max", "maxlength", "step"}:
                    raise SecurityError("HTML_DYNAMIC_ATTRIBUTE_FORBIDDEN")
                continue
            if name == "name" and self.names is not None and value not in self.names:
                raise SecurityError("HTML_FORM_NAME_FORBIDDEN")
            if name == "action" and value != "/checkout":
                raise SecurityError("HTML_FORM_ACTION_FORBIDDEN")
            if name == "method" and value.upper() != "POST":
                raise SecurityError("HTML_FORM_METHOD_FORBIDDEN")
            if name == "href":
                allowed = {"/static/generated.css"} if tag == "link" else {
                    "/fallback/index", "/fallback/checkout", "/fallback/confirmation",
                }
                if value not in allowed:
                    raise SecurityError("HTML_URL_FORBIDDEN")
            if name == "rel" and (tag != "link" or value != "stylesheet"):
                raise SecurityError("HTML_LINK_FORBIDDEN")
            if name == "type" and value not in {"text", "number", "time", "submit", "button", "hidden"}:
                raise SecurityError("HTML_INPUT_TYPE_FORBIDDEN")
        if tag == "form" and (attributes.get("action") != "/checkout" or (attributes.get("method") or "").upper() != "POST"):
            raise SecurityError("HTML_FORM_CONTRACT")
        if tag == "link" and (attributes.get("rel") != "stylesheet" or attributes.get("href") != "/static/generated.css"):
            raise SecurityError("HTML_LINK_FORBIDDEN")
        if tag not in _VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if not self.stack or self.stack.pop() != tag:
            raise SecurityError("HTML_UNBALANCED_TAG")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _VOID:
            raise SecurityError("HTML_NONVOID_SELF_CLOSE")
        self.handle_starttag(tag, attrs)

    def handle_decl(self, decl: str) -> None:
        if decl.lower() != "doctype html":
            raise SecurityError("HTML_DECLARATION_FORBIDDEN")

    def handle_pi(self, data: str) -> None:
        raise SecurityError("HTML_PROCESSING_INSTRUCTION")

    def handle_comment(self, data: str) -> None:
        # A deliberately small subset avoids HTML4/HTML5 comment-tokenization
        # differences hiding active markup from this non-browser parser.
        raise SecurityError("HTML_COMMENT_FORBIDDEN")

    def unknown_decl(self, data: str) -> None:
        raise SecurityError("HTML_DECLARATION_FORBIDDEN")


def _validate_html(html: str, names: set[str] | None, template: bool) -> None:
    _text_limit(html, MAX_HTML_BYTES, "HTML_SIZE_OR_ENCODING")
    parser = _HTMLValidator(names, template)
    try:
        parser.feed(html)
        if parser.rawdata:
            raise SecurityError("HTML_SYNTAX")
        parser.close()
    except SecurityError:
        raise
    except (ValueError, AssertionError, RecursionError):
        raise SecurityError("HTML_SYNTAX") from None
    if parser.stack or parser.rawdata:
        raise SecurityError("HTML_UNBALANCED_TAG")


def check_template_html(source: str) -> None:
    validate_template_source(source)
    masked = _TOKEN.sub(lambda match: _MARKER if match[0].startswith("{{") else "", source)
    _validate_html(masked, None, True)


def sanitize_html(html: str, *, form_field_names: set[str]) -> str:
    """Reject-only sanitizer for already rendered HTML; preserve accepted bytes."""
    if not isinstance(form_field_names, set) or any(
        not isinstance(name, str) or re.fullmatch(r"[a-z][a-z0-9_]{0,100}", name) is None
        for name in form_field_names
    ):
        raise SecurityError("INVALID_FORM_NAME_ALLOWLIST")
    _validate_html(html, form_field_names, False)
    return html


def check_css_source(source: str) -> None:
    _text_limit(source, MAX_FILE_BYTES, "CSS_SIZE_OR_ENCODING")
    clean = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL).strip()
    if any(char in clean for char in "@\\<>()") or re.search(r"\b(?:url|expression|javascript)\b", clean, re.IGNORECASE):
        raise SecurityError("CSS_ACTIVE_CONTENT")
    position = 0
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", clean):
        if clean[position:match.start()].strip() or re.fullmatch(r"[a-zA-Z0-9#.*_\-\s,>:]+", match[1].strip()) is None:
            raise SecurityError("CSS_SYNTAX")
        for declaration in match[2].split(";"):
            if not declaration.strip():
                continue
            name, separator, value = declaration.partition(":")
            if not separator or name.strip().lower() not in CSS_PROPERTIES or re.fullmatch(r"[a-zA-Z0-9#.,%_\s\-]+", value.strip()) is None:
                raise SecurityError("CSS_PROPERTY_FORBIDDEN")
        position = match.end()
    if clean[position:].strip() or (clean and position == 0):
        raise SecurityError("CSS_SYNTAX")
