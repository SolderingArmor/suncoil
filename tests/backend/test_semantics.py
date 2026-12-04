"""Compiled programs agree with Python: tests/backend/programs/semantics.py
run in LiteSVM, compared with the same operations evaluated by CPython."""

from __future__ import annotations

import itertools
import random
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from solders.instruction import Instruction
from solders.keypair import Keypair
from svm import Env, Program, custom_error, error_name, ok

from suncoil.compiler.types import INT_TYPES, IntType

PROGRAM = Path(__file__).resolve().parent / "programs/semantics.py"

OPS: list[Callable[[int, int], int]] = [
    lambda a, b: a + b,
    lambda a, b: a - b,
    lambda a, b: a * b,
    lambda a, b: a // b,
    lambda a, b: a % b,
    lambda a, b: -a,
]


class Semantics(Env):
    def __init__(self, program: Program) -> None:
        super().__init__(program)
        self.results = Keypair()
        ok(self.send(self.p.ix("create", {"owner": self.payer.pubkey(), "results": self.results.pubkey()}),
                     self.payer, self.results))

    def run(self, name: str, **args: Any) -> Any:
        return self.send(self.p.ix(name, {"results": self.results.pubkey()}, **args))

    def get(self, field: str) -> Any:
        return self.state("Results", self.results.pubkey())[field]


@pytest.fixture(scope="module")
def env(compiled: Callable[[Path], Program]) -> Semantics:
    # One environment for the module: every case overwrites the fields it checks.
    return Semantics(compiled(PROGRAM))


def edges(t: IntType) -> list[int]:
    return sorted({t.min, t.min + 1, -7 if t.signed else 3, -1 if t.signed else 2, 0, 1, 7, t.max - 1, t.max})


def expected(op: int, a: int, b: int, t: IntType) -> int | None:
    """Python's result, or None if the compiled program must abort."""
    if op in (3, 4) and b == 0:
        return None
    v = OPS[op](a, b)
    return v if t.fits(v) else None


def check(env: Semantics, ix: str, field: str, t: IntType, op: int, a: int, b: int) -> None:
    res = env.run(ix, op=op, a=a, b=b)
    want = expected(op, a, b, t)
    if want is None:
        assert error_name(res).endswith("ArithmeticOverflow"), (ix, op, a, b)
    else:
        ok(res)
        assert env.get(field) == want, (ix, op, a, b)


@pytest.mark.parametrize(("ix", "field", "type_name", "ops"), [
    ("calc_i8", "narrow", "i8", range(6)),
    ("calc_i64", "wide", "i64", range(6)),
    ("calc_u8", "small", "u8", range(5)),
])
def test_arithmetic_edges(env: Semantics, ix: str, field: str, type_name: str, ops: range) -> None:
    t = INT_TYPES[type_name]
    for op, a, b in itertools.product(ops, edges(t), edges(t)):
        check(env, ix, field, t, op, a, b)


def test_arithmetic_random(env: Semantics) -> None:
    rng = random.Random(1)
    for _ in range(300):
        t = INT_TYPES["i64"]
        bits = rng.choice([4, 16, 33, 63])
        a, b = (rng.randint(-(1 << bits), (1 << bits) - 1) for _ in range(2))
        check(env, "calc_i64", "wide", t, rng.randrange(6), a, b)


@pytest.mark.parametrize("v", [0, 1, 255, 256, -1, -(2**63), 2**63 - 1])
def test_checked_conversion(env: Semantics, v: int) -> None:
    res = env.run("convert", v=v)
    if 0 <= v <= 255:
        ok(res)
        assert (env.get("small"), env.get("wide")) == (v, v * 2)
    else:
        assert custom_error(res) == 4102


@pytest.mark.parametrize(("a", "b", "f"), list(itertools.product([0, 100, 101], [0, 101], [False, True])))
def test_logic(env: Semantics, a: int, b: int, f: bool) -> None:
    ok(env.run("logic", a=a, b=b, f=f))
    total = a if f else b
    assert env.get("flag") == (total > 100 and not f or a == b)
    assert env.get("last") == total


@pytest.mark.parametrize(("x", "stored"), [(5, 0), (10, 0), (11, 11)])
def test_return_still_stores(env: Semantics, x: int, stored: int) -> None:
    ok(env.run("early_return", x=x))
    assert env.get("last") == stored


def test_require_user_error(env: Semantics) -> None:
    ok(env.run("early_return", x=20))
    ok(env.send(env.p.ix("guarded", {"owner": env.payer.pubkey(), "results": env.results.pubkey()})))
    assert env.get("last") == 21
    other = env.funded()
    res = env.send(env.p.ix("guarded", {"owner": other.pubkey(), "results": env.results.pubkey()}), other)
    assert custom_error(res) == 6000
    assert env.get("last") == 21


def test_duplicate_account_rejected(env: Semantics) -> None:
    r = env.results.pubkey()
    assert custom_error(env.send(env.p.ix("copy", {"source": r, "target": r}))) == 2040


def test_copy_between_accounts(env: Semantics) -> None:
    second = Keypair()
    ok(env.send(env.p.ix("create", {"owner": env.payer.pubkey(), "results": second.pubkey()}), env.payer, second))
    ok(env.run("early_return", x=42))
    ok(env.send(env.p.ix("copy", {"source": env.results.pubkey(), "target": second.pubkey()})))
    assert env.state("Results", second.pubkey())["last"] == 42


def test_invalid_bool_argument(env: Semantics) -> None:
    i = env.p.ix("logic", {"results": env.results.pubkey()}, a=1, b=2, f=True)
    data = bytes(i.data)[:-1] + b"\x02"
    assert custom_error(env.send(Instruction(env.p.program_id, data, i.accounts))) == 102


def test_invalid_bool_in_account(env: Semantics) -> None:
    fake = Keypair().pubkey()
    raw = bytearray(env.p.raw("Results", owner=env.payer.pubkey()))
    flag = env.p.account_def("Results").field("flag")
    assert flag is not None
    raw[flag.offset] = 2
    env.plant(fake, env.p.program_id, bytes(raw))
    assert custom_error(env.send(env.p.ix("early_return", {"results": fake}, x=1))) == 3003
