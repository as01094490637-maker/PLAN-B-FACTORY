"""Check the Phase 0 document handoff; never import application/generated code."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = (
    "AGENTS.md",
    "README.md",
    "docs/PRD.md",
    "docs/ARCHITECTURE.md",
    "docs/CONTRACTS.md",
    "docs/AGENT_ROLES.md",
    "docs/SECURITY.md",
    "docs/TEST_PLAN.md",
    "docs/DEMO_SCRIPT.md",
    "docs/EVALUATION.md",
    "docs/RUNBOOK.md",
    "docs/DECISIONS.md",
    "docs/IMPLEMENTATION_ROADMAP.md",
    "docs/RESEARCH_AUDIT.md",
    "docs/PHASE_1_PROMPT.md",
    "docs/VERIFICATION.md",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-design-only", action="store_true")
    args = parser.parse_args()
    errors: list[str] = []
    for name in REQUIRED:
        if not (ROOT / name).is_file():
            errors.append(f"missing document: {name}")
    docs = [ROOT / name for name in REQUIRED if (ROOT / name).is_file()]
    for path in docs:
        content = path.read_text(encoding="utf-8")
        if "\ufffd" in content:
            errors.append(f"replacement character: {path.relative_to(ROOT)}")
        if sum(line.startswith("```") for line in content.splitlines()) % 2:
            errors.append(f"unclosed code fence: {path.relative_to(ROOT)}")
        # Local document links only. Ignore inline/fenced code examples.
        prose = re.sub(r"```.*?```", "", content, flags=re.S)
        for target in re.findall(r"(?<!!)\[[^\]]+\]\(([^)]+)\)", prose):
            target = target.strip("<>").split("#", 1)[0]
            if not target or "://" in target or target.startswith("mailto:"):
                continue
            resolved = (path.parent / unquote(target)).resolve()
            if not resolved.is_relative_to(ROOT) or not resolved.exists():
                errors.append(f"broken/outside link: {path.relative_to(ROOT)} -> {target}")
    plan_path = ROOT / "docs/TEST_PLAN.md"
    test_ids: list[str] = []
    if plan_path.exists():
        test_ids = re.findall(
            r"^\| ((?:FLOW|GEN|SEC|DATA|AUTH|SYNC|EVAL|REL|APR)-\d+) \|",
            plan_path.read_text(encoding="utf-8"),
            re.M,
        )
        if len(test_ids) < 20 or len(test_ids) != len(set(test_ids)):
            errors.append(f"test case IDs missing/duplicate: count={len(test_ids)}")
    roadmap_path = ROOT / "docs/IMPLEMENTATION_ROADMAP.md"
    if roadmap_path.exists():
        roadmap = roadmap_path.read_text(encoding="utf-8")
        for phase in range(11):
            if not re.search(rf"^## Phase {phase}\b", roadmap, re.M):
                errors.append(f"roadmap missing Phase {phase}")
    if args.require_design_only:
        for dirname in ("apps", "packages"):
            runtime_files = [
                p for p in (ROOT / dirname).rglob("*") if p.is_file() and p.name != ".gitkeep"
            ]
            if runtime_files:
                errors.append(f"runtime implementation exists: {dirname}")
        for name in ("pyproject.toml", "compose.yaml"):
            if (ROOT / name).exists():
                errors.append(f"Phase 1 config already exists: {name}")
    print(f"documents_checked={len(docs)}")
    print(f"test_case_ids={len(test_ids)} unique={len(set(test_ids))}")
    print("scope=document structure and references; runtime tests NOT executed")
    for error in errors:
        print(f"ERROR: {error}")
    print(f"phase0_document_check={'PASS' if not errors else 'FAIL'}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
