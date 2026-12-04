"""Build test programs once per session with cargo build-sbf.

Crates go to ``target/test-programs/<name>`` (ignored by git) so repeated
runs build incrementally. Tests are skipped when cargo-build-sbf is not
installed.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

import pytest
from solders.pubkey import Pubkey
from svm import Program

from suncoil.compiler.build import build, find_cargo_build_sbf
from suncoil.compiler.frontend import compile_file

ROOT = Path(__file__).resolve().parents[2]
BUILD_DIR = ROOT / "target" / "test-programs"

_built: dict[Path, Program] = {}


@pytest.fixture(scope="session")
def compiled() -> Callable[[Path], Program]:
    if find_cargo_build_sbf() is None:
        pytest.skip("cargo-build-sbf not installed")

    def get(path: Path) -> Program:
        if path not in _built:
            program = compile_file(path)
            result = build(program, path.read_text(), path.name, BUILD_DIR / program.name, quiet=True)
            program_id = Pubkey(hashlib.sha256(f"suncoil-test:{program.name}".encode()).digest())
            _built[path] = Program(program, result.so_path, program_id)
        return _built[path]

    return get
