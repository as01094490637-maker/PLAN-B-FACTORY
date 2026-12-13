"""Malicious source strings are parsed only; no Docker, render, import or execution."""

from __future__ import annotations

import pytest

from packages.security import (
    SecurityError,
    check_python_source,
    sanitize_html,
    validate_template_source,
)
from packages.security.html_policy import check_css_source, check_template_html

pytestmark = pytest.mark.phase5


@pytest.mark.parametrize("body", [
    "import os\ndef handle(request):\n    return {}",
    "import socket\ndef handle(request):\n    return {}",
    "import subprocess\ndef handle(request):\n    return {}",
    "from json import __builtins__\ndef handle(request):\n    return {}",
    "from json import *\ndef handle(request):\n    return {}",
    "def handle(request):\n    return eval('1')",
    "def handle(request):\n    return exec('pass')",
    "def handle(request):\n    return compile('pass', 'x', 'exec')",
    "def handle(request):\n    return open('/etc/passwd').read()",
    "def handle(request):\n    return __import__('os')",
    "def handle(request):\n    return request.__class__",
    "def handle(request):\n    return getattr(request, '__class__')",
    "def handle(request):\n    return globals()",
    "def handle(request):\n    return '{0.__class__}'.format(request)",
    "def handle(request):\n    return '{x}'.format_map(request)",
    "def handle(request):\n    return request['callable']()",
    "def handle(request):\n    while True:\n        pass",
    "def handle(request):\n    return (lambda: 1)()",
    "class Attack:\n    pass\ndef handle(request):\n    return {}",
    "@decorator\ndef handle(request):\n    return {}",
    "print('top level')\ndef handle(request):\n    return {}",
    "state = dict()\ndef handle(request):\n    return {}",
    "def helper():\n    return 1\ndef handle(request: helper()):\n    return {}",
    "def helper():\n    return 1\ndef handle(request) -> helper():\n    return {}",
    "def helper():\n    return 1\nvalue: helper() = 1\ndef handle(request):\n    return {}",
    "def handle(request):\n    return 1.5",
    "# coding: unicode_escape\ndef handle(request):\n    return {}",
    "# coding: latin-1\ndef handle(request):\n    return {}",
    "# coding: unknown_encoding\ndef handle(request):\n    return {}",
])
def test_python_capability_and_execution_bypasses_reject(body: str) -> None:
    with pytest.raises(SecurityError):
        check_python_source(body, "routes")


@pytest.mark.parametrize("source", [
    "{{ cycler.__init__.__globals__ }}", "{{ value['__class__'] }}", "{{ value|safe }}",
    "{{ value|attr('x') }}", "{{ value|format }}", "{{ value() }}",
    "{% include 'elsewhere.html' %}", "{% extends 'base.html' %}",
    "{% import 'other.html' as x %}", "{% macro invoke() %}x{% endmacro %}",
    "{% set x = 1 %}", "{{ value|map(attribute='__class__') }}",
    "{{ value.mro }}", "{{ loop.cycle }}", "{{ value.format }}",
])
def test_template_capability_bypasses_reject(source: str) -> None:
    with pytest.raises(SecurityError):
        validate_template_source(source)


@pytest.mark.parametrize("html", [
    "<script>alert(1)</script>", '<p onclick="do()">x</p>', '<iframe src="/admin"></iframe>',
    '<meta http-equiv="refresh" content="0;url=/admin">', '<img src="https://example.invalid/a">',
    '<a href="javascript&#58;alert(1)">x</a>', '<a href="//example.invalid">x</a>',
    '<form action="https://example.invalid" method="POST"></form>',
    '<form action="/checkout" method="GET"></form>', '<form action="/checkout"></form>',
    '<button formaction="/admin">x</button>', '<p style="background:url(x)">x</p>',
    '<link rel="stylesheet" href="https://example.invalid/x.css">',
    '<input name="pickup_time" name="admin" type="text">', '<input name=pickup_time>',
    '<svg><script>x</script></svg>', '<object data="/admin"></object>',
    '<p title="x" onerror="attack">x</p>', '<form action="/checkout" method="POST"/>',
    '<input type="image" name="pickup_time">', '<div><p>x</div>',
    '<form action="/checkout" method="POST"><form action="/checkout" method="POST"></form></form>',
    '<!--[if IE]><script>x</script><![endif]-->',
    '<!--><script>x</script>-->', '<!-- benign comment -->', '<p title="unfinished',
    '<!-- unfinished',
])
def test_rendered_html_active_content_and_ambiguous_forms_reject(html: str) -> None:
    with pytest.raises(SecurityError):
        sanitize_html(html, form_field_names={"pickup_time"})


@pytest.mark.parametrize("source", [
    '<form action="{{ destination }}" method="POST"></form>',
    '<a href="{{ destination }}">x</a>',
    '{% if false %}<script>x</script>{% endif %}',
    '<input name="{{ name }}" onfocus="attack">',
])
def test_template_html_gate_does_not_need_to_render_to_find_unsafe_markup(source: str) -> None:
    with pytest.raises(SecurityError):
        check_template_html(source)


@pytest.mark.parametrize("css", [
    "@import 'https://example.invalid/x';", "p { background: url(https://example.invalid); }",
    "p { background: u\\72l(x); }", "p { color: expression(attack); }",
    "p { background: u/**/rl(x); }", "p { behavior: attack; }",
    "p { color: black; } </style><script>x</script>", "p { color: red",
])
def test_css_network_escape_and_unsupported_declarations_reject(css: str) -> None:
    with pytest.raises(SecurityError):
        check_css_source(css)
