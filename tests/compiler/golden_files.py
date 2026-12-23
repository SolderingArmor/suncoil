"""Expected compiler output, kept in ``golden/`` so changes show up in a diff.

Run ``SUNCOIL_UPDATE_GOLDEN=1 uv run pytest tests/compiler`` to accept the
current output, then review the diff.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = Path(__file__).resolve().parent / "golden"
UPDATE = "SUNCOIL_UPDATE_GOLDEN" in os.environ

EXAMPLES = sorted((ROOT / "examples").glob("*.py"))
# Examples, plus test programs whose generated code is worth reviewing in a diff.
PROGRAMS = [*EXAMPLES, *(ROOT / "tests/backend/programs" / name for name in ("language.py", "pdas.py", "tokens.py"))]


def check_golden(name: str, text: str) -> None:
    """``text`` must be the content of the golden file ``name``."""
    path = GOLDEN / name
    if UPDATE:
        path.write_text(data=text, encoding="utf-8")
    assert path.exists(), f"missing {path}; see {Path(__file__).name}"
    assert text == path.read_text(encoding="utf-8")
