"""Programs the front end rejects: one case per diagnostic, with its code,
message and location."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from suncoil.compiler import frontend
from suncoil.compiler.diagnostics import CompileError, Diagnostic
from suncoil.compiler.frontend import compile_file, compile_source
from suncoil.compiler.rust import generate

HEADER = ("from suncoil import *\n").replace("*", ", ".join([
    "Address", "AnyAccount", "At", "Exactly", "Init", "InitIfNeeded", "Max", "Mint", "Mut", "Payer", "Program", "Seed", "Signer",
    "TokenAccount", "Transaction", "Wallet", "account", "address_of", "close_account", "create_account", "create_mint", "emit", "event", "find_address", "i64",
    "instruction", "invoke", "lamports_of", "mul_div", "raw", "read", "require", "rust", "sha256", "struct", "transfer_lamports",
    "transfer_tokens", "u8", "u64", "write"]))
HEADER += "from copy import deepcopy\nfrom enum import Enum\nfrom math import isqrt\nfrom typing import Annotated\n"
ACCOUNT = """
@account
class Counter:
    authority: Address
    count: u64
    small: u8
    maybe: u64 | None
    items: Annotated[list[u64], Max(4)]
    title: Annotated[str, Max(8)]
    grid: Annotated[list[u8], Exactly(2)]
    blob: Annotated[bytes, Max(4)]
"""


def errors(src: str) -> list[Diagnostic]:
    with pytest.raises(CompileError) as e:
        compile_source(source=src, path="test.py")
    return e.value.diagnostics


PARAMS = "authority: Signer, counter: Mut[Counter], amount: u64"


def body_source(body: str, params: str = PARAMS) -> str:
    """A program with one instruction that has this body."""
    src = HEADER + ACCOUNT + f"\nLIMIT: u64 = 5\n\n@instruction\ndef run({params}) -> None:\n"
    src += "".join(f"    {line}\n" for line in body.strip("\n").splitlines())
    return src


def body_errors(body: str, params: str = PARAMS) -> list[Diagnostic]:
    return errors(body_source(body=body, params=params))


def one(diags: list[Diagnostic]) -> Diagnostic:
    assert len(diags) == 1, [f"{d.code} {d.message}" for d in diags]
    return diags[0]


# (body, code, message fragment)
BODY_CASES = [
    ("counter.count += counter.small", "SC0302", "cannot combine u64 and u8"),
    ("x = counter.count + counter.small", "SC0302", "cannot combine u64 and u8"),
    ("counter.small = 256", "SC0306", "256 does not fit in u8"),
    ("counter.count = -1", "SC0306", "-1 does not fit in u64"),
    ("x = 5", "SC0307", "cannot infer the integer type of `x`"),
    ("x = []", "SC0307", "cannot infer the type of this list"),
    ("counter.count = amount / 2", "SC0302", "operator `/` is not supported"),
    ("counter.count = amount @ amount", "SC0302", "operator `@` is not supported"),
    ("counter.count = 1.5", "SC0303", "floating-point"),
    ("counter.count = 1 // 0", "SC0308", "division by zero"),
    ("counter.count = -amount", "SC0302", "cannot negate unsigned u64"),
    ("x = -counter.title", "SC0302", "cannot negate"),
    ("require((amount > 1) < (amount > 2), 'x')", "SC0302", "only be compared with == and !="),
    ("require(amount is counter.count, 'x')", "SC0302", "`is` only compares with None"),
    ("require(amount is None, 'x')", "SC0305", "which is never None"),
    ("require(amount in counter.count, 'x')", "SC0305", "`in` needs a list"),
    ("require(amount, 'x')", "SC0305", "expected bool, found u64"),
    ("require(amount > 0)", "SC0409", "require takes a condition and a message"),
    ("require(amount > 0, msg)", "SC0409", "must be a string literal"),
    ("require(amount > 0, '')", "SC0409", "cannot be empty"),
    ("assert amount", "SC0305", "expected bool, found u64"),
    ("x = ...", "SC0304", "is not supported here"),
    ("x = require(amount > 0, 'x')", "SC0409", "is a statement, not a value"),
    ("amount = 1\namount += 1", None, None),
    ("counter = 1", "SC0410", "cannot assign to parameter `counter`"),
    ("LIMIT = 1", "SC0410", "cannot assign to `LIMIT`"),
    ("f = amount\nprint(f)", None, ""),  # the name of an instruction
    ("y = undefined", "SC0201", "`undefined` is not defined"),
    ("counter.missing = 1", "SC0303", "`Counter` has no field `missing`"),
    ("x = authority.name", "SC0303", "a Signer has no attribute `name`"),
    ("x = amount.name", "SC0303", "has no attribute `name`"),
    ("x = counter", "SC0412", "account `counter` cannot be used as a value"),
    ("x = authority", "SC0412", "account `authority` cannot be used as a value"),
    ("while amount > 0:\n    pass\nelse:\n    pass", None, None),
    ("for i in amount:\n    pass", "SC0305", "cannot loop over u64"),
    ("for i in range(1, 2, amount):\n    pass", "SC0102", "the step of a range must be a constant"),
    ("for a, b in counter.items:\n    pass", "SC0305", "cannot unpack u64 into 2 names"),
    ("break", "SC0101", "outside a loop"),
    ("try:\n    pass\nexcept Exception:\n    pass", "SC0102", "is not supported"),
    ("raise ValueError", "SC0409", "raise takes an exception of Python with a message"),
    ("raise ValueError()", "SC0409", "with a message"),
    ("raise counter('x')", "SC0409", "raise takes an exception"),
    ("raise print('x')", "SC0409", "raise takes an exception"),
    ("raise ValueError(f'{amount}')", "SC0409", "must be a string literal"),
    ("raise ValueError('')", "SC0409", "cannot be empty"),
    ("raise ValueError('x') from None", None, None),
    ("raise ValueError('x') from amount", "SC0409", "raise takes an exception"),
    ("raise ValueError", "SC0409", "raise takes an exception"),
    ("raise ValueError('x')", None, None),
    ("a, b = amount, 1, 2", "SC0306", "3 values for 2 names"),
    ("amount + 1", "SC0101", "has no effect"),
    ("x = len(amount)", "SC0305", "u64 has no length"),
    ("x = sorted(amount)", "SC0305", "sorted(...) needs a list"),
    ("x = u8(counter.authority)", "SC0305", "cannot convert Address to u8"),
    ("x = u8(300)", "SC0306", "300 does not fit in u8"),
    ("x = u8(1, 2)", "SC0409", "exactly one argument"),
    ("if amount > 0:\n    t = amount\ncounter.count = t", "SC0201", "`t` may not exist here"),
    ("x: u64 = 1\nx: u64 = 2", "SC0203", "`x` is already defined"),
    ("x = amount\nx = counter.small", "SC0305", "expected u64, found u8"),
    ("counter.count = None", "SC0305", "None is only possible"),
    ("counter.count = counter.maybe", None, None),
    ("counter.title = 'much too long'", "SC0306", "8"),
    ("counter.grid = [1, 2, 3]", "SC0306", "3 items do not fit"),
    ("counter.grid[2] = 1", "SC0306", "index 2 is out of range"),
    ("counter.items[amount - amount + counter.small] = 1", "SC0302", "cannot combine u64 and u8"),
    ("counter.items[i64(1)] = 1", "SC0305", "an index must be an unsigned integer"),
    ("x = counter.items[::amount]", "SC0102", "the step of a slice must be a constant"),
    ("x = amount[0]", "SC0303", "has no items"),
    ("counter.items.sort(key=amount)", "SC0102", "calling `amount` is not supported"),
    ("items = counter.items\nitems.append(1)", None, None),
    ("items = counter.items\ncounter.items = [1]\nitems.append(1)", "SC0411", "`items` may not be at `counter.items` any more"),
    ("x = Address('nope')", "SC0306", "not a Solana address"),
    ("print(counter)", "SC0412", "cannot be used as a value"),
    ("print(f'{amount:.2f}')", "SC0102", "the format `.2f` does not work with integers"),
    ("print(counter.items)", "SC0305", "cannot print"),
    ("print(amount, end='')", "SC0409", "no keyword arguments"),
    ("require(condition=amount > 0, message='x')", None, None),
    ("require(condition=amount > 0)", "SC0409", "require takes a condition and a message"),
    ("require(test=amount > 0, message='x')", "SC0409", "require takes a condition and a message"),
    ("require(amount > 0, condition=amount > 1)", "SC0409", "require takes a condition and a message"),
    ("x = pow(exp=counter.items.pop(), base=counter.items.pop())", "SC0409", "their order matters"),
    ("x = pow(amount, exponent=2)", "SC0409", "`pow` has no parameter `exponent`"),
    ("emit(amount)", "SC0409", "emit"),
    ("transfer_lamports(authority, counter, amount)", "SC0411", "changes `authority`, which is read-only"),
    ("transfer_lamports(counter, authority)", "SC0409", "transfer_lamports"),
    ("transfer_lamports(amount, counter, amount)", "SC0418", "must be an account parameter"),
    ("close_account(counter, counter)", "SC0418", "`counter`"),
    ("for i in range(2):\n    close_account(counter, authority)", "SC0417", "outside loops"),
    ("transfer_tokens(counter, counter, authority, 1)", "SC0418", "must be"),
    ("run(authority, counter, amount)", "SC0102", "is an instruction and cannot be called"),
    ("counter.count = 1 if amount > 0 else 2", None, None),  # valid: literals adapt to u64
    ("require(0 < amount < 10, 'x')", None, None),
    ("counter.maybe = amount", None, None),
    ("counter.count = 2 ** 63", None, None),
    ("counter.title += 'x'", None, None),
    ("counter.title += counter.items", "SC0305", "expected str (at most 8 bytes), found list[u64]"),
    ("counter.items += amount", "SC0305", "expected list[u64]"),
    ("counter.blob.append(1)", "SC0303", "bytes (at most 4) has no `append`"),
    ("counter.blob[0] = 1", "SC0411", "bytes cannot be changed in place"),
    ("x = bytes(amount)", "SC0409", "bytes(...) takes a list of u8, not u64"),
    ("x = int.from_bytes(bytes(8), 'little')", "SC0102", "`int.from_bytes` has no fixed size"),
    ("x = u64.from_bytes(bytes(8), 'middle')", "SC0409", "the byte order"),
    ("x = i64.from_bytes(bytes(8), 'big')", "SC0409", "from_bytes gives unsigned numbers"),
    ("x = u64.from_bytes(amount, 'big')", "SC0305", "from_bytes needs bytes"),
    ("x = sha256(counter.maybe)", "SC0413", "`counter.maybe` can be None, so its bytes are not clear"),
    ("x = bytes(8)[3:3]", "SC0306", "always empty"),
]


@pytest.mark.parametrize(argnames=("body", "code", "fragment"), argvalues=BODY_CASES,
                         ids=[c[0].split("\n")[0] for c in BODY_CASES])
def test_body_diagnostics(body: str, code: str | None, fragment: str | None) -> None:
    if code is None:
        src = HEADER + ACCOUNT + "\n@instruction\ndef run(counter: Mut[Counter], amount: u64) -> None:\n"
        compile_source(src + "".join(f"    {line}\n" for line in body.splitlines()))
        return
    d = one(body_errors(body))
    assert d.code == code
    assert fragment is not None and fragment in d.message


def test_write_to_read_only_account() -> None:
    d = one(body_errors(body="counter.count = 1", params="counter: Counter"))
    assert d.code == "SC0411"
    assert "read-only" in d.message
    assert d.hint == "declare the parameter as `counter: Mut[Counter]`"


def test_rhs_checked_even_if_target_is_read_only() -> None:
    diags = body_errors(body="counter.count += amount + counter.small", params="counter: Counter, amount: u64")
    assert [d.code for d in diags] == ["SC0411", "SC0302"]


def test_mixed_int_hint_suggests_conversion() -> None:
    d = one(body_errors("x = counter.count + counter.small"))
    assert d.hint == "convert explicitly, e.g. u64(counter.small)"


def test_error_location() -> None:
    d = one(body_errors("counter.count += 1\ncounter.small = 999"))
    lines = (HEADER + ACCOUNT + "\nLIMIT: u64 = 5\n\n@instruction\ndef run(...) -> None:\n").count("\n")
    assert d.span.line == lines + 2
    assert d.span.col == 20


MODULE_CASES = [
    ("import os\n", "SC0202", "cannot import `os`"),
    ("from os import path\n", "SC0202", "cannot import from `os`"),
    ("from suncoil import *\n", "SC0202", "is not allowed"),
    ("from suncoil import nothing\n", "SC0201", "`suncoil` has no `nothing`"),
    ("from suncoil import sha512\n", "SC0201", "has no `sha512`"),
    ("X, Y = 1, 2\n", "SC0101", "a constant is one name"),
    ("X = [1, 2]\n", "SC0307", "cannot infer the type"),
    ("X = other\n", "SC0201", "`other` is not defined"),
    ("X: u64 = Clock()\n", "SC0102", "calling `Clock` is not supported"),
    ("if True:\n    pass\n", "SC0101", "not allowed at module level"),
    ("async def f() -> None:\n    pass\n", "SC0101", "async functions"),
    ("u64: u64 = 1\n", "SC0203", "shadows an imported name"),
    ("class E(Enum):\n    A = 'a'\n", "SC0404", "must be an integer"),
    ("class E(Enum):\n    A = 1\n    B = 1\n", "SC0404", "`A` has the value 1 already"),
    ("class E(Enum):\n    A = 1\n    A = 2\n", "SC0203", "`A` is defined more than once"),
    ("class E(Enum):\n    A = -1\n    B = 18446744073709551615\n", "SC0306", "do not fit in u64 or i64"),
    ("class E(Enum):\n    A = 1\n    def A(self) -> u8:\n        return 1\n", "SC0203", "`A` is defined more than once"),
    ("class E(Enum):\n    pass\n", "SC0404", "between 1 and 256 variants"),
    ("@struct\nclass E(Enum):\n    A = 0\n", "SC0402", "takes no decorator"),
    ("@struct\nclass S:\n    s: S\n", "SC0404", "cannot contain itself"),
    ("@struct\nclass S:\n    x: Annotated[bytes, Max(3000)]\n", "SC0404", "at most 2000"),
    ("@account\nclass S:\n    x: Annotated[bytes, Max(20000)]\n", "SC0404", "at most 10232"),
    ("@account\nclass A:\n    x: Annotated[str, Most(3)]\n", "SC0301", "expected a type and its size"),
    ("@account\nclass A:\n    x: Annotated[str, Exactly(3)]\n", "SC0301", "not an exact one"),
    ("@account\nclass A:\n    x: Annotated[u64, Max(3)]\n", "SC0301", "cannot have a size"),
    ("@account\nclass A:\n    x: Annotated[str, Max(0)]\n", "SC0301", "must be a positive number"),
    ("def f(x: u64) -> u64:\n    return f(x)\n@instruction\ndef g() -> None:\n    y = f(1)\n", "SC0419", "calls itself"),
    ("def f(x: u64) -> u64:\n    if x > 1:\n        return x\n", "SC0416", "must return a u64 on every path"),
    ("def f(x: u64) -> u64:\n    return\n", "SC0406", "needs a value"),
    ("def f(a: list[AnyAccount]) -> None:\n    pass\n", "SC0405", "only instructions can take"),
    ("@rust('nope.rs')\ndef f(x: u64) -> u64: ...\n", "SC0402", "there is no Rust file"),
    ("@instruction(name='x')\ndef f() -> None:\n    pass\n", "SC0402", "takes only `discriminator"),
    ("@instruction(discriminator=b'a')\ndef f() -> None:\n    pass\n"
     "@instruction(discriminator=b'ab')\ndef g() -> None:\n    pass\n", "SC0421", "overlapping discriminators"),
    ("@instruction\ndef f(a: list[AnyAccount], b: list[AnyAccount]) -> None:\n    pass\n", "SC0405",
     "only one list of accounts"),
    ("@instruction\ndef f(p: Annotated[Program, At(5)]) -> None:\n    pass\n", "SC0305", "expected Address"),
    ("@instruction\ndef f(x: Annotated[bytes, Max(3000)]) -> None:\n    pass\n", "SC0404", "at most 2000"),
    ("class Plain:\n    x: int\n", "SC0402", "has no Suncoil decorator"),
    ("@account\nclass A:\n    x: int\n", "SC0301", "`int` has no fixed size"),
    ("@account\nclass A:\n    x: float\n", "SC0303", "floating-point"),
    ("@account\nclass A:\n    x: str\n", "SC0301", "`str` needs a maximum size"),
    ("@account\nclass A:\n    x: u64 = 0\n", "SC0404", "cannot have a default value"),
    ("@account\nclass A:\n    key: Address\n", "SC0404", "`key` is reserved"),
    ("@event\nclass A:\n    key: Address\n", "SC0404", "`key` is reserved"),
    ("@account\nclass A:\n    x: u64\n    x: u8\n", "SC0203", "field `x` is defined more than once"),
    ("@account\nclass A:\n    x: u64\n    def m(self) -> None:\n        pass\n", None, None),
    ("@account\nclass A(Base):\n    x: u64\n", "SC0101", "can only inherit from classes of the program"),
    ("@instruction\ndef f(s: Signer):\n    pass\n", "SC0406", "must be annotated `-> None` or"),
    ("@instruction\ndef f(s: Signer) -> u64:\n    pass\n", "SC0416", "must return a u64"),
    ("@instruction\ndef f(s) -> None:\n    pass\n", "SC0301", "needs a type annotation"),
    ("@instruction\ndef f(s: Signer, n: u64 = 1) -> None:\n    pass\n", "SC0405", "cannot have default values"),
    ("@instruction\ndef f(*args: u64) -> None:\n    pass\n", "SC0405", "only plain parameters"),
    ("@account\nclass A:\n    x: u64\n@instruction\ndef f(a: Init[A]) -> None:\n    pass\n", "SC0407",
     "no `Payer` pays for it"),
    ("@account\nclass A:\n    x: u64\n@instruction\ndef f(s: Signer, a: Init[A]) -> None:\n    pass\n", "SC0407",
     "no `Payer` pays for it"),
    ("@account\nclass A:\n    x: u64\n@instruction\ndef f(p: Payer, q: Payer, a: Init[A]) -> None:\n    pass\n",
     "SC0407", "exactly one `Payer`"),
    ("@account\nclass A:\n    x: u64\n@instruction\ndef f(p: Payer, a: InitIfNeeded[A]) -> None:\n    pass\n",
     "SC0408", "needs an account class with `seeds()`"),
    ("@instruction\ndef f(s: Mut[Payer]) -> None:\n    pass\n", "SC0408", "`Mut[Payer]` is not supported"),
    ("@instruction\ndef f(s: Mut[u64]) -> None:\n    pass\n", "SC0408", "is not an account type"),
    ("@instruction\ndef f(s: Signer) -> None:\n    pass\n@instruction\ndef f(s: Signer) -> None:\n    pass\n",
     "SC0203", "`f` is defined more than once"),
    ("@account\nclass A:\n    x: u64\n", "SC0401", "has no instructions"),
    ("@instruction\ndef f(s: Signer) -> None:\n    return 1\n", "SC0406", "cannot return a value"),
]


def pda(seeds: str, extra: str = "", ret: str = "tuple[Seed, ...]") -> str:
    """A PDA account class with the given ``seeds()`` body, and an instruction."""
    return (f"@account\nclass V:\n    owner: Address\n    n: u64\n{extra}"
            f"    def seeds(self) -> {ret}:\n" + "".join(f"        {line}\n" for line in seeds.splitlines())
            + "@instruction\ndef f(s: Signer) -> None:\n    pass\n")


SEED_CASES = [
    (pda("return ('v', 1)"), "SC0413", "an integer seed needs a type"),
    (pda("return ('v', self.ownr)"), "SC0303", "`V` has no field `ownr`"),
    (pda("return ('v', self.n + 1)"), "SC0413", "cannot be a seed"),
    (pda("return ('v', u8(300))"), "SC0306", "300 does not fit in u8"),
    (pda("return ('x' * 1,)"), "SC0413", "cannot be a seed"),
    (pda("return ('" + "x" * 33 + "',)"), "SC0413", "at most 32 bytes; this one is 33"),
    (pda("return (" + "'a', " * 16 + ")"), "SC0413", "too many seeds: 16 (at most 15)"),
    (pda("x = 1\nreturn ('v',)"), "SC0413", "a single `return (...)`"),
    (pda("return 'v'"), "SC0413", "a single `return (...)`"),
    (pda(seeds="return ('v',)", ret="tuple[bytes, ...]"), "SC0413", "annotated `-> tuple[Seed, ...]`"),
    (pda(seeds="return ('v',)", extra="    bump: u8\n"), "SC0404", "`bump` is reserved in a PDA account class"),
    (pda(seeds="return ('v',)", extra="    def seeds(self) -> tuple[Seed, ...]:\n        return ('w',)\n"),
     "SC0203", "`seeds` is defined more than once"),
    (pda("return ('v',)").replace("def seeds(self)", "def seeds(self, k: u64)"), "SC0413", "plain method"),
]


@pytest.mark.parametrize(argnames=("src", "code", "fragment"), argvalues=SEED_CASES, ids=[c[2] for c in SEED_CASES])
def test_seed_diagnostics(src: str, code: str, fragment: str) -> None:
    d = one(errors(HEADER + src))
    assert d.code == code
    assert fragment in d.message


def test_integer_seed_hint() -> None:
    d = one(errors(HEADER + pda("return ('v', 1)")))
    assert d.hint is not None and "u8(1)" in d.hint


PDA_ACCOUNT = pda("return ('v', self.owner, self.n)").split("@instruction")[0]


@pytest.mark.parametrize(argnames=("body", "params", "code", "fragment"), argvalues=[
    ("v.owner = s.key", "s: Signer, v: Mut[V]", "SC0414", "cannot change `v.owner`: it is a seed"),
    ("v.n += 1", "s: Signer, v: Mut[V]", "SC0414", "cannot change `v.n`: it is a seed"),
    ("v.bump = 1", "s: Signer, v: Mut[V]", "SC0411", "`v.bump` cannot be assigned"),
    ("v.bump = 1", "s: Payer, v: Init[V]", "SC0411", "`v.bump` cannot be assigned"),
    ("x = s.name", "s: Payer", "SC0303", "a Payer has no attribute `name`"),
])
def test_pda_body_diagnostics(body: str, params: str, code: str, fragment: str) -> None:
    src = HEADER + PDA_ACCOUNT + f"@instruction\ndef f({params}) -> None:\n    {body}\n"
    d = one(errors(src))
    assert d.code == code
    assert fragment in d.message


@pytest.mark.parametrize(argnames=("src", "code", "fragment"), argvalues=MODULE_CASES,
                         ids=[f"{c[0].splitlines()[0]} {c[1]}" for c in MODULE_CASES])
def test_module_diagnostics(src: str, code: str | None, fragment: str | None) -> None:
    if code is None:
        compile_source(HEADER + src + "@instruction\ndef noop() -> None:\n    pass\n")
        return
    d = one(errors(HEADER + src))
    assert d.code == code
    assert fragment is not None and fragment in d.message


FLOW_CASES = [
    ("p: Mut[Signer], v: Mut[A]", "transfer_lamports(v, p, 1)\n    transfer_lamports(p, v, 1)", "SC0415",
     "before lamports are taken out"),
    ("p: Mut[Signer], v: Mut[A]", "close_account(v, p)\n    v.n = 1", "SC0417", "already closed"),
    ("p: Payer, a: Init[A]", "bump(a, a)", "SC0418", "passed to `bump` twice"),
    ("p: Payer, a: Mut[A]", "bump(a, p)", "SC0418", "must be a"),
    ("p: Payer, a: A, b: Mut[A]", "bump(a, b)", "SC0411", "which is read-only"),
    ("p: Payer, a: A", "a.touch()", "SC0411", "which is read-only"),
    ("p: Payer, a: Init[P]", "x = lamports_of(a)", "SC0418", "is created when the instruction ends"),
    ("p: Program, a: Signer", "invoke(p, accounts=a, data=raw())", "SC0409", "must be a list of accounts"),
    ("p: Program, a: Mut[Wallet], b: Signer", "invoke(p, accounts=[b], data=raw(), authority=a, seeds=('x',))",
     "SC0418", "not in `accounts`"),
    ("p: Program, a: Mut[Wallet]", "invoke(p, accounts=[a], data=raw(), seeds=('x',))", "SC0409",
     "`seeds` needs `authority`"),
    ("a: Mut[Wallet], b: Mut[Wallet]", "transfer_lamports(a, b, 1)", "SC0418", "cannot authorize"),
    ("a: Mut[Wallet], b: Mut[Wallet]", "transfer_lamports(a, b, 1, seeds=(1,))", "SC0413", "needs a type"),
    ("a: AnyAccount", "x = read(a, 0, u64)\n    write(a, 0, x)", "SC0411", "read-only"),
]


@pytest.mark.parametrize(argnames=("params", "body", "code", "fragment"), argvalues=FLOW_CASES,
                         ids=[c[1][:40] for c in FLOW_CASES])
def test_account_use(params: str, body: str, code: str, fragment: str) -> None:
    src = HEADER + f"""
@account
class A:
    n: u64
    def touch(self) -> None:
        self.n += 1

@account
class P:
    n: u64
    def seeds(self) -> tuple[Seed, ...]:
        return ("p",)

def bump(a: Mut[A], b: Mut[A]) -> None:
    a.n += 1
    b.n += 1

@instruction
def f({params}) -> None:
    {body}
"""
    d = one(errors(src))
    assert d.code == code
    assert fragment in d.message


STATE = """
@struct
class Pair:
    a: u64
    b: u64
@account
class State:
    n: u64
    pair: Pair
    kept: Annotated[list[u64], Max(4)]
    pairs: Annotated[list[Pair], Max(4)]
    def next(self) -> u64:
        self.n += 1
        return self.n
    def current(self) -> u64:
        return self.n
    def reset(self) -> None:
        self.kept = [1]
    def items(self) -> Annotated[list[u64], Max(4)]:
        return self.kept
    def new_pair(self) -> Pair:
        pair = Pair(a=self.n, b=0)
        return pair
def address(target: AnyAccount) -> Address:
    return target.key
def tick(source: Mut[Signer], target: Mut[Wallet]) -> bool:
    transfer_lamports(source, target, 1)
    return True
"""
XS = "xs: Annotated[list[u64], Max(4)] = [1]\n"

ORDER_CASES: list[tuple[str, str | None, str]] = [
    # arguments that change something, in another order than the parameters
    ("s.pair = Pair(b=s.next(), a=s.next())", "SC0409", "their order matters"),
    ("s.pair = Pair(b=s.next(), a=s.n)", "SC0409", "their order matters"),
    ("s.pair = Pair(a=s.next(), b=s.next())", None, ""),
    ("s.pair = Pair(b=s.next(), a=1)", None, ""),
    ("s.pair = Pair(b=s.current(), a=s.n)", None, ""),
    # variables whose value Python would share
    (XS + "s.kept = xs\nxs.append(2)", "SC0411", "`xs` is a copy"),
    (XS + "xs.append(2)\ns.kept = xs", None, ""),
    (XS + "ys = xs\nxs.append(2)", "SC0411", "`xs` is a copy"),
    (XS + "for i in range(2):\n    xs.append(2)\n    s.kept = xs", "SC0411", "`xs` is a copy"),
    (XS + "for i in range(2):\n    xs.append(2)\ns.kept = xs", None, ""),
    ("for i in range(2):\n    p = Pair(1, 1)\n    p.a = 2\n    s.pairs.append(p)", None, ""),
    ("p = Pair(1, 1)\ns.pair = p\np.a = 100", "SC0411", "`p` is a copy"),
    ("p = Pair(1, 1)\ns.pairs.append(p)\np.a = 100", "SC0411", "`p` is a copy"),
    ("p = Pair(1, 1)\ns.pair = p\nx = p.a", None, ""),
    ("p = Pair(1, 1)\nps: Annotated[list[Pair], Max(2)] = [p]\nps.append(Pair(2, 2))", None, ""),
    ("p = Pair(1, 1)\nps: Annotated[list[Pair], Max(2)] = [p]\nps[0].a = 3", "SC0411", "`ps` is a copy"),
    ("ys = s.items()\nys.append(1)", "SC0411", "`ys` is a copy"),
    # two variables for one object: a change by one of them shows in the other
    ("p = Pair(1, 1)\nq = p\nq.a = 5\nprint(p.a)", None, ""),  # both names see it
    ("p = Pair(1, 1)\nq = p\nr = p\nr.a = 5", "SC0411", "`r` is a copy"),
    ("p = Pair(1, 1)\nq = p\ns.pair = p\nq.a = 5", "SC0411", "`q` is a copy"),
    ("p = Pair(1, 1)\nq = p\nq.a = 5\nprint(p.b)", None, ""),  # another field
    ("p = Pair(1, 1)\nq = p\nq.a = 5\nprint(q.a)", None, ""),
    ("p = Pair(1, 1)\nq: Pair | None = p\nif q is not None:\n    q.a = 5\nprint(p.a)", "SC0422", "is a copy of `q`"),
    ("p = Pair(1, 1)\nq = p if s.n > 1 else None\nif q is not None:\n    q.a = 5\nprint(p.a)", "SC0422", "is a copy of `q`"),
    ("p = Pair(1, 1)\nq = p\nfor i in range(2):\n    print(p.a)\n    q.a = 5", None, ""),
    (XS + "ys = xs\nfor x in xs:\n    ys.append(x)", None, ""),  # too long, also in Python
    # copies whose original changes: Python would see the change through both
    ("p = s.pairs[0]\ns.pairs[0].a = 5\nprint(p.a)", "SC0422", "`p` is a copy of `s.pairs[0]`, which has changed"),
    ("p = s.pairs[0]\ns.pairs[0].a = 5\nprint(p.b)", None, ""),  # another field
    ("p = s.pairs[0]\na = p.a\ns.pairs[0].a = 5\nprint(a)", None, ""),
    ("p = s.pairs[0]\ns.pairs[0] = Pair(5, 5)\nprint(p.a)", None, ""),  # a new object; `p` keeps the old one
    ("p = s.pairs[0]\ns.pairs[1].a = 5\nprint(p.a)", None, ""),
    ("p = s.pairs[0]\ns.pairs[s.n].a = 5\nprint(p.a)", "SC0422", "`p` is a copy"),
    ("p = s.pairs[0]\ns.pairs[0].a = 5\np = s.pairs[0]\nprint(p.a)", None, ""),
    ("p = s.pairs[0]\ns.pairs[0].a += p.a", None, ""),
    ("p = s.pairs[0]\ns.pairs.insert(0, Pair(1, 1))\ns.pairs[1].a = 5\nprint(p.a)", "SC0422", "`p` is a copy"),
    ("p = s.pairs[0]\ns.pairs.pop(0)\nprint(p.a)", None, ""),
    ("xs = s.kept\ns.kept.append(1)\nprint(len(xs))", "SC0422", "`xs` is a copy of `s.kept`"),
    ("xs = s.kept\ns.kept = [1]\nprint(len(xs))", None, ""),
    ("p = s.pair\nq = p\ns.pair.a = 5\nprint(q.a)", "SC0422", "`q` is a copy"),
    ("p = s.pair if s.n > 1 else s.pairs[0]\ns.pair.a = 5\nprint(p.a)", "SC0422", "`p` is a copy"),
    ("p = s.pair\nif s.n > 1:\n    s.pair.a = 5\nprint(p.a)", "SC0422", "`p` is a copy"),
    ("p = s.pair\nif s.n > 1:\n    s.pair.a = 5\nelse:\n    print(p.a)", None, ""),
    ("p = s.pair\nif s.n > 1:\n    s.pair.a = 5\n    return\nprint(p.a)", None, ""),
    ("p = s.pair\nfor i in range(3):\n    print(p.a)\n    s.pair.a = 5", "SC0422", "`p` is a copy"),
    ("p = s.pair\nfor i in range(3):\n    print(p.a)\n    if i == 1:\n        s.pair.a = 5\n        break", None, ""),
    ("p = s.pair\nfor i in range(3):\n    if i == 1:\n        s.pair.a = 5\n        continue\n    print(p.a)", "SC0422",
     "`p` is a copy"),
    ("p = s.pair\nfor i in range(3):\n    if i == 1:\n        s.pair.a = 5\n        break\nprint(p.a)", "SC0422",
     "`p` is a copy"),
    ("for i, p in enumerate(s.pairs):\n    s.pairs[i].a = 5\n    print(p.a)", "SC0422", "`p` is a copy"),
    ("for i, p in enumerate(s.pairs):\n    print(p.a)\n    s.pairs[i].a = 5", None, ""),
    ("ps: Annotated[list[Pair], Max(2)] = [s.pair]\ns.pair.a = 5\nprint(ps[0].a)", "SC0422", "`ps` is a copy"),
    ("xs = s.items()\ns.kept.append(1)\nprint(len(xs))", "SC0422", "`xs` is a copy"),
    # two fields that are the same object in Python
    ("s.pair = s.pairs[0]\ns.pair.a = 5", "SC0411", "`s.pair` and `s.pairs[0]` are the same object"),
    ("s.pair = s.pairs[0]\ns.pairs[0].a = 5", "SC0411", "are the same object"),
    ("s.pair = s.pairs[0]\ns.pairs[1].a = 5", None, ""),
    ("s.pair = s.pairs[0]\ns.n = 5\ns.pair = Pair(1, 2)\ns.pair.a = 5", None, ""),
    ("s.pair = deepcopy(s.pairs[0])\ns.pair.a = 5", None, ""),
    ("p = deepcopy(s.pair)\np.a = 5\ns.pair.b = p.a", None, ""),
    ("p = Pair(1, 1)\ns.pair = p\ns.pairs.append(p)\ns.pair.a = 5", "SC0411", "are the same object"),
    ("p = Pair(1, 1)\ns.pair = p\ns.pair.a = 5\nprint(p.a)", "SC0422", "`p` is a copy of `s.pair`"),
    ("s.pairs.append(s.pair)\ns.pair.a = 5", "SC0411", "are the same object"),
    ("s.pairs.extend(s.pairs)\ns.pairs[0].a = 5", "SC0411", "are the same object"),
    ("s.pairs += [s.pair]\ns.pair.a = 5", "SC0411", "are the same object"),
    ("if s.n > 1:\n    s.pair = s.pairs[0]\ns.pair.a = 5", "SC0411", "are the same object"),
    ("for i in range(3):\n    s.pair.a = 5\n    s.pair = s.pairs[0]", "SC0411", "are the same object"),
    ("s.pair = s.pairs[0]\ns.pairs.insert(0, Pair(1, 1))\ns.pairs[1].a = 5", "SC0411", "are the same object"),
    ("s.pair = s.pairs.pop(0)\ns.pair.a = 5", None, ""),
    ("s.pairs[s.n] = s.pairs[-1]\ns.pairs[0].a = 5", "SC0411", "are the same object"),
    ("s.pairs[s.n] = s.pairs.pop()\ns.pairs[0].a = 5", None, ""),
    ("p = s.new_pair()\np.a = 5", None, ""),
    ("text: Annotated[bytes, Max(4)] = b'a'\nother = text\ntext += b'b'", None, ""),
    # a list that is replaced while a loop goes over it
    ("for x in s.kept:\n    s.kept = [100]", "SC0420", "`s.kept` gets a new value inside a loop"),
    ("for x in s.kept:\n    s.kept = [k for k in s.kept if k != x]", "SC0420", "`s.kept` gets a new value inside a loop"),
    ("for x in s.kept:\n    s.reset()", "SC0420", "`s.kept` gets a new value inside a loop"),
    ("for x in s.kept:\n    s.kept[0] = 5\n    s.pair = Pair(1, 1)", None, ""),
    ("old = s.kept\nfor x in old:\n    s.kept = [100]", None, ""),
    # accounts
    ("x = address(s)", "SC0418", "cannot be passed as `AnyAccount`"),
    ("while s.n < 2 and tick(w, t):\n    transfer_lamports(s, w, 1)", "SC0415", "this must come before lamports"),
]


@pytest.mark.parametrize(argnames=("body", "code", "fragment"), argvalues=ORDER_CASES,
                         ids=[c[0].replace("\n", "; ")[-60:] for c in ORDER_CASES])
def test_order_and_copies(body: str, code: str | None, fragment: str) -> None:
    lines = "".join(f"    {line}\n" for line in body.split("\n"))
    src = HEADER + STATE + f"@instruction\ndef f(s: Mut[State], w: Mut[Signer], t: Mut[Wallet]) -> None:\n{lines}"
    if code is None:
        compile_source(src)
        return
    d = one(errors(src))
    assert d.code == code
    assert fragment in d.message


NEW_CASES = [
    ("x = u64('12') + u64(f' {s.n} ')", None, ""),
    ("x = [s.n, 5]\ny = [s.pairs[0].a, None]\nz = ['a', 'bcd']", None, ""),
    ("x = [s.n, 5]\nx.append(3)", "SC0303", ""),
    ("x = [s.n, 'a']", "SC0307", "cannot infer the type of this list"),
    ("x = [1, 2]", "SC0307", "cannot infer the type of this list"),
    ("x = s.pairs[0]\ns.n = u64(len(s.kept)) + x.a\nx.a += 1", None, ""),
    ("k = s.kept\ns.n = k.pop() * k.pop()", None, ""),
    ("k = s.kept\nif k.pop() > 3:\n    s.n = 1", None, ""),
    ("k = s.kept\nx = k.pop() + s.kept[0]", "SC0411", "inside a larger expression"),
    ("k = s.kept\nm = s.kept\nx = k.pop() + m[0]", "SC0411", "inside a larger expression"),
    ("k = s.kept\nwhile k.pop() > 3:\n    s.n = 1", "SC0411", "inside a larger expression"),
    ("k = s.kept\nx = sum(k.pop() for _ in range(2))", "SC0411", "inside a larger expression"),
    ("x = find_address('a', program=5)", "SC0305", ""),
    ("x = find_address('a', owner=s.n)", "SC0409", "`find_address` has no parameter `owner`"),
    ("x = max((s.n, s.n + 1), (s.n * 2, s.n))[0] + sorted((p.b, p.a) for p in s.pairs)[0][0]", None, ""),
    ("x = min(p for p in s.pairs)", "SC0305", "`min` needs numbers, text or addresses, not Pair"),
    ("x: Annotated[list[u64], Exactly(3)] = [n for n in range(4)]", "SC0305", "a comprehension cannot give"),
    ("x: Annotated[list[u64], Exactly(3)] = [n for n in range(3) if n > 1]", "SC0305", "a comprehension cannot give"),
    ("x: Annotated[list[u64], Exactly(3)] = [n for n in s.kept]", "SC0305", "a comprehension cannot give"),
    ("x: Annotated[list[u64], Exactly(6)] = [n * m for n in range(3) for m in (1, 2)]", None, ""),
    ("x = b''.join([b'a', bytes([1, 2])])", None, ""),
    ("x = b''.join([b'a', s.n])", "SC0305", "expected bytes, found"),
    ("x = b'-'.join([b'a', b'b'])", "SC0409", 'only `b"".join(parts)` works for bytes'),
    ("x = bytes(s.kept)", "SC0409", "takes a list of u8, not list[u64]"),
    ("p = s.pairs[0]\np.a += 1\nfor q in s.pairs:\n    q.a += p.a", "SC0422", "is a copy of"),
    ("for p in s.pairs:\n    p.a, p.b = p.b, p.a", None, ""),
    ("p = s.pairs[0]\nif s.n > 1:\n    p = s.pairs[1]\np.a = 5", "SC0411", "`p` may not be at `s.pairs[0]` any more"),
    ("p = s.pairs[0]\nfor i in range(2):\n    p.a = 5\n    s.pairs.pop(0)", "SC0411", "`p` may not be at `s.pairs[0]` any more"),
]


@pytest.mark.parametrize(argnames="body, code, fragment", argvalues=NEW_CASES,
                         ids=[c[0].replace("\n", "; ") for c in NEW_CASES])
def test_more_ordinary_python(body: str, code: str | None, fragment: str) -> None:
    test_order_and_copies(body=body, code=code, fragment=fragment)


CREATING = """
@account
class Thing:
    n: u64
@instruction
def f(payer: Payer, thing: {}, size: u64) -> None:
    create_account({})
"""


@pytest.mark.parametrize(argnames="kind, call, message, hint", argvalues=[
    ("Mut[AnyAccount]", "payer, thing, size, seeds=('a', size)", None, None),
    ("Mut[Signer]", "payer, thing, 8", None, None),
    ("AnyAccount", "payer, thing, size, seeds=('a', size)", "", None),
    ("Mut[Thing]", "payer, thing, size", "create_account is for accounts without a class", "use `Init[Thing]`"),
    ("Mut[AnyAccount]", "payer, thing", "create_account", None),
    ("list[Mut[AnyAccount]]", "payer, thing[0], size", "must be an account parameter", "account = thing[0]"),
])
def test_create_account(kind: str, call: str, message: str | None, hint: str | None) -> None:
    source = HEADER + CREATING.format(kind, call)
    if "list" in kind:
        source = source.replace(f"thing: {kind}, size: u64", f"size: u64, thing: {kind}")
    if message is None:
        compile_source(source)
        return
    d = one(errors(source))
    assert message in d.message
    assert hint is None or (d.hint is not None and hint in d.hint)


def test_bump_of_a_new_account() -> None:
    for body in ("x = v.bump", "x = v.read()"):
        src = HEADER + pda(seeds="return ('v', self.n)", extra="    def read(self) -> u8:\n        return self.bump\n")
        d = one(errors(src.split("@instruction")[0]
                       + f"@instruction\ndef f(p: Payer, v: Init[V]) -> None:\n    v.n = 1\n    {body}\n"))
        assert d.code == "SC0418"
        assert "bump of `v` is not known" in d.message


def test_new_account_with_a_fixed_address() -> None:
    d = one(errors(HEADER + ACCOUNT + "\n@instruction\ndef f(p: Payer, c: Init[Annotated[Counter, "
                   "At(Address('11111111111111111111111111111111'))]]) -> None:\n    pass\n"))
    assert d.code == "SC0408"
    assert "fixed address" in d.message


@pytest.mark.parametrize(argnames=("src", "code", "fragment"), argvalues=[
    ("def f() -> None:\n    x: u64 = (2**256)**256\n", "SC0306", "too large"),
    (f"def f() -> None:\n    x: u64 = 0x1{'0' * 5000}\n", "SC0306", "too large"),
    ("def f() -> None:\n    print('\\ud800')\n", "SC0306", "half of a character"),
    (f"def f(a: u64) -> u64:\n    return {' + '.join(['a'] * 600)}\n", "SC0101", "nested too deeply"),
    ("def f() -> Annotated[bytes, Max(1100)]:\n    return b''\n", "SC0404", "at most 1024"),
])
def test_what_later_steps_cannot_handle(src: str, code: str, fragment: str) -> None:
    d = one(errors(HEADER + "@instruction\n" + src))
    assert d.code == code
    assert fragment in d.message


def test_deepest_code_compiles() -> None:
    """The limit is low enough for every later step."""
    program = compile_source(HEADER + f"@instruction\ndef f(a: u64) -> None:\n    require({' + '.join(['a'] * 140)} > 0, 'x')\n")
    generate(program)


def test_memory_of_optional_values() -> None:
    """`u64 | None` takes 9 bytes in an account and 16 in memory."""
    src = HEADER + ("@account\nclass Big:\n    items: Annotated[list[u64 | None], Max(1130)]\n"
                    "@instruction\ndef f(a: Big, b: Big) -> None:\n    pass\n")
    d = one(errors(src))
    assert d.code == "SC0404"
    assert "bytes of memory" in d.message


IDIOM_CASES = [
    ("a, *b = counter.items", None, ""),
    ("a = b = amount", None, ""),
    ("a = 1 < max(amount, 2) < 5", None, ""),
    ("a = [x for x in counter.items if x > 1]", None, ""),
    ("a = [x for _ in counter.items for x in counter.items]", None, ""),
    ("a = counter.small < max(amount, 2) < 5", None, ""),
    ("a = 1 < max(amount, 2) < amount < 5", "SC0302", "a comparison of more than three values"),
    ("a = 1 < amount < max(amount, 2) < 5", "SC0302", "a comparison of more than three values"),
    ("a, b = amount", "SC0305", "cannot unpack u64 into 2 names"),
    ("for a, b in zip(counter.items):\n    pass", "SC0102", "zip needs one variable for each"),
    ("for a, b in zip(counter.items, counter.grid):\n    counter.items.append(a)", "SC0420", "changes inside a loop"),
    ("for a, b in zip(counter.items, counter.grid):\n    counter.items = [a]", "SC0420", "changes inside a loop"),
    ("for i in range(0, amount, 0):\n    pass", "SC0102", "the step of a range must be a constant"),
    ("for i in range():\n    pass", "SC0409", "range(...) takes one to three integers"),
    ("for i in reversed(range(0, 9, 2)):\n    pass", "SC0102", "ranges that have no step"),
    ("for i in reversed(counter.items, 1):\n    pass", "SC0409", "reversed(...) takes one list"),
    ("for i in ():\n    pass", "SC0305", "there is nothing in this list"),
    ("x = sum(counter.items, 5)", "SC0409", "sum(...) takes one list"),
    ("x = sum(counter.title)", "SC0305", "this needs integers, not str"),
    ("x = min(k > 1 for k in counter.items)", "SC0305", "`min` needs numbers, text or addresses, not bool"),
    ("x = min(counter.items, default=max(amount, 1))", "SC0409", "`default` must be a simple value"),
    ("x = any(a > b for a in counter.items for b in counter.items)", None, ""),
    ("x = all(k for k in counter.items)", "SC0305", "expected bool, found u64"),
    ("x = counter.items.count(max(amount, 1))", None, ""),
    ("x = [k for k in range(amount)]", "SC0307", "cannot infer the type of"),
    ("x: Annotated[list[u64], Exactly(3)] = [k for k in counter.items]", "SC0305", "a comprehension cannot give"),
    ("counter.items = counter.items + [amount]", None, ""),
    ("x = counter.items + b'a'", "SC0302", "cannot combine"),
    ("counter.items[0:2] = [1, 2]", None, ""),
    ("if counter.items and not counter.title:\n    pass", None, ""),
    ("x: bool = counter.items", "SC0305", "expected bool"),
    ("x = (amount, amount)", None, ""),
    ("x = {1: 2}", "SC0307", "cannot infer the type of this dict"),
    ("x = int(amount)", "SC0102", "calling `int` is not supported"),
    ("x = pow(amount, 2, 7)", "SC0409", "`pow` takes 2 arguments"),
    ("x = str(counter.items)", "SC0305", "str(...) does not work with"),
    ("x = amount.to_bytes(amount, 'little')", "SC0409", "to_bytes takes a constant length"),
    ("x = i64(amount).to_bytes(8, 'little')", "SC0305", "to_bytes needs an unsigned integer"),
    ("x = amount.encode()", "SC0303", "u64 has no `encode`"),
    ("x = counter.title.startswith(b'a')", "SC0305", "expected text"),
    ("x = counter.title.upper()", None, ""),
    ("counter.title.sort()", "SC0303", "has no `sort`"),
    ("print(f'{amount:>5}')", None, ""),
    ("match amount:\n    case [1, 2]:\n        pass", "SC0102", "the pattern `[1, 2]` is not supported"),
    ("match amount:\n" + "".join(f"    case {i}:\n        pass\n" for i in range(61)), "SC0101", "at most 60 cases"),
    ("match missing:\n    case 1:\n        pass", "SC0201", "`missing` is not defined"),
    ("if amount > 5:\n    fee = amount\nprint(fee)", "SC0201", "`fee` may not exist here"),
    ("if amount > 5:\n    fee = amount\nelse:\n    fee = 1\nprint(fee)", None, ""),
    ("if amount > 5:\n    fee = amount\nelse:\n    fee = True\nprint(fee)", "SC0201", "has a different type in each branch: u64 and bool"),
    ("with amount:\n    pass", "SC0102", "`with` works with the program's own functions"),
    # text
    ("x = counter.title.isdigit()", None, ""),
    ("x = counter.title.isidentifier()", "SC0102", "is not supported"),
    ("x = counter.title.upper(1)", "SC0409", "takes no arguments"),
    ("x = counter.title.strip(chars='a')", "SC0409", "takes its arguments without a name"),
    ("x = counter.title.count(5)", "SC0305", "expected"),
    ("x = counter.title.find(amount)", "SC0305", "expected text, found u64"),
    ("x = counter.title['a']", "SC0305", "an index must be an integer"),
    ("x = counter.title[::0]", "SC0102", "the step of a slice must be a constant, and not 0"),
    ("counter.title[0] = 'a'", "SC0411", ""),
    ("x = counter.title.split('')", "SC0306", "the separator is empty"),
    ("x = counter.title.split(',', amount)", "SC0409", "`maxsplit` must be a constant"),
    ("x = (counter.title * 9).split(',')", "SC0307", "need too much memory"),
    ("x = ','.join(counter.items)", "SC0305", "join(...) needs a list of text"),
    ("x = counter.title * amount", "SC0302", "a constant number of times"),
    ("x = ord(amount)", "SC0305", "expected text, found u64"),
    ("x = chr(counter.title)", "SC0305", "chr(...) needs an integer"),
    ("x = f'{amount:>999}'", "SC0102", "the format `>999` does not work"),
    ("x = f'{amount:,x}'", "SC0102", "does not work with integers"),
    ("x = f'{amount:{amount}}'", "SC0102", "a format must be a constant"),
    ("x = f'{amount > 5:>8}'", "SC0305", "a format needs a number or text, not bool"),
    ("x = f'{counter.title!r}'", "SC0102", "`!r` and `=` only work with numbers"),
    ("a, b = counter.title.split(',')\nx = c", "SC0201", "`c` is not defined"),
    # functions inside of functions
    ("f = lambda n: f(n)\nx = f(amount)", "SC0419", "`f` calls itself"),
    ("f = lambda *n: 1", "SC0405", "a lambda can only have plain parameters"),
    ("f = lambda n: (m := n)", "SC0102", "`:=` does not work in a lambda"),
    ("k = amount\nf = lambda n=k: n", "SC0404", "the default value of a parameter must be a constant"),
    ("f = lambda n: n\nx = f()", "SC0409", "`f` is missing `n`"),
    ("f = lambda n: n\nf = amount", "SC0410", "`f` is a function and cannot get a new value"),
    ("f = lambda n: n\nf = lambda n: n", "SC0410", "`f` is a function and cannot get a new value"),
    ("f = lambda n: n\nx = f", "SC0412", "`f` is a function, not a value"),
    ("f: u64 = lambda n: n", "SC0301", "this is not the type of the lambda"),
    ("def f() -> u64:\n    return counter.missing\n", "SC0303", "no field"),
    ("def f(n: u64) -> u64:\n    return f(n)\nx = f(1)", "SC0419", "calls itself"),
    ("if amount > 1:\n    def f() -> u64:\n        return 1\nx = f()", "SC0201", "`f`"),
    ("def f() -> u64:\n    return k\nk = amount\nx = f()", None, ""),
    ("def f() -> u64:\n    return k\nx = f()", "SC0201", "`k` is not defined"),
    ("if amount > 1:\n    pass\nk = amount\ndef f() -> None:\n    nonlocal k\n    k = amount\nf()", "SC0102", "`nonlocal` is not supported"),
    # tuples
    ("t = (amount, True)\nt[0] = 5", "SC0411", "a tuple cannot be changed"),
    ("t = (amount, True)\nx = t[2]", "SC0306", ""),
    ("t = (amount, True)\nfor x in t:\n    pass", "SC0305", "whose values have different types"),
    ("t = ()", "SC0102", "an empty tuple"),
    ("items = counter.items[:]\nt = (items, 1 == 1)\nitems.append(1)", "SC0411", ""),
    # :=
    ("if amount > 1 or (n := amount) > 2:\n    x = n", "SC0201", "`:=` does not always run"),
    ("if amount > 1 and (n := amount) > 2:\n    pass\nx = n", "SC0201", "`:=` does not always run"),
    ("x = (n := amount) if amount > 1 else 5\ny = n", "SC0201", "`:=` does not always run"),
    ("x = 1 < amount < 5 < (n := amount)\ny = n", "SC0201", "`:=` does not always run"),
    # slices, stars, keys
    ("x = counter.items[::0]", "SC0102", "the step of a slice must be a constant, and not 0"),
    ("counter.items[::2] = [1]", "SC0411", "cannot be assigned"),
    ("counter.blob[0:1] = b'a'", "SC0411", "cannot be assigned"),
    ("a, *b, c, d = (amount, amount)", "SC0306", "2 values for 3 names"),
    ("a, *b = (amount, True, amount)", "SC0305", "have different types"),
    ("counter.items.sort(key=lambda k: counter.items)", "SC0305", "the key must be a number"),
    ("counter.items.sort(key=lambda k: counter.items.pop())", "SC0420", "changes while its items are compared"),
    ("x = next(counter.items)", "SC0409", "next(...) takes"),
    ("x = list()", "SC0409", "list(...) takes one list"),
    ("counter.items.extend(k for k in counter.items)", "SC0420", "grows while it is read"),
]


@pytest.mark.parametrize(argnames="body, code, fragment", argvalues=IDIOM_CASES,
                         ids=[c[0].split("\n")[0] for c in IDIOM_CASES])
def test_idioms(body: str, code: str | None, fragment: str) -> None:
    if code is None:
        compile_source(body_source(body))
        return
    d = one(body_errors(body))
    assert d.code == code, d.message
    assert fragment in d.message


CHANGING = """
@struct
class Point:
    x: u64
    def move(self) -> None:
        self.x += 1

ORIGIN: Point = Point(1)

def add(items: Annotated[list[u64], Max(4)], n: u64) -> None:
    items.append(n)

def both(items: Annotated[list[u64], Max(4)], others: Annotated[list[u64], Max(4)]) -> u64:
    items.append(1)
    return u64(len(others))

def with_account(counter: Mut[Counter], items: Annotated[list[u64], Max(4)]) -> None:
    items.append(counter.count)

def show(counter: Counter) -> None:
    {}
"""
"""Functions that change a list or struct of their caller."""
CHANGING_CASES = [
    ("add(counter.items, 1)", None, ""),
    ("add(ORIGIN, 1)", "SC0305", "expected list"),
    ("ORIGIN.move()", "SC0411", "`ORIGIN` cannot be changed, but `ORIGIN.move` changes `self`"),
    ("small: Annotated[list[u64], Max(2)] = [1]\nadd(small, 1)", "SC0305", "expected list[u64] (at most 4), found list[u64] (at most 2)"),
    ("x = both(counter.items, counter.items)", "SC0418", "`both` changes `items`, which is also in `others`"),
    ("a = counter.items\nx = both(counter.items, a)", "SC0418", "`both` changes `items`, which is also in `others`"),
    ("with_account(counter, counter.items)", "SC0418", "which is also in the account `counter`"),
    ("a = counter.items\nadd(a, 1)", None, ""),
    ("a = counter.items\nx = a.pop() + 1", None, ""),
    ("def g(n: Annotated[list[u64], Max(4)] | None) -> None:\n    if n is not None:\n        n.append(1)\ng(counter.items)",
     "SC0305", "`g` changes `n`, so it needs exactly"),
    ("a = counter.items\nadd(counter.items, 1)\nx = a[0]", "SC0422", "`a` is a copy of `counter.items`, which has changed"),
    ("a: Annotated[list[u64], Max(4)] = [amount, 1]\nb = Point(1)\ncounter.items = a[:]\nb.move()", None, ""),
    ("points: Annotated[list[Point], Max(4)] = [Point(1), Point(2)]\nfor p in points:\n    p.move()", None, ""),
    ("points: Annotated[list[Point], Max(4)] = [Point(1), Point(2)]\np = points[0]\npoints.pop(0)\np.move()", "SC0411", "`p` may not be at `points[0]` any more"),
    ("points: Annotated[list[Point], Max(4)] = [Point(1), Point(2)]\nfor p in reversed(points):\n    p.move()", "SC0411", "`p` is a copy"),
    ("def f(items: Annotated[list[u64], Max(4)]) -> None:\n    counter.items = items\n    items.append(1)\nf([1])", "SC0411", ""),
    ("points: Annotated[list[Point], Max(4)] = [Point(1), Point(2)]\ndef f(p: Point, q: Point) -> None:\n    p.x = q.x\nf(points[0], points.pop(0))",
     "SC0420", "another argument of `f` changes `points`"),
    ("def f(*n: u64) -> None:\n    n.append(1)\nf(1)", "SC0411", "`n` cannot be changed"),
    ("def f(n: Annotated[list[u64], Max(4)]) -> None:\n    n = [1]\nf([1])", "SC0410", "cannot assign to parameter"),
    ("def f(n: Annotated[bytes, Max(4)]) -> None:\n    n += b'a'\nf(b'a')", None, ""),
]


@pytest.mark.parametrize(argnames="body, code, fragment", argvalues=CHANGING_CASES, ids=[c[0] for c in CHANGING_CASES])
def test_functions_that_change_arguments(body: str, code: str | None, fragment: str) -> None:
    source = body_source(body).replace("\nLIMIT:", CHANGING.format("pass") + "\nLIMIT:")
    if code is None:
        compile_source(source)
        return
    d = one(errors(source))
    assert d.code == code, d.message
    assert fragment in d.message


def test_change_of_a_list_in_a_read_only_account() -> None:
    d = one(errors(body_source("pass").replace("\nLIMIT:", CHANGING.format("add(counter.items, 1)") + "\nLIMIT:")))
    assert d.code == "SC0411"
    assert "it is read-only" in d.message


DICTS = """
Votes = Annotated[dict[u8, u64], Max(4)]
Tags = Annotated[set[u64], Max(4)]
Groups = Annotated[dict[u8, Annotated[list[u64], Max(3)]], Max(4)]

@struct
class Point:
    x: u64

def vote(votes: Votes, key: u8) -> u64:
    votes[key] = 5
    return 1

def run(votes: Votes, tags: Tags, groups: Groups, amount: u64) -> None:
"""
DICT_CASES = [
    ("votes[1] = 5\nvotes[1] += amount\ndel votes[1]", None, ""),
    ("groups.setdefault(1, []).append(amount)", None, ""),
    ("both: Annotated[dict[u8, u64], Max(8)] = votes | {1: 2}\nboth.update({k: amount for k in votes})", None, ""),
    ("both: Votes = votes.copy()\nfor k in both:\n    both = {a: b for a, b in both.items() if a != k}", "SC0420",
     "`both` gets a new value inside a loop"),
    ("x = {}", "SC0307", "cannot infer the type of this dict"),
    ("x = set()", "SC0307", "cannot infer the type of this set"),
    ("x = {1, 2}", "SC0307", "cannot infer the type of this set"),
    ("x = votes[amount]", "SC0305", "expected u8, found u64"),
    ("x = votes[300]", "SC0306", "300 does not fit in u8"),
    ("votes['a'] = 1", "SC0305", "expected u8"),
    ("votes = {}", "SC0410", "cannot assign to parameter `votes`"),
    ("x: Annotated[dict[u8, u64], Max(1)] = {1: 1, 2: 2}", "SC0306", "2 keys do not fit dict[u8, u64] (at most 1)"),
    ("x: Annotated[set[u8], Max(1)] = {1, 2}", "SC0306", "2 items do not fit set[u8] (at most 1)"),
    ("x: dict[u8, u64] = {}", "SC0301", "is not a supported value type"),
    ("x: dict = {}", "SC0301", "`dict` needs a maximum size"),
    ("x: Annotated[dict[u8, u64], Exactly(2)] = {}", "SC0301", "a dict has a maximum size, not an exact one"),
    ("x: Annotated[dict[u8], Max(2)] = {}", "SC0301", "needs a type of keys and one of values"),
    ("x: Annotated[set[u8, u8], Max(2)] = set()", "SC0301", "needs one type"),
    ("x: Annotated[dict[Point, u8], Max(2)] = {}", "SC0301", "Point cannot be a key of a dict"),
    ("x: Annotated[set[Annotated[list[u8], Max(2)]], Max(2)] = set()", "SC0301", "cannot be in a set"),
    ("x = votes.keys()", "SC0102", "`votes.keys()` changes with the dict"),
    ("x = votes.items()", "SC0102", "changes with the dict"),
    ("for k, a in zip(votes, tags):\n    del votes[k]", "SC0420", "`votes` changes inside a loop over it with `zip`"),
    ("groups.setdefault(1, [0])[0] = u64(len(groups))", "SC0102", "`setdefault` needs a dict, key and values without calls"),
    ("for k in reversed(votes):\n    pass", "SC0102", "`reversed` does not work with a dict or set"),
    ("x = tags[0]", "SC0303", "has no items"),
    ("del tags[0]", "SC0303", "has no items with a key"),
    ("x = tags.add(1)", "SC0409", "`tags.add` does not return a value"),
    ("x = votes.update({1: 2})", "SC0409", "`votes.update` does not return a value"),
    ("votes.get(1)", "SC0101", "this expression has no effect"),
    ("x = votes.get(key=1)", "SC0409", "`get` takes its arguments without a name"),
    ("x = votes.get()", "SC0409", "`get`"),
    ("votes.append(1)", "SC0303", "has no `append`"),
    ("x = votes < votes", "SC0302", "can only be compared with == and !="),
    ("x = votes & votes", "SC0302", "this operator does not work with dict"),
    ("x = tags + tags", "SC0302", "this operator does not work with set"),
    ("x = tags | votes", "SC0305", "expected set[u64]"),
    ("d: Votes = {}\nx = d | {1: vote(d, 2)}", "SC0422", "the right side changes `d`, which the left side also uses"),
    ("d: Votes = {}\nx = d == {1: vote(d, 2)}", "SC0422", "the right side changes `d`"),
    ("d: Votes = {}\nx = {1: vote(d, 2)} | d", None, ""),
    ("tags |= [1]", "SC0305", "expected set[u64]"),
    ("x = groups.copy()", "SC0411", "would be the same object in two dicts"),
    ("a = groups[1]\na.append(1)", "SC0411", "`a` is a copy"),
    ("a = groups[1]\ngroups[1].append(1)\nx = a[0]", "SC0422", "`a` is a copy of `groups[...]`"),
    ("a = groups[1]\ngroups.pop(2)\nx = a[0]", None, ""),
    ("a = groups.get(1)\ngroups[1] = [1]\nif a is not None:\n    x = a[0]", None, ""),
    ("a = groups.get(1)\ngroups[1].append(1)\nx = a is None", "SC0422", "is a copy of"),
    ("for a in groups.values():\n    a.append(1)", "SC0411", "`a` is a copy"),
    ("for k, a in groups.items():\n    a.append(1)", "SC0411", "`a` is a copy"),
    ("a: Annotated[list[u64], Max(3)] = [1]\ngroups[1] = a\na.append(1)", "SC0411", "`a` is a copy"),
    ("a: Annotated[list[u64], Max(3)] = [1]\nx: Groups = {1: a}", "SC0411", "would be the same object in two lists"),
    ("for k in groups:\n    for a in groups[k]:\n        groups[k] = [1]", "SC0420", "gets a new value inside a loop over it"),
    ("x = votes\nvotes[1] = 1\ny = len(x)", "SC0422", "`x` is a copy of `votes`"),
    ("a = votes\na[1] = 5", "SC0411", "`a` is a copy"),
    ("x = dict(a=1)", "SC0409", "dict(...) takes one value to copy"),
    ("x = f'{votes}'", "SC0305", "cannot print dict[u8, u64]"),
    ("print(tags)", "SC0305", "cannot print set[u64]"),
    ("x = str(tags)", "SC0305", "str(...) does not work with set[u64]"),
    ("x = frozenset(tags)", "SC0102", "calling `frozenset` is not supported"),
]


@pytest.mark.parametrize(argnames="body, code, fragment", argvalues=DICT_CASES, ids=[c[0] for c in DICT_CASES])
def test_dicts_and_sets(body: str, code: str | None, fragment: str) -> None:
    lines = "".join(f"    {line}\n" for line in body.splitlines())
    source = HEADER + DICTS + lines + "@instruction\ndef noop() -> None:\n    pass\n"
    if code is None:
        compile_source(source)
        return
    d = one(errors(source))
    assert d.code == code, d.message
    assert fragment in d.message


COUNTER = """
@account
class Counter:
    count: u64

"""
OPTIONAL = COUNTER + """
def helped(member: Counter, by: u64) -> u64:
    return member.count + by

@instruction
def run(authority: Signer, member: Counter | None, helper: Signer | None, amount: u64) -> u64:
"""
OPTIONAL_CASES = [
    ("return member.count", "SC0423", "the account `member` may be missing here"),
    ("return helped(member, 1)", "SC0423", "may be missing"),
    ("if member is not None:\n    return member.count\nreturn 0", None, ""),
    ("if member is not None:\n    return 0\nreturn member.count", "SC0423", "may be missing"),
    ("if member is None:\n    return 0\nreturn helped(member, 1)", None, ""),
    ("if member is None:\n    print(amount)\nreturn member.count", "SC0423", "may be missing"),
    ("if not member is None and member.count > 1:\n    return member.count\nreturn 0", None, ""),
    ("if member is not None or amount > 1:\n    return member.count\nreturn 0", "SC0423", "may be missing"),
    ("if member is None or member.count > 1:\n    return 0\nreturn member.count", None, ""),
    ("if member is None and amount > 1:\n    return 0\nreturn member.count", "SC0423", "may be missing"),
    ("if member is None or helper is None:\n    return 0\nreturn member.count if helper.key == authority.key else 1", None, ""),
    ("return member.count if member is not None else 0", None, ""),
    ("return 0 if member is not None else member.count", "SC0423", "may be missing"),
    ("require(member is not None, 'no member')\nreturn member.count", None, ""),
    ("require(member is not None and member.count > 1, 'no member')\nreturn member.count", None, ""),
    ("require(member is not None or amount > 1, 'no member')\nreturn member.count", "SC0423", "may be missing"),
    ("assert member is not None\nreturn member.count", None, ""),
    ("while member is not None and amount > member.count:\n    return member.count\nreturn 0", None, ""),
    ("while member is not None:\n    break\nreturn member.count", "SC0423", "may be missing"),
    ("for i in range(3):\n    if member is None:\n        break\n    print(member.count)\nreturn 0", None, ""),
    ("for i in range(3):\n    if member is None:\n        break\nreturn member.count", "SC0423", "may be missing"),
    ("if member is None:\n    raise ValueError('no member')\nreturn member.count", None, ""),
    ("if amount > 1:\n    require(member is not None, 'x')\nelse:\n    require(member is not None, 'y')\nreturn member.count", None, ""),
    ("if amount > 1:\n    require(member is not None, 'x')\nreturn member.count", "SC0423", "may be missing"),
    ("match amount:\n    case 1:\n        require(member is not None, 'x')\n    case _:\n        pass\nreturn member.count", "SC0423", "may be missing"),
    ("def inner() -> u64:\n    return member.count\nreturn inner()", "SC0423", "may be missing"),
    ("assert member is not None\ndef inner() -> u64:\n    return member.count\nreturn inner()", None, ""),
    ("def inner() -> u64:\n    return 0 if member is None else member.count\nreturn inner()", None, ""),
    ("f = lambda n: member.count + n\nreturn f(1)", "SC0423", "may be missing"),
    ("return sum(member.count for i in range(3))", "SC0423", "may be missing"),
    ("return sum(member.count for i in range(3) if member is not None)", None, ""),
    ("if member == None:\n    return 0\nreturn 1", "SC0423", "may be missing"),
    ("if member:\n    return 0\nreturn 1", "SC0423", "may be missing"),
    ("if authority is None:\n    return 0\nreturn 1", "SC0305", "the account `authority` is always there"),
]


@pytest.mark.parametrize(argnames="body, code, fragment", argvalues=OPTIONAL_CASES, ids=[c[0] for c in OPTIONAL_CASES])
def test_optional_accounts(body: str, code: str | None, fragment: str) -> None:
    source = HEADER + OPTIONAL + "".join(f"    {line}\n" for line in body.splitlines())
    if code is None:
        compile_source(source)
        return
    d = one(errors(source))
    assert d.code == code, d.message
    assert fragment in d.message


@pytest.mark.parametrize(argnames="code, wanted, fragment", argvalues=[
    ("@instruction\ndef run(payer: Payer | None) -> None:\n    pass", "SC0408", "the payer cannot be optional"),
    ("@instruction\ndef run(t: Transaction | None) -> None:\n    pass", "SC0408", "`Transaction` cannot be optional"),
    ("def helper(c: Counter | None) -> None:\n    pass\n\n@instruction\ndef run() -> None:\n    pass", "SC0405",
     "only instructions can take an optional account"),
    ("@struct\nclass Box:\n    c: Wallet | None\n\n@instruction\ndef run() -> None:\n    pass", "SC0301",
     "`Wallet | None` is an optional account, not a value"),
    ("@instruction\ndef run(c: Mut[Counter | None]) -> None:\n    pass", "SC0408", "is not an account type"),
])
def test_where_accounts_can_be_optional(code: str, wanted: str, fragment: str) -> None:
    d = one(errors(HEADER + COUNTER + code + "\n"))
    assert d.code == wanted, d.message
    assert fragment in d.message


def test_constant_dict_has_no_key_twice() -> None:
    source = HEADER + "D: Annotated[dict[u8, u8], Max(3)] = {1: 2, 1: 3}\n@instruction\ndef noop() -> None:\n    pass\n"
    d = one(errors(source))
    assert (d.code, d.message) == ("SC0404", "this key is there twice")


DEFINITION_CASES = [
    ("def f(x: u64 = 1, y: u64 = 2) -> u64:\n    return x + y\n", None, ""),
    ("def f(x: u64, y: Annotated[list[u64], Max(2)] = []) -> u64:\n    return x\n", "SC0404", "must be a constant"),
    ("def f(x: u64 = missing) -> u64:\n    return x\n", "SC0201", "`missing` is not defined"),
    ("def f(x: Signer = 1) -> None:\n    pass\n", "SC0405", "an account cannot have a default value"),
    ("@instruction\ndef f(x: u64 = 1) -> None:\n    pass\n", "SC0405", "parameters of an instruction cannot have default"),
    ("@instruction\ndef f() -> tuple[u64, u64]:\n    return 1, 2\n", "SC0301", "an instruction cannot return a tuple"),
    ("def f() -> tuple[u64, u64]:\n    return 1, 2, 3\n", "SC0306", "3 values do not fit tuple[u64, u64]"),
    ("def f() -> tuple[u64, u64]:\n    return 1, 2\ndef g() -> u64:\n    t = f()\n    return t[2]\n", "SC0306", "must be a number in it"),
    ("@struct\nclass P:\n    a: u64\n    def twice(self) -> u64:\n        return self.a * 2\n", None, ""),
    ("@struct\nclass P:\n    a: u64\n    def a(self) -> u64:\n        return 1\n", "SC0203", "defined more than once"),
    ("@struct\nclass P:\n    a: u64\n    def set(self) -> None:\n        self.a = 1\n", None, ""),
    ("@struct\nclass P:\n    a: u64\n    def __eq__(self) -> bool:\n        return True\n", "SC0405", "special method"),
    ("@struct\nclass P:\n    a: u64\n    def b(self) -> u64:\n        return self.b()\n", "SC0419", "calls itself"),
    ("@struct\nclass P:\n    a: u64 = 1\n    b: u64\n", "SC0404", "needs a default value"),
    ("@event\nclass P:\n    a: u64\n    def b(self) -> u64:\n        return 1\n", "SC0101", "an event cannot have methods"),
    ("class Color(Enum):\n    RED = 0\n    BLUE = 1\nX: Color = Color(2)\n", "SC0306", "no variant with the value 2"),
    ("class Color(Enum):\n    RED = 0\n    BLUE = 1\ndef f(c: Color) -> u64:\n    match c:\n        case Color.RED:\n"
     "            return 1\n        case Color.BLUE:\n            return 2\n", None, ""),
    ("class Color(Enum):\n    RED = 0\n    BLUE = 1\ndef f(c: Color) -> u64:\n    match c:\n        case Color.RED:\n"
     "            return 1\n", "SC0416", "must return a u64 on every path"),
]


@pytest.mark.parametrize(argnames="src, code, fragment", argvalues=DEFINITION_CASES)
def test_definitions(src: str, code: str | None, fragment: str) -> None:
    src = HEADER + src + "@instruction\ndef noop() -> None:\n    pass\n"
    if code is None:
        compile_source(src)
        return
    d = one(errors(src))
    assert d.code == code, d.message
    assert fragment in d.message


LIST_CASES = [
    ("counter.count += 1 if amount > 5 else 2", None, ""),
    ("counter.small -= 1 if amount > 5 else 300", "SC0306", "300 does not fit in u8"),
    ("x = amount == (1 if counter.small > 5 else 2)", None, ""),
    ("x = authority.key < counter.authority", None, ""),
    ("x = counter.title < \"b\"", None, ""),
    ("x = missing + 1\ny = x + 1\ncounter.count = y", "SC0201", "`missing` is not defined"),
    ("x: float = 1\ncounter.count = x", "SC0303", "floating-point numbers"),
    ("counter.items.insert(-1, 5)", "SC0305", "an index must be an unsigned integer"),
    ("counter.items.insert(5)", "SC0409", "`insert` is missing `value`"),
    ("counter.items.remove(counter.small)", "SC0305", "expected u64, found u8"),
    ("counter.grid.insert(0, 1)", "SC0303", "has no `insert`"),
    ("del counter.grid[0]", "SC0303", "has no `del`"),
    ("del counter", "SC0102", "`del` removes one item of a list"),
    ("x = counter.grid[-3]", "SC0306", "index -3 is out of range"),
    ("x = counter.blob.index(1)", "SC0303", "has no `index`"),
    ("for i, x in counter.items:\n    pass", "SC0305", "cannot unpack u64"),
    ("for x in enumerate(counter.items):\n    pass", "SC0102", "enumerate needs two variables"),
    ("for x, x in enumerate(counter.items):\n    pass", "SC0203", "`x` is already defined"),
    ("x = mul_div(amount, 5)", "SC0409", "`mul_div` is missing `divisor`"),
    ("x = mul_div(1, 2, 3)", "SC0307", "cannot infer the integer type of `mul_div`"),
    ("x = mul_div(amount, counter.small, 3)", "SC0305", "expected u64, found u8"),
    ("x = isqrt(i64(5))", "SC0302", "`isqrt` needs unsigned integers"),
    ("counter.title = f\"{counter.title:+}\"", "SC0102", "the format `+` does not work with text"),
    ("x = f\"{counter.items}\"", "SC0305", "cannot print"),
]


@pytest.mark.parametrize(argnames="body, code, fragment", argvalues=LIST_CASES)
def test_lists_and_arithmetic(body: str, code: str | None, fragment: str) -> None:
    if code is None:
        compile_source(body_source(body))
        return
    d = one(body_errors(body))
    assert d.code == code
    assert fragment in d.message


def test_a_broken_parameter_is_one_error() -> None:
    d = one(body_errors(body="transfer_lamports(authority, other, amount)",
                        params="authority: Mut[Signer], other: Init[Wallet], amount: u64"))
    assert (d.code, d.message) == ("SC0408", "`Init[Wallet]` is not supported")


@pytest.mark.parametrize(argnames=("method", "parameter", "body", "message"), argvalues=[
    ("transfer_lamports(self, target, 1)", "Init", "v.use(target, program)", "`v` is created when the instruction ends"),
    ("transfer_lamports(self, self, 1)", "Mut", "v.use(target, program)", "cannot send lamports to itself"),
    ("invoke(program, accounts=[self], data=[u8(1)])", "Mut", "v.use(target, program)",
     "a method cannot say if the called program may change `self`"),
])
def test_self_as_an_account(method: str, parameter: str, body: str, message: str) -> None:
    source = HEADER + pda(seeds="return ('v', self.n)", extra=(
        f"    def use(self, target: Mut[Wallet], program: Program) -> None:\n        self.owner = target.key\n        {method}\n"))
    source = source.split("@instruction")[0] + (
        f"@instruction\ndef f(p: Payer, v: {parameter}[V], target: Mut[Wallet], program: Program) -> None:\n"
        + ("    v.n = 1\n" if parameter == "Init" else "") + f"    {body}\n")
    d = one(errors(source))
    assert d.code == "SC0418"
    assert message in d.message


def test_hint_of_a_comparison_with_a_call() -> None:
    d = one(body_errors("a = counter.small + max(amount, 2)"))
    assert d.hint == "convert explicitly, e.g. u64(counter.small)"


def test_a_wrong_type_alias_is_one_error() -> None:
    source = HEADER + """
Names = Annotated[list[Names], Max(4)]

@instruction
def fill(payer: Payer, names: Names) -> None:
    print("hello")
"""
    d = one(errors(source))
    assert (d.code, d.message) == ("SC0301", "`Names` is not a supported value type")


@pytest.mark.parametrize(argnames="line, message", argvalues=[
    ("ROW: Annotated[list[u64], Max(3)] = [1, 2]", "`ROW` needs `Exactly(...)` instead of `Max(...)`"),
    ("ROW: Annotated[list[bytes32], Exactly(1)] = [sha256(b'a')]", "`ROW` must be a constant value"),
])
def test_constant_lists(line: str, message: str) -> None:
    source = HEADER + f"""
bytes32 = Annotated[bytes, Exactly(32)]
{line}

@instruction
def show(payer: Payer) -> None:
    print("hello")
"""
    d = one(errors(source))
    assert (d.code, d.message) == ("SC0404", message)


def test_a_constant_list_never_changes() -> None:
    source = HEADER + """
ROW: Annotated[list[u64], Exactly(2)] = [1, 2]

@instruction
def show(payer: Payer) -> None:
    ROW[0] = 5
"""
    assert one(errors(source)).code == "SC0411"


def test_a_broken_constant_is_one_error() -> None:
    source = HEADER + """
FEE: u8 = 300
FEES: Annotated[list[u8], Exactly(1)] = [FEE]

@instruction
def show(payer: Payer) -> None:
    x = FEES[0] + FEE
"""
    assert one(errors(source)).code == "SC0306"


def test_a_smaller_list_must_be_copied() -> None:
    source = HEADER + """
@account
class Box:
    items: Annotated[list[u64], Max(4)]

@instruction
def fill(box: Mut[Box], few: Annotated[list[u64], Max(2)]) -> None:
    box.items = few[:]
    box.items = few
"""
    d = one(errors(source))
    assert d.code == "SC0305" and d.hint is not None and "`few[:]`" in d.hint


def test_a_missing_decorator_is_one_error() -> None:
    source = HEADER + """
class Point:
    x: u64

@account
class Map:
    start: Point
    points: Annotated[list[Point], Max(4)]

@instruction
def move(map: Mut[Map], x: u64) -> None:
    map.start.x = x
    map.points[0].x = x
"""
    assert one(errors(source)).code == "SC0402"


ACCOUNT_LIST_CASES = [
    ("x = many[0]", "SC0418", "can only be used in a `for` loop"),
    ("for a in many:\n    for b in many:\n        pass", "SC0418", "runs inside another one"),
    ("for a in many:\n    close_account(a, authority)", "SC0417", "outside loops"),
    ("invoke(program, accounts=[*many], data=b'')", "SC0418", "can only pass on a `list[AnyAccount]`"),
    ("for a in many:\n    a.missing = 1", "SC0303", "has no field `missing`"),
]


@pytest.mark.parametrize(argnames="body, code, fragment", argvalues=ACCOUNT_LIST_CASES)
def test_account_lists(body: str, code: str, fragment: str) -> None:
    d = one(body_errors(body=body, params="authority: Mut[Signer], program: Program, many: list[Mut[Counter]]"))
    assert d.code == code
    assert fragment in d.message


def test_a_token_needs_a_name() -> None:
    params = "payer: Payer, mint: Mut[Signer]"
    d = one(body_errors(body='create_mint(payer, mint, payer.key, 0, symbol="X")', params=params))
    assert d.code == "SC0409"
    assert "also needs a name" in d.message


# (body, code, message fragment) with the parameters `counter`, `transaction` and `amount`
TRANSACTION_CASES = [
    ("f: u64 = 1\nprint(transaction.instructions[0].calls(f))", "SC0409", "`f` is a variable here"),
    ("x = transaction.instructions[0]\nx = transaction.instructions[1]", "SC0410", "`x` is an instruction"),
    ("x = transaction.instructions[0]\nprint(x)", "SC0412", "`x` is an instruction, not a value"),
    ("print(transaction.instructions[0])", "SC0412", "an instruction cannot be used as a value"),
    ("print(transaction.instructions)", "SC0412", "the instructions cannot be used as a value"),
    ("print(transaction.size)", "SC0303", "a Transaction has no attribute `size`"),
    ("print(transaction.instructions[0].data)", "SC0303", "an instruction has no attribute `data`"),
    ("print(transaction.instructions[0].accounts)", "SC0412", "the accounts of an instruction"),
    ("require(transaction.instructions[0].runs(), \"no\")", "SC0303", "an instruction has no method `runs`"),
    ("require(transaction.instructions[0].calls(amount), \"no\")", "SC0409", "calls(...) takes an instruction"),
    ("require(transaction.instructions[0].calls(), \"no\")", "SC0409", "calls(...) takes an instruction"),
    ("require(transaction.instructions[0].calls(run, count=address_of(counter)), \"no\")", "SC0409",
     "`run` has no account `count`"),
    ("require(transaction.instructions[0].calls(run, counter=amount), \"no\")", "SC0305", "expected Address"),
    ("require(transaction.instructions[0].verifies(counter.authority), \"no\")", "SC0409", "verifies(...) takes"),
    ("require(transaction.instructions[0].verifies(amount, amount), \"no\")", "SC0305", "expected Address"),
]


@pytest.mark.parametrize(argnames="body, code, fragment", argvalues=TRANSACTION_CASES)
def test_transaction(body: str, code: str, fragment: str) -> None:
    d = one(body_errors(body=body, params="counter: Counter, transaction: Transaction, amount: u64"))
    assert d.code == code
    assert fragment in d.message


def test_transaction_can_only_be_read() -> None:
    d = one(body_errors(body="pass", params="transaction: Mut[Transaction]"))
    assert d.code == "SC0408"
    assert d.hint == "write `transaction: Transaction`"


def test_a_function_changes_what_it_also_gets_as_a_copy() -> None:
    source = HEADER + STATE + """
def fill(s: Mut[State], pair: Pair) -> u64:
    s.pairs[0].a = 0
    return pair.{field}

@instruction
def f(s: Mut[State]) -> None:
    pair = s.pairs[0]
    x = fill(s, pair)
"""
    d = one(errors(source.format(field="a")))
    assert d.code == "SC0422"
    assert "changes `s.pairs[0].a`, and also gets a copy of it as `pair`" in d.message
    compile_source(source.format(field="b"))


@pytest.mark.parametrize(argnames="body", argvalues=[
    "s.keep(s.pairs[0])\n    s.pair.a = 5",
    "s.pair = s.best()\n    s.pair.a = 5",
    "s.keep(s.best())\n    s.pairs[0].a = 5",
    "s.pairs.append(s.pair)\n    s.reset_pair()",
    "p = Pair(1, 1)\n    s.keep(p)\n    p.a = 5",
])
def test_the_same_object_through_methods(body: str) -> None:
    methods = """
    def keep(self, pair: Pair) -> None:
        self.pair = pair
    def best(self) -> Pair:
        return self.pairs[0]
    def reset_pair(self) -> None:
        self.pair.a = 0
"""
    source = HEADER + STATE.replace("    def next(self)", methods.strip("\n") + "\n    def next(self)", 1)
    d = one(errors(source + f"@instruction\ndef f(s: Mut[State]) -> None:\n    {body}\n"))
    assert d.code == "SC0411"


def test_every_code_is_tested() -> None:
    folder = Path(frontend.__file__).parent
    used = {code for path in folder.glob("*.py")
            for code in re.findall(pattern=r'"(SC0\d{3})"', string=path.read_text())}
    assert used - set(re.findall(pattern=r"SC0\d{3}", string=Path(__file__).read_text())) == set()


def test_syntax_error() -> None:
    d = one(errors("def f(:\n"))
    assert d.code == "SC0100"
    assert d.span.line == 1


def test_unimported_type_hint() -> None:
    d = one(errors("from suncoil import account, instruction, Signer\n@account\nclass A:\n    x: u64\n"
                   "@instruction\ndef f(s: Signer) -> None:\n    pass\n"))
    assert d.code == "SC0201"
    assert d.hint == "add `from suncoil import u64`"


def test_many_errors_reported_in_one_run() -> None:
    diags = body_errors("counter.small = 999\ncounter.missing = 1\nx = 5\ntry:\n    pass\nfinally:\n    pass")
    assert [d.code for d in diags] == ["SC0306", "SC0303", "SC0307", "SC0102"]


def test_render() -> None:
    src = HEADER + ACCOUNT + "\n@instruction\ndef run(counter: Mut[Counter]) -> None:\n    counter.small = 999\n"
    (d,) = errors(src)
    text = d.render(path="counter.py", source=src)
    assert text == (
        "error[SC0306]: 999 does not fit in u8 (0..=255)\n"
        "  --> counter.py:20:21\n"
        "   |\n"
        "20 |     counter.small = 999\n"
        "   |                     ^^^"
    )


CLASS_CASES = [
    ("@account\nclass A(S, E):\n    x: u64\n", "SC0101", "can inherit from one class"),
    ("@struct\nclass A(Later):\n    x: u64\n\n@struct\nclass Later:\n    y: u64\n", "SC0201", "is defined after"),
    ("@struct\nclass A(A):\n    x: u64\n", "SC0201", "is defined after"),
    ("@struct\nclass A(Counter):\n    x: u64\n", "SC0101", "a @struct class cannot inherit from `Counter`"),
    ("@event\nclass A(Counter):\n    x: u64\n", "SC0101", "an @event class cannot inherit from `Counter`"),
    ("@account\nclass A(E):\n    x: u64\n", "SC0101", "cannot inherit from `E`"),
    ("@struct\nclass A(S):\n    y: u64\n", "SC0404", "needs a default value"),
    ("@struct\nclass A(S):\n    def m(self) -> u64:\n        return super().other()\n", "SC0102", "calling `super().other` is not supported"),
    ("@struct\nclass A(S):\n    @classmethod\n    def new(cls) -> S:\n        return cls(1)\n", "SC0305", "expected S, found A"),
    ("@account\nclass A:\n    LIMIT: u64 = 5\n", "SC0404", "cannot have a default value"),
    ("@account\nclass A:\n    x: u64\n    LIMIT = now\n", "SC0201", "`now` is not defined"),
    ("@account\nclass A:\n    x: u64\n    LIMIT = isqrt(u64(4))\n", "SC0404", "`A.LIMIT` must be a constant value"),
    ("@struct\nclass A:\n    x: u64\n    @property\n    def m(self) -> None:\n        pass\n", "SC0406", "must return a value"),
    ("@struct\nclass A:\n    x: u64\n    @property\n    def m(self, y: u64) -> u64:\n        return y\n", "SC0405", "no parameters"),
    ("@account\nclass A:\n    x: u64\n    @property\n    def m(self) -> u64:\n        self.x += 1\n        return 1\n",
     "SC0405", "the property `m` changes something"),
    ("@struct\nclass A:\n    x: u64\n    @m.setter\n    def m(self, y: u64) -> None:\n        pass\n", "SC0402", "cannot have the decorator"),
    ("@struct\nclass A:\n    x: u64\n    @classmethod\n    def m() -> u64:\n        return 1\n", "SC0405", "is `cls`"),
    ("@struct\nclass A:\n    x: u64\n    def m() -> u64:\n        return 1\n", "SC0405", "is `self`"),
    ("def f(s: S) -> u64:\n    return S.LIMIT\n", "SC0303", "the class `S` has no constant `LIMIT`"),
    ("def f(s: S) -> u64:\n    return s.half()\n", "SC0409", "`s.half` is a property"),
    ("def f(s: S) -> u64:\n    return S.half\n", "SC0303", "has no constant `half`"),
    ("class Poor(Exception):\n    code = 5\n", "SC0404", "is not allowed in an exception class"),
    ("class Poor(Exception):\n    pass\n\ndef f() -> None:\n    raise Poor(1)\n", "SC0409", "must be a string literal"),
    ("class Poor(Exception):\n    pass\n\ndef f() -> None:\n    raise Poor\n", None, ""),
]


@pytest.mark.parametrize(argnames=("src", "code", "fragment"), argvalues=CLASS_CASES)
def test_classes(src: str, code: str | None, fragment: str) -> None:
    before = "class E(Enum):\n    A = 0\n\n@struct\nclass S:\n    x: u64 = 1\n    @property\n    def half(self) -> u64:\n        return self.x // 2\n\n"
    after = "\n@instruction\ndef run(payer: Payer) -> None:\n    pass\n"
    if code is None:
        compile_source(source=HEADER + ACCOUNT + before + src + after, path="test.py")
        return
    error = one(errors(HEADER + ACCOUNT + before + src + after))
    assert (error.code, fragment in error.message) == (code, True), error


def test_an_inherited_error_is_reported_once() -> None:
    src = "@struct\nclass A:\n    x: u64\n    def m(self) -> u64:\n        return self.y\n\n@struct\nclass B(A):\n    z: u64\n"
    assert "has no attribute `y`" in one(errors(HEADER + src + "\n@instruction\ndef run(p: Payer) -> None:\n    pass\n")).message


def test_a_class_inherits_from_another_file(tmp_path: Path) -> None:
    (tmp_path / "base.py").write_text(
        "from typing import Annotated, ClassVar, Self\nfrom suncoil import Address, Max, struct, u64\nROOM = 3\n@struct\nclass Owned:\n"
        "    LIMIT: ClassVar[u64] = ROOM\n    owner: Address\n    tags: Annotated[str, Max(ROOM)]\n"
        "    def room(self) -> u64:\n        return ROOM + self.LIMIT\n"
        "    @classmethod\n    def of(cls, owner: Address) -> Self:\n        return cls(owner, \"\")\n")
    main = tmp_path / "main.py"
    main.write_text(
        "from base import Owned\nfrom suncoil import Init, Payer, Seed, account, instruction, struct, u64\n"
        "@struct\nclass Item(Owned):\n    pass\n@account\nclass Vault(Owned):\n    PREFIX = \"vault\"\n    count: u64\n"
        "    def seeds(self) -> tuple[Seed, ...]:\n        return (self.PREFIX, self.owner)\n"
        "@instruction\ndef run(payer: Payer, vault: Init[Vault]) -> None:\n    vault.owner = Item.of(payer.key).owner\n    vault.count = vault.room()\n")
    program = compile_file(main)
    assert [field.name for field in program.accounts[0].fields] == ["owner", "tags", "count", "bump"]


def test_quoted_types() -> None:
    """Python needs quotes for a class that is not complete yet."""
    source = HEADER + """
class Side(Enum):
    LEFT = 0
    RIGHT = 1

    def other(self, *, maybe: "Side | None" = None) -> "Side":
        return Side.LEFT if self == Side.RIGHT else Side.RIGHT

@instruction
def run(side: "Side", many: "Annotated[list['Side'], Max(2)]") -> "Side":
    both: "Annotated[list[Side], Max(2)]" = many
    first = both[0]
    return first.other()
"""
    program = compile_source(source)
    assert str(program.instructions[0].returns) == "Side"
    assert "`Sid` is not a supported value type" in errors(source.replace('side: "Side"', 'side: "Sid"'))[0].message
    assert "is not a supported value type" in errors(source.replace('side: "Side"', 'side: "a type"'))[0].message


def test_a_docstring_in_a_class_that_inherits() -> None:
    source = HEADER + """
@account
class Owned:
    owner: Address

@account
class Vault(Owned):
    \"\"\"Keeps money.\"\"\"

    balance: u64

@instruction
def run(vault: Vault) -> u64:
    return vault.balance
"""
    assert [field.name for field in compile_source(source).accounts[1].fields] == ["owner", "balance"]


def test_an_endless_loop_needs_no_return_after_it() -> None:
    source = HEADER + "@instruction\ndef run(n: u64) -> u64:\n    k = n\n    while True:\n        k += 1\n        if k > 9:\n            {}\n"
    compile_source(source.format("return k"))
    assert one(errors(source.format("break"))).code == "SC0416"


def test_a_list_made_from_a_wrong_variable_is_one_error() -> None:
    assert one(body_errors("xs = [x for x in wrong]\nys = [x for x in xs if x > max(1, 2)]")).code == "SC0201"


def test_hints_that_say_what_to_write() -> None:
    choice = "@instruction\ndef run(s: Mut[Signer], a: Mut[Wallet], b: Mut[Wallet], n: u64) -> None:\n" \
             "    transfer_lamports(s, a if n > 1 else b, n)\n"
    method = "@account\nclass V:\n    owner: Address\n    def seeds(self) -> tuple[Seed, ...]:\n        return (self.owner,)\n" \
             "    def start(self, owner: Address) -> None:\n        self.owner = owner\n" \
             "@instruction\ndef run(p: Payer, v: Init[V]) -> None:\n    v.start(p.key)\n"
    text = "@instruction\ndef run(long: Annotated[str, Max(9)]) -> None:\n    short: Annotated[str, Max(3)] = long\n    print(short)\n"
    for source, hint in [(choice, "use an `if` statement"), (method, "in the instruction that creates the account"),
                         (text, "`long[:]`")]:
        found = errors(HEADER + source)[0]
        assert found.hint is not None and hint in found.hint, found
    compile_source(HEADER + text.replace("= long", "= long[:]"))
