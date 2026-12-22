"""The compiled program does what Python does: random programs run as both.

More programs: ``SUNCOIL_FUZZ=100-200 uv run pytest tests/backend/test_differential.py``.
A program that fails is kept, and its path is in the message."""

from __future__ import annotations

import os
import random
from collections import Counter
from pathlib import Path

import pytest
from differential import RANGES, Model, Writer, plain

from suncoil.client import Keypair, LocalChain, TransactionFailed
from suncoil.compiler.diagnostics import CompileError
from suncoil.compiler.frontend import compile_source

FUNCTIONS = 40
CALLS = 12
EXPECTED = {
    "SC0306",  # a constant is out of range
    "SC0308",  # a constant calculation fails
    "SC0411",  # a change that Python would show elsewhere
    "SC0420",  # changes a list inside of a loop over it
    "SC0422",  # reads a copy whose original has changed
}
"""Reasons to reject a function. Any other error is a mistake in the compiler
or in the writer."""


def seeds() -> range:
    first, _, last = os.environ.get("SUNCOIL_FUZZ", "0-2").partition("-")
    return range(int(first), int(last or first) + 1)


def accepted(source: str) -> tuple[str, Counter[str]]:
    """The program without the functions that the compiler rejects."""
    head, *functions = source.split("\n@instruction\ndef run_")
    rejected: Counter[str] = Counter()
    while True:
        text = "\n@instruction\ndef run_".join([head, *functions])
        try:
            compile_source(text)
            return text, rejected
        except CompileError as error:
            unexpected = [d for d in error.diagnostics if d.code not in EXPECTED]
            assert not unexpected, "\n\n".join(d.render("program.py", text) for d in unexpected[:5])
            starts = [i for i, line in enumerate(text.splitlines(), 1) if line.startswith("def run_")]
            broken = {sum(start <= d.span.line for start in starts) - 1 for d in error.diagnostics}
            rejected.update({d.code for d in error.diagnostics})
            functions = [function for i, function in enumerate(functions) if i not in broken]


def argument(rng: random.Random, type_name: str) -> int:
    low, high = RANGES[type_name]
    return rng.choice([low, high, 0, 1, 2, 3, 5, 9, 200, rng.randrange(low, high + 1)])


@pytest.mark.parametrize("seed", seeds())
def test_like_python(chain: LocalChain, tmp_path: Path, seed: int) -> None:
    source, _ = accepted(Writer(seed).program(FUNCTIONS))
    path = tmp_path / f"random_{seed}.py"
    path.write_text(source, encoding="utf-8")
    program, model, state = chain.load(path), Model(source), Keypair()
    program.create(payer=chain.wallet(), state=state)
    names = [line.removeprefix("def ").partition("(")[0] for line in source.splitlines() if line.startswith("def run_")]
    rng = random.Random(seed)
    results = Counter[str]()
    calls = [name for i, name in enumerate(names * CALLS) for name in (["fill", name] if i % 4 == 0 else [name])]
    for name in calls:
        x, y, z = (argument(rng, t) for t in ("u64", "i64", "u8"))
        expected = model.run(name, x, y, z)
        reason = "worked"
        try:
            found = getattr(program, name)(state=state, x=x, y=y, z=z).returned
        except TransactionFailed as failure:
            assert "the program crashed" not in str(failure), f"{path}: {name}: {failure}"
            found, reason = None, str(failure).partition("\n")[0]
        chain.advance(slots=1)
        if name != "fill":
            results["failed" if found is None else "worked"] += 1
        call = f"{path}: {name}(x={x}, y={y}, z={z}): {reason}"
        assert found == expected, call
        on_chain, in_python = dict(program.State.at(state)), plain(model.state)
        differences = {key: (on_chain[key], in_python[key]) for key in in_python if on_chain[key] != in_python[key]}
        assert not differences, call
        model.separate()
    print(f"{len(names)} functions, {dict(results)}")
    assert results["worked"] > 50
