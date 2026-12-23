"""Compiled programs agree with Python: tests/backend/programs/semantics.py
run in LiteSVM, compared with the same operations evaluated by CPython."""

from __future__ import annotations

import itertools
import random
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from helpers import PROGRAMS, fails, tamper

from suncoil.client import Keypair, LocalChain
from suncoil.compiler.types import INT_TYPES, IntType

OPS: list[Callable[[int, int], int]] = [
    lambda a, b: a + b,
    lambda a, b: a - b,
    lambda a, b: a * b,
    lambda a, b: a // b,
    lambda a, b: a % b,
    lambda a, b: -a,
]


class Semantics:
    """The program with one ``Results`` account, which every case overwrites."""

    def __init__(self) -> None:
        self.chain = LocalChain()
        self.program = self.chain.load(PROGRAMS / "semantics.py")
        self.owner = self.chain.wallet()
        self.results = Keypair()
        self.program.create(owner=self.owner, results=self.results)

    def run(self, name: str, **args: Any) -> None:
        getattr(self.program, name)(results=self.results, **args)

    def get(self, field: str) -> Any:
        return self.program.Results.at(self.results)[field]


@pytest.fixture(scope="module")
def env() -> Semantics:
    return Semantics()


def edges(t: IntType) -> list[int]:
    return sorted({t.min, t.min + 1, -7 if t.signed else 3, -1 if t.signed else 2, 0, 1, 7, t.max - 1, t.max})


def expected(op: int, a: int, b: int, t: IntType) -> int | None:
    """Python's result, or None if the compiled program must abort."""
    if op in (3, 4) and b == 0:
        return None
    v = OPS[op](a, b)
    return v if t.fits(v) else None


def check(env: Semantics, ix: str, field: str, t: IntType, op: int, a: int, b: int) -> None:
    want = expected(op=op, a=a, b=b, t=t)
    if want is None:
        with fails(code=None, message="arithmetic overflow, or division by zero"):
            env.run(name=ix, op=op, a=a, b=b)
    else:
        env.run(name=ix, op=op, a=a, b=b)
        assert env.get(field) == want, (ix, op, a, b)


@pytest.mark.parametrize(argnames=("ix", "field", "type_name", "ops"), argvalues=[
    ("calc_i8", "narrow", "i8", range(6)),
    ("calc_i64", "wide", "i64", range(6)),
    ("calc_u8", "small", "u8", range(5)),
])
def test_arithmetic_edges(env: Semantics, ix: str, field: str, type_name: str, ops: range) -> None:
    t = INT_TYPES[type_name]
    for op, a, b in itertools.product(ops, edges(t), edges(t)):
        check(env=env, ix=ix, field=field, t=t, op=op, a=a, b=b)


def test_arithmetic_random(env: Semantics) -> None:
    rng = random.Random(1)
    for _ in range(300):
        t = INT_TYPES["i64"]
        bits = rng.choice([4, 16, 33, 63])
        a, b = (rng.randint(a=-(1 << bits), b=(1 << bits) - 1) for _ in range(2))
        check(env=env, ix="calc_i64", field="wide", t=t, op=rng.randrange(6), a=a, b=b)


@pytest.mark.parametrize(argnames="v", argvalues=[0, 1, 255, 256, -1, -(2**63), 2**63 - 1])
def test_checked_conversion(env: Semantics, v: int) -> None:
    if 0 <= v <= 255:
        env.run(name="convert", v=v)
        assert (env.get("small"), env.get("wide")) == (v, v * 2)
    else:
        with fails(4102):
            env.run(name="convert", v=v)


@pytest.mark.parametrize(argnames=("a", "b", "f"),
                         argvalues=list(itertools.product([0, 100, 101], [0, 101], [False, True])))
def test_logic(env: Semantics, a: int, b: int, f: bool) -> None:
    env.run(name="logic", a=a, b=b, f=f)
    total = a if f else b
    assert env.get("flag") == (total > 100 and not f or a == b)
    assert env.get("last") == total


@pytest.mark.parametrize(argnames=("x", "stored"), argvalues=[(5, 0), (10, 0), (11, 11)])
def test_return_still_stores(env: Semantics, x: int, stored: int) -> None:
    env.run(name="early_return", x=x)
    assert env.get("last") == stored


def test_require_user_error(env: Semantics) -> None:
    env.run(name="early_return", x=20)
    env.run(name="guarded", owner=env.owner)
    assert env.get("last") == 21
    with fails(code=6000, message="not the owner"):
        env.run(name="guarded", owner=env.chain.wallet())
    assert env.get("last") == 21


def test_copy_between_accounts(env: Semantics) -> None:
    second = Keypair()
    env.program.create(owner=env.owner, results=second)
    env.run(name="early_return", x=42)
    env.program.copy(source=env.results, target=second)
    assert env.program.Results.at(second).last == 42
    with fails(code=2040, message="accounts `source` and `target`: the same account was passed twice"):
        env.program.copy(source=second, target=second)


def test_invalid_bools(env: Semantics) -> None:
    instruction = env.program.logic.instruction(results=env.results, a=1, b=2, f=True)
    with fails(102):
        env.chain.send(replace(instruction, data=instruction.data[:-1] + b"\x02"))
    fake = Keypair().address
    flag = 8 + 32 + 8 + 1 + 1
    tamper(chain=env.chain, address=env.results.address, change=lambda data: data[:flag] + b"\x02" + data[flag + 1:],
           target=fake)
    with fails(3003):
        env.program.early_return(results=fake, x=1)


def test_division_stays_behind_its_condition(chain: LocalChain) -> None:
    """The code generator would move it in front of the loop (``rt::divisor``)."""
    program = chain.load(PROGRAMS / "unused_division.py")
    user = chain.wallet()
    unused, used = Keypair(), Keypair()
    program.create(user=user, state=unused, flag=False)
    program.create(user=user, state=used, flag=True)

    program.scale(state=unused, x=0)
    assert program.State.at(unused).text == "1-False" * 4
    with fails(code=None, message="division by zero"):
        program.scale(state=used, x=0)
    program.scale(state=used, x=3)
