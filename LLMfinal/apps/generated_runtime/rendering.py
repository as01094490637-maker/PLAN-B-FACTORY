"""Container-only verified-template rendering; policy AST checks are safe on the host."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jinja2 import DictLoader, StrictUndefined
from jinja2.exceptions import SecurityError as JinjaSecurityError
from jinja2.runtime import LoopContext
from jinja2.sandbox import ImmutableSandboxedEnvironment

from packages.security.policy import JINJA_LOOP_ATTRIBUTES


def require_isolated_runtime() -> None:
    """Prevent accidental host execution; Docker isolation itself is enforced by the broker."""
    if sys.platform != "linux" or os.getuid() != 10001 or not Path("/.dockerenv").is_file():
        raise RuntimeError("WORKER_CONTAINER_REQUIRED")


def _public_key(value: Any) -> bool:
    return not isinstance(value, str) or (not value.startswith("_") and "__" not in value)


class RestrictedEnvironment(ImmutableSandboxedEnvironment):
    def is_safe_attribute(self, obj: Any, attr: str, value: Any) -> bool:
        return isinstance(obj, LoopContext) and attr in JINJA_LOOP_ATTRIBUTES

    def is_safe_callable(self, obj: Any) -> bool:
        return False

    def getattr(self, obj: Any, attribute: str) -> Any:
        if not _public_key(attribute):
            raise JinjaSecurityError("private attributes are forbidden")
        if type(obj) is dict:
            try:
                return obj[attribute]
            except KeyError:
                return self.undefined(obj=obj, name=attribute)
        if isinstance(obj, LoopContext) and attribute in JINJA_LOOP_ATTRIBUTES:
            return getattr(obj, attribute)
        return self.undefined(obj=obj, name=attribute)

    def getitem(self, obj: Any, argument: Any) -> Any:
        if not _public_key(argument):
            raise JinjaSecurityError("private keys are forbidden")
        if type(obj) not in {dict, list, str}:
            return self.undefined(obj=obj, name=argument)
        try:
            return obj[argument]
        except (KeyError, IndexError, TypeError):
            return self.undefined(obj=obj, name=argument)


def make_environment(templates: Mapping[str, str]) -> RestrictedEnvironment:
    # Import trusted policy lazily; constructing this environment does not compile/render source.
    from packages.security.policy import JINJA_FILTERS, JINJA_TESTS

    environment = RestrictedEnvironment(
        loader=DictLoader(dict(templates)),
        autoescape=True,
        undefined=StrictUndefined,
        enable_async=False,
        cache_size=0,
        auto_reload=False,
    )
    environment.globals.clear()
    environment.filters = {name: environment.filters[name] for name in JINJA_FILTERS}
    environment.tests = {name: environment.tests[name] for name in JINJA_TESTS}
    return environment


def render_verified_template(
    template_id: str,
    templates: Mapping[str, str],
    context: Mapping[str, Any],
    *,
    form_field_names: set[str],
    max_bytes: int,
) -> str:
    require_isolated_runtime()
    from packages.security.html_policy import sanitize_html, validate_template_source

    for source in templates.values():
        validate_template_source(source)
    environment = make_environment(templates)
    chunks: list[str] = []
    size = 0
    for chunk in environment.get_template(template_id).generate(dict(context)):
        size += len(chunk.encode("utf-8"))
        if size > max_bytes:
            raise RuntimeError("WORKER_RENDER_SIZE_LIMIT")
        chunks.append(chunk)
    html = "".join(chunks)
    if sanitize_html(html, form_field_names=form_field_names) != html:
        raise RuntimeError("WORKER_HTML_POLICY_CHANGED")
    return html
