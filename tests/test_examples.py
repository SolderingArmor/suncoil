"""Examples and test programs are valid Python: they import, run their
definitions under CPython, and pass mypy --strict unchanged."""

from __future__ import annotations

import os
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

from suncoil.compiler.cli import main

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = sorted((ROOT / "examples").glob("*.py"))
PROGRAMS = EXAMPLES + sorted((ROOT / "tests/backend/programs").glob("*.py"))


@pytest.mark.parametrize(argnames="path", argvalues=PROGRAMS, ids=[p.stem for p in PROGRAMS])
def test_example_imports(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(path.parent)  # as if it was run from its folder
    runpy.run_path(str(path))


def test_seeds_run_in_cpython() -> None:
    # ADR 0003: seeds() is ordinary Python, so clients can compute addresses with it.
    ns = runpy.run_path(str(ROOT / "tests/backend/programs/pdas.py"))
    vault = object.__new__(ns["Vault"])
    vault.owner, vault.id = b"\x01" * 32, 7
    assert vault.seeds() == ("vault", b"\x01" * 32, 7)


def test_examples_pass_mypy_strict() -> None:
    r = subprocess.run(
        args=[sys.executable, "-m", "mypy", "--strict", *map(str, PROGRAMS)],
        capture_output=True, text=True, cwd=ROOT,
        env={**os.environ, "MYPYPATH": str(ROOT / "tests/backend/programs")},
    )
    assert r.returncode == 0, r.stdout + r.stderr


def test_cli_check_ok(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", str(ROOT / "examples/counter.py")]) == 0
    assert "ok (2 instructions" in capsys.readouterr().out


def test_cli_check_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text("from suncoil import instruction, Signer\n@instruction\ndef f(s: Signer) -> None:\n    x = 5\n")
    assert main(["check", str(bad)]) == 1
    err = capsys.readouterr().err
    assert "error[SC0307]: cannot infer the integer type of `x`" in err
    assert "= help: annotate it, e.g. `x: u64 = 5`" in err
    assert "1 error(s)" in err


def test_cli_missing_file(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", "/nonexistent/x.py"]) == 2
