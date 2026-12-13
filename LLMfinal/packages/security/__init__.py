"""Fixed source checks and reject-only HTML sanitization; never a behavior proof."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Literal

from .html_policy import CSP as CSP
from .html_policy import sanitize_html as sanitize_html
from .html_policy import validate_template_source as validate_template_source
from .policy import POLICY_VERSION as POLICY_VERSION
from .policy import REQUIRED_CHECK_IDS as REQUIRED_CHECK_IDS
from .policy import SecurityError as SecurityError
from .policy import policy_sha256 as policy_sha256

if TYPE_CHECKING:
    from packages.contracts.models import RecoverySpec, SecurityCheck


def scan_candidate(files: Mapping[str, bytes], spec: RecoverySpec) -> list[SecurityCheck]:
    from .scanner import scan_candidate as scan

    return scan(files, spec)


def check_python_source(source: str, role: Literal["routes", "validation"]) -> None:
    from .scanner import check_python_source as check

    check(source, role)
