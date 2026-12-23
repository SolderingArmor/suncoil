"""Builds the test programs once per run, several at a time.

Unchanged programs are not built again (see ``compiler.build``). Tests are
skipped when cargo-build-sbf is not installed.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from suncoil.compiler.build import build, find_cargo_build_sbf, output_folder
from suncoil.compiler.frontend import compile_file

ROOT = Path(__file__).resolve().parents[2]
PROGRAMS = Path(__file__).resolve().parent / "programs"
BUILDS_AT_ONCE = 4


def program_files() -> list[Path]:
    """Files with instructions; the others are imported by them."""
    files = [*sorted((ROOT / "examples").glob("*.py")), *sorted(PROGRAMS.glob("*.py"))]
    return [f for f in files if "@instruction" in f.read_text(encoding="utf-8")]


@pytest.fixture(scope="session", autouse=True)
def built_programs() -> None:
    if find_cargo_build_sbf() is None:
        pytest.skip("cargo-build-sbf not installed")

    def build_one(path: Path) -> None:
        build(program=compile_file(path), out=output_folder(path))

    with ThreadPoolExecutor(BUILDS_AT_ONCE) as pool:
        list(pool.map(build_one, program_files()))
