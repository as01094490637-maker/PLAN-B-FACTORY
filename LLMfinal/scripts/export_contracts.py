"""Export/check fixed trusted contracts. Does not load or execute generated output."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from packages.contracts.export import exported_files  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="fail on missing, changed or stale export"
    )
    args = parser.parse_args()
    directory = ROOT / "packages" / "contracts"
    expected = exported_files()
    if args.check:
        actual = {f"schemas/{path.name}" for path in (directory / "schemas").glob("*.json")}
        actual |= {path.name for path in directory.glob("*.json")}
        missing = sorted(set(expected) - actual)
        stale = sorted(actual - set(expected))
        changed = sorted(
            name
            for name, content in expected.items()
            if name in actual and (directory / name).read_text(encoding="utf-8") != content
        )
        if missing or stale or changed:
            print(f"contract_export=FAIL missing={missing} stale={stale} changed={changed}")
            return 1
        print(f"contract_export=PASS files={len(expected)}")
        return 0
    (directory / "schemas").mkdir(parents=True, exist_ok=True)
    actual = {f"schemas/{p.name}" for p in (directory / "schemas").glob("*.json")}
    actual |= {p.name for p in directory.glob("*.json")}
    stale = actual - set(expected)
    if stale:
        print(f"stale exports require explicit review/removal: {sorted(stale)}")
        return 1
    for name, content in expected.items():
        (directory / name).write_text(content, encoding="utf-8", newline="\n")
    print(f"contract_export=WRITTEN files={len(expected)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
