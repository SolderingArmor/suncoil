"""Programs the front end accepts, and the IR it produces."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from golden_files import PROGRAMS, check_golden

from suncoil.compiler import ir
from suncoil.compiler.frontend import compile_file, compile_source
from suncoil.compiler.irtext import format_program
from suncoil.compiler.types import ADDRESS, BOOL, INT_TYPES

HEADER = "from suncoil import Address, Init, Mut, Payer, Seed, Signer, account, instruction, require, u8, u64, i64\n"


def compile_body(body: str, params: str = "authority: Signer, counter: Mut[Counter], amount: u64") -> ir.Instruction:
    src = HEADER + f"""
@account
class Counter:
    authority: Address
    count: u64
    small: u8
    delta: i64
    flag: bool

@instruction
def run({params}) -> None:
"""
    src += "".join(f"    {line}\n" for line in body.strip("\n").splitlines())
    return compile_source(source=src, path="test.py").instructions[0]


@pytest.mark.parametrize(argnames="path", argvalues=PROGRAMS, ids=[p.stem for p in PROGRAMS])
def test_examples_match_golden_ir(path: Path) -> None:
    check_golden(name=f"{path.stem}.ir", text=format_program(compile_file(path)))


def test_account_layout() -> None:
    p = compile_source(HEADER + """
@account
class Vault:
    owner: Address
    balance: u64
    open: bool
    bump: u8

@instruction
def noop(a: Signer) -> None:
    pass
""")
    v = p.accounts[0]
    assert [f.name for f in v.fields] == ["owner", "balance", "open", "bump"]
    assert v.size == 8 + 32 + 8 + 1 + 1


def test_init_adds_payer_and_system_program() -> None:
    i = compile_body(body="counter.count = 0", params="payer: Payer, counter: Init[Counter]")
    names = [(a.name, a.signer, a.writable, a.init, a.payer, a.implicit) for a in i.accounts]
    assert names == [
        ("payer", True, True, False, True, False),
        ("counter", True, True, True, False, False),
        ("system_program", False, False, False, False, True),
    ]


def test_read_only_account_flags() -> None:
    i = compile_body(body="require(counter.count > 0, 'empty')", params="counter: Counter")
    (acc,) = i.accounts
    assert (acc.signer, acc.writable, acc.init) == (False, False, False)


def test_literal_adapts_to_context() -> None:
    i = compile_body("counter.small = 255\ncounter.delta = -5")
    a, b = i.body
    assert isinstance(a, ir.Assign) and a.value == ir.IntConst(value=255, type=INT_TYPES["u8"], span=a.value.span)
    assert isinstance(b, ir.Assign) and isinstance(b.value, ir.IntConst) and b.value.value == -5


def test_literal_folding_uses_python_semantics() -> None:
    i = compile_body("counter.delta = -7 // 2\ncounter.delta = -7 % 3")
    values = [s.value.value for s in i.body if isinstance(s, ir.Assign) and isinstance(s.value, ir.IntConst)]
    assert values == [-4, 2]


def test_aug_assign_is_checked_binop() -> None:
    (s,) = compile_body("counter.count += amount").body
    assert isinstance(s, ir.Assign)
    assert isinstance(s.value, ir.BinOp) and s.value.op is ir.BinOpKind.ADD
    assert s.value.type == INT_TYPES["u64"]


def test_locals_inferred_and_annotated() -> None:
    body = compile_body("""
total = counter.count + amount
limit: u64 = 1000
require(total <= limit, "too much")
total = total * 2
counter.count = total
""").body
    let_total, let_limit, req, assign, store = body
    assert isinstance(let_total, ir.Let) and let_total.type == INT_TYPES["u64"]
    assert isinstance(let_limit, ir.Let) and let_limit.type == INT_TYPES["u64"]
    assert isinstance(req, ir.Require)
    assert isinstance(assign, ir.Assign) and isinstance(assign.target, ir.Local)
    assert isinstance(store, ir.Assign) and isinstance(store.value, ir.Local)


def test_conversion() -> None:
    (s,) = compile_body("counter.count = counter.count + u64(counter.small)").body
    assert isinstance(s, ir.Assign) and isinstance(s.value, ir.BinOp)
    conv = s.value.right
    assert isinstance(conv, ir.Convert) and conv.type == INT_TYPES["u64"]


def test_if_else_and_ternary_and_bool_ops() -> None:
    body = compile_body("""
if amount > 10 and not counter.flag:
    counter.count += amount
elif amount == 0:
    return
else:
    counter.small = 1 if counter.flag else 2
counter.flag = counter.authority == authority.key or amount != 3
""").body
    if_, assign = body
    assert isinstance(if_, ir.If) and isinstance(if_.cond, ir.BoolOp)
    assert isinstance(if_.else_[0], ir.If)
    assert isinstance(if_.else_[0].then[0], ir.Return)
    assert isinstance(if_.else_[0].else_[0], ir.Assign)
    assert isinstance(if_.else_[0].else_[0].value, ir.IfExpr)
    assert isinstance(assign, ir.Assign) and assign.value.type == BOOL


def test_require_errors_numbered_and_deduplicated() -> None:
    p = compile_source(HEADER + """
@instruction
def a(s: Signer, n: u64) -> None:
    require(n > 0, "zero")
    require(n < 10, "big")

@instruction
def b(s: Signer, n: u64) -> None:
    require(n > 0, "zero")
""")
    assert [(e.code, e.message) for e in p.errors] == [(6000, "zero"), (6001, "big")]
    req = p.instructions[1].body[0]
    assert isinstance(req, ir.Require) and req.error.code == 6000


def test_signer_key_and_address_args() -> None:
    (s,) = compile_body(body="counter.authority = new_owner", params="counter: Mut[Counter], new_owner: Address").body
    assert isinstance(s, ir.Assign) and s.value.type == ADDRESS


def test_names_come_from_other_files(tmp_path: Path) -> None:
    (tmp_path / "shared.py").write_text("from suncoil import u64\nLIMIT: u64 = 7\n")
    main = tmp_path / "main.py"
    main.write_text("from shared import LIMIT\nfrom suncoil import instruction, require, u64\n"
                    "@instruction\ndef f(n: u64) -> None:\n    require(n < LIMIT, 'big')\n")
    program = compile_file(main)
    assert program.name == "main"
    assert set(program.sources) == {"main.py", "shared.py"}


def test_docstrings_allowed() -> None:
    compile_source('"""Module doc."""\n' + HEADER + '''
@account
class A:
    """Account doc."""
    x: u64

@instruction
def f(s: Signer) -> None:
    """Instruction doc."""
''')


PDA_SRC = HEADER + """
@account
class Vault:
    owner: Address
    id: u64
    open: bool

    def seeds(self) -> tuple[Seed, ...]:
        \"\"\"The vault of an owner.\"\"\"
        return ("vault", b"\\x00", u8(1), i64(-1), self.owner, self.id, self.open)

@instruction
def create(payer: Payer, vault: Init[Vault], id: u64) -> None:
    vault.owner = payer.key
    vault.id = id
    vault.open = True

@instruction
def close(owner: Signer, vault: Mut[Vault]) -> None:
    require(vault.owner == owner.key and vault.bump > 0, "no")
"""


def test_pda_account() -> None:
    p = compile_source(source=PDA_SRC, path="test.py")
    (v,) = p.accounts
    assert v.pda
    assert [(f.name, f.implicit) for f in v.fields] == [
        ("owner", False), ("id", False), ("open", False), ("bump", True)]
    assert v.seeds is not None
    consts = [s.value for s in v.seeds if isinstance(s, ir.SeedBytes)]
    assert consts == [b"vault", b"\x00", b"\x01", b"\xff" * 8]
    assert [s.field.name for s in v.seeds if isinstance(s, ir.SeedField)] == ["owner", "id", "open"]
    assert v.seed_fields() == {"owner", "id", "open"}


def test_pda_init_does_not_sign_and_payer_is_writable() -> None:
    create, close = compile_source(source=PDA_SRC, path="test.py").instructions
    flags = [(a.name, a.signer, a.writable, a.init, a.payer) for a in create.accounts]
    assert flags[:2] == [("payer", True, True, False, True), ("vault", False, True, True, False)]
    # Seed fields can be written when the account is created; the bump can be read.
    assert [s.target.field.name for s in create.body if isinstance(s, ir.Assign) and isinstance(s.target, ir.FieldRef)] == ["owner", "id", "open"]
    assert len(close.body) == 1


def test_payer_without_init() -> None:
    i = compile_body(body="require(payer.key == counter.authority, 'x')", params="payer: Payer, counter: Counter")
    assert [(a.name, a.signer, a.writable, a.payer) for a in i.accounts] == [
        ("payer", True, True, True), ("counter", False, False, False)]


def test_type_aliases_of_another_file(tmp_path: Path) -> None:
    """They use the names of the file that defines them."""
    (tmp_path / "shared.py").write_text('''
from typing import Annotated
from suncoil import Address, At, Exactly, Program, u64

SIZE: u64 = 32
ORACLE: Address = Address("7wzPJoUZCdZbCNkgxFrvfHJuzL8pRGFCMGiqEsnjJAJT")
Hash = Annotated[bytes, Exactly(SIZE)]
Hashes = Annotated[list[Hash], Exactly(2)]
Oracle = Annotated[Program, At(ORACLE)]
''')
    main = tmp_path / "main.py"
    main.write_text('''
from suncoil import instruction
from shared import Hash, Hashes, Oracle

@instruction
def check(oracle: Oracle, one: Hash, two: Hashes, maybe: Hash | None) -> None:
    print("fine")
''')
    instruction = compile_file(main).instructions[0]
    assert [str(arg.type) for arg in instruction.args] == [
        "bytes (exactly 32)", "list[bytes (exactly 32)] (exactly 2)", "bytes (exactly 32) | None"]
    assert instruction.accounts[0].address is not None


@pytest.mark.parametrize(argnames="operator", argvalues=["+", "*", "|", "-"])
def test_long_expressions_are_checked_quickly(operator: str) -> None:
    """Each operator looks at the type of its sides once, not at each level."""
    terms = f" {operator} ".join(["a"] * 50)
    start = time.monotonic()
    compile_source(f"from suncoil import instruction, u64\n\n@instruction\ndef run(a: u64) -> u64:\n    return {terms}\n")
    assert time.monotonic() - start < 10
