"""Programs the front end rejects: one case per diagnostic, with its code,
message and location."""

from __future__ import annotations

import pytest

from suncoil.compiler.diagnostics import CompileError, Diagnostic
from suncoil.compiler.frontend import compile_source

HEADER = "from suncoil import Address, Init, Mut, Signer, account, instruction, require, u8, u64, i64\n"
ACCOUNT = """
@account
class Counter:
    authority: Address
    count: u64
    small: u8
"""


def errors(src: str) -> list[Diagnostic]:
    with pytest.raises(CompileError) as e:
        compile_source(src, "test.py")
    return e.value.diagnostics


def body_errors(body: str, params: str = "authority: Signer, counter: Mut[Counter], amount: u64") -> list[Diagnostic]:
    src = HEADER + ACCOUNT + f"\n@instruction\ndef run({params}) -> None:\n"
    src += "".join(f"    {line}\n" for line in body.strip("\n").splitlines())
    return errors(src)


def one(diags: list[Diagnostic]) -> Diagnostic:
    assert len(diags) == 1, [f"{d.code} {d.message}" for d in diags]
    return diags[0]


# (body, code, message fragment)
BODY_CASES = [
    ("counter.count += counter.small", "SC0305", "expected u64, found u8"),
    ("x = counter.count + counter.small", "SC0302", "cannot combine u64 and u8"),
    ("counter.small = 256", "SC0306", "256 does not fit in u8"),
    ("counter.count = -1", "SC0306", "-1 does not fit in u64"),
    ("x = 5", "SC0307", "cannot infer the integer type of `x`"),
    ("counter.count = amount / 2", "SC0302", "operator `/` is not supported"),
    ("counter.count = amount ** 2", "SC0302", "operator `**` is not supported"),
    ("counter.count = 1.5", "SC0303", "floating-point"),
    ("x = 'hi'", "SC0304", "strings are not supported yet"),
    ("counter.count = 1 // 0", "SC0308", "division by zero"),
    ("counter.count = -amount", "SC0302", "cannot negate unsigned u64"),
    ("require(0 < amount < 10, 'x')", "SC0302", "chained comparisons"),
    ("require(counter.authority < authority.key, 'x')", "SC0302", "only be compared with == and !="),
    ("require(amount, 'x')", "SC0305", "expected bool, found u64"),
    ("require(amount > 0)", "SC0409", "require takes a condition and a message"),
    ("require(amount > 0, msg)", "SC0409", "must be a string literal"),
    ("require(amount > 0, '')", "SC0409", "cannot be empty"),
    ("x = require(amount > 0, 'x')", "SC0409", "is a statement, not a value"),
    ("amount = 1", "SC0410", "cannot assign to parameter `amount`"),
    ("amount += 1", "SC0410", "cannot assign to parameter `amount`"),
    ("y = undefined", "SC0201", "`undefined` is not defined"),
    ("counter.missing = 1", "SC0303", "`Counter` has no field `missing`"),
    ("x = authority.name", "SC0303", "a Signer has no attribute `name`"),
    ("x = counter", "SC0412", "account `counter` cannot be used as a value"),
    ("x = authority", "SC0412", "account `authority` cannot be used as a value"),
    ("for i in range(3):\n    pass", "SC0102", "a `for` loop is not supported"),
    ("while True:\n    pass", "SC0102", "a `while` loop is not supported"),
    ("assert amount > 0", "SC0102", "`assert` is not supported"),
    ("amount + 1", "SC0101", "has no effect"),
    ("x = len(amount)", "SC0102", "calling `len` is not supported yet"),
    ("x = u8(counter.authority)", "SC0305", "cannot convert Address to u8"),
    ("x = u8(300)", "SC0306", "300 does not fit in u8"),
    ("if amount > 0:\n    t = amount\ncounter.count = t", "SC0201", "`t` is not defined"),
    ("x: u64 = 1\nx: u64 = 2", "SC0203", "`x` is already defined"),
    ("x = amount\nx = counter.small", "SC0305", "expected u64, found u8"),
    ("counter.count = 1 if amount > 0 else 2", None, None),  # valid: literals adapt to u64
]


@pytest.mark.parametrize(("body", "code", "fragment"), BODY_CASES, ids=[c[0].split("\n")[0] for c in BODY_CASES])
def test_body_diagnostics(body: str, code: str | None, fragment: str | None) -> None:
    if code is None:
        src = HEADER + ACCOUNT + "\n@instruction\ndef run(counter: Mut[Counter], amount: u64) -> None:\n"
        compile_source(src + "".join(f"    {line}\n" for line in body.splitlines()))
        return
    d = one(body_errors(body))
    assert d.code == code
    assert fragment is not None and fragment in d.message


def test_write_to_read_only_account() -> None:
    d = one(body_errors("counter.count = 1", params="counter: Counter"))
    assert d.code == "SC0411"
    assert "read-only" in d.message
    assert d.hint == "declare the parameter as `counter: Mut[Counter]`"


def test_rhs_checked_even_if_target_is_read_only() -> None:
    diags = body_errors("counter.count += amount + counter.small", params="counter: Counter, amount: u64")
    assert [d.code for d in diags] == ["SC0411", "SC0302"]


def test_mixed_int_hint_suggests_conversion() -> None:
    d = one(body_errors("x = counter.count + counter.small"))
    assert d.hint == "convert explicitly, e.g. u64(counter.small)"


def test_error_location() -> None:
    d = one(body_errors("counter.count += 1\ncounter.small = 999"))
    # header (1) + ACCOUNT (6 lines incl. leading blank) + blank + decorator + def = line 11 is first body line
    lines = (HEADER + ACCOUNT + "\n@instruction\ndef run(...) -> None:\n").count("\n")
    assert d.span.line == lines + 2
    assert d.span.col == 20


MODULE_CASES = [
    ("import suncoil\n", "SC0202", "use `from suncoil import ...`"),
    ("from os import path\n", "SC0202", "cannot import from `os`"),
    ("from suncoil import *\n", "SC0202", "is not allowed"),
    ("from suncoil import nothing\n", "SC0201", "`suncoil` has no `nothing`"),
    ("X = 1\n", "SC0101", "an assignment is not allowed at module level"),
    ("def helper() -> None:\n    pass\n", "SC0402", "has no Suncoil decorator"),
    ("class Plain:\n    x: int\n", "SC0402", "has no Suncoil decorator"),
    ("@account\nclass A:\n    x: int\n", "SC0301", "`int` has no fixed size"),
    ("@account\nclass A:\n    x: float\n", "SC0303", "floating-point"),
    ("@account\nclass A:\n    x: str\n", "SC0301", "`str` is not a supported value type"),
    ("@account\nclass A:\n    x: u64 = 0\n", "SC0404", "cannot have a default value"),
    ("@account\nclass A:\n    key: Address\n", "SC0404", "`key` is reserved"),
    ("@account\nclass A:\n    x: u64\n    x: u8\n", "SC0203", "field `x` is defined more than once"),
    ("@account\nclass A:\n    x: u64\n    def m(self) -> None:\n        pass\n", "SC0101", "methods on account classes"),
    ("@account\nclass A(Base):\n    x: u64\n", "SC0101", "cannot inherit"),
    ("@instruction\ndef f(s: Signer):\n    pass\n", "SC0406", "must be annotated `-> None`"),
    ("@instruction\ndef f(s: Signer) -> u64:\n    pass\n", "SC0406", "must be annotated `-> None`"),
    ("@instruction\ndef f(s) -> None:\n    pass\n", "SC0301", "needs a type annotation"),
    ("@instruction\ndef f(s: Signer, n: u64 = 1) -> None:\n    pass\n", "SC0405", "cannot have default values"),
    ("@instruction\ndef f(*args: u64) -> None:\n    pass\n", "SC0405", "only plain parameters"),
    ("@account\nclass A:\n    x: u64\n@instruction\ndef f(a: Init[A]) -> None:\n    pass\n", "SC0407", "no signer pays for it"),
    ("@instruction\ndef f(s: Mut[Signer]) -> None:\n    pass\n", "SC0408", "`Mut[Signer]` is not supported"),
    ("@instruction\ndef f(s: Mut[u64]) -> None:\n    pass\n", "SC0408", "is not an @account class"),
    ("@instruction\ndef f(s: Signer) -> None:\n    pass\n@instruction\ndef f(s: Signer) -> None:\n    pass\n",
     "SC0203", "`f` is defined more than once"),
    ("@account\nclass A:\n    x: u64\n", "SC0401", "has no instructions"),
    ("@instruction\ndef f(s: Signer) -> None:\n    return 1\n", "SC0406", "do not return values"),
]


@pytest.mark.parametrize(("src", "code", "fragment"), MODULE_CASES, ids=[c[0].split("\n")[0] + c[1] for c in MODULE_CASES])
def test_module_diagnostics(src: str, code: str, fragment: str) -> None:
    d = one(errors(HEADER + src))
    assert d.code == code
    assert fragment in d.message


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
    diags = body_errors("counter.small = 999\ncounter.missing = 1\nx = 5\nfor i in []:\n    pass")
    assert [d.code for d in diags] == ["SC0306", "SC0303", "SC0307", "SC0102"]


def test_render() -> None:
    src = HEADER + ACCOUNT + "\n@instruction\ndef run(counter: Mut[Counter]) -> None:\n    counter.small = 999\n"
    (d,) = errors(src)
    text = d.render("counter.py", src)
    assert text == (
        "error[SC0306]: 999 does not fit in u8 (0..=255)\n"
        "  --> counter.py:11:21\n"
        "   |\n"
        "11 |     counter.small = 999\n"
        "   |                     ^^^"
    )
