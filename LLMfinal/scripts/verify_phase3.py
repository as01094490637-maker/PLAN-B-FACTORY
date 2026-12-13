"""Run Phase 2 prerequisites and the real Phase 3 monitor in one isolated fixture."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.verify_phase2 import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(phase3=True))
