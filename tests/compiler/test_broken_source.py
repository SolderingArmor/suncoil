"""Whatever people write, the compiler answers with errors that say where, or
with a program. It never fails itself.

``SUNCOIL_BROKEN=5000-5999 uv run pytest tests/compiler/test_broken_source.py``
tries other random damages."""

from __future__ import annotations

import os
import random
import warnings

import pytest
from broken_source import damaged_text, damaged_tree
from golden_files import PROGRAMS

from suncoil.compiler.diagnostics import CompileError
from suncoil.compiler.frontend import compile_source
from suncoil.compiler.idl import generate_idl
from suncoil.compiler.rust import generate

PARTS = 4


def seeds() -> range:
    first, _, last = os.environ.get(key="SUNCOIL_BROKEN", default="0-399").partition("-")
    return range(int(first), int(last or first) + 1)


@pytest.mark.parametrize(argnames="part", argvalues=range(PARTS))
def test_damaged_programs(part: int) -> None:
    sources = [(path.name, path.read_text(encoding="utf-8")) for path in PROGRAMS]
    for seed in seeds()[part::PARTS]:
        rng = random.Random(seed)
        name, source = rng.choice(sources)
        text = damaged_text(source=source, rng=rng) if seed % 3 == 0 else damaged_tree(source=source, rng=rng)
        if text is None:
            continue
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # Python warns about `5 is 5`
                program = compile_source(source=text, path=name)
            generate(program)
            generate_idl(program=program, address="1" * 32)
        except CompileError as error:
            assert error.diagnostics and error.render(), f"seed {seed}"
            assert all(found.message for found in error.diagnostics), f"seed {seed}"
        except Exception as error:
            raise AssertionError(f"the compiler failed for {name} with seed {seed}") from error


HALF_BROKEN = [
    # The error is in the declaration; its uses are not reported again.
    ("def helper(n: u64) -> print:\n    return n", "x = helper(5) + 1"),
    ("def helper(n: u64) -> nothing:\n    return n", "helper(5)"),
    ("@struct\nclass One:\n    a: u64\n    @property\n    def b(self) -> None:\n        return", "x: u64 = One(5).b"),
    ("@struct\nclass Pair:\n    a: nothing", "x = Pair(5).a\nprint(x)"),
]


@pytest.mark.parametrize(argnames="declaration, use", argvalues=HALF_BROKEN)
def test_errors_in_a_declaration(declaration: str, use: str) -> None:
    body = "\n".join(f"    {line}" for line in use.splitlines())
    source = f"from suncoil import Signer, instruction, struct, u64\n{declaration}\n@instruction\ndef f(s: Signer) -> None:\n{body}\n"
    with pytest.raises(CompileError):
        compile_source(source=source, path="test.py")
