"""Rust back end: generated code, crate layout and CLI (no cargo needed;
building and running is tested in tests/backend)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from golden_files import PROGRAMS, check_golden

from suncoil.compiler import build as build_mod
from suncoil.compiler.cli import main
from suncoil.compiler.frontend import compile_file, compile_source
from suncoil.compiler.rust import RUNTIME_DIR, discriminator, generate, write_crate
from suncoil.compiler.rustnames import crate_name, ident

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(argnames="path", argvalues=PROGRAMS, ids=[p.stem for p in PROGRAMS])
def test_examples_match_golden_rust(path: Path) -> None:
    check_golden(name=f"{path.stem}.rs", text=generate(compile_file(path)).files["src/lib.rs"])


def test_discriminators_match_anchor() -> None:
    # Values from the spike's hand-written counter (spikes/0001-backend).
    assert list(discriminator(namespace="account", name="Counter")) == [255, 176, 4, 245, 188, 253, 124, 25]
    assert list(discriminator(namespace="global", name="increment")) == [11, 18, 104, 9, 104, 174, 59, 33]


@pytest.mark.parametrize(argnames=("name", "expected"), argvalues=[
    ("counter", "counter"), ("My-Vault", "my_vault"), ("2fast", "program_2fast"), ("core", "core_program"),
])
def test_crate_name(name: str, expected: str) -> None:
    assert crate_name(name) == expected


@pytest.mark.parametrize(argnames=("name", "expected"), argvalues=[
    ("count", "count"), ("type", "r#type"), ("match", "r#match"), ("self", "self_"), ("u64", "u64_"),
])
def test_ident(name: str, expected: str) -> None:
    assert ident(name) == expected


def test_keyword_names_are_escaped() -> None:
    p = compile_source(source="""
from suncoil import Mut, Signer, account, instruction, u64

@account
class type:
    match: u64
    loop: bool

@instruction
def fn(s: Signer, impl: Mut[type], ref: u64) -> None:
    move = impl.match + ref
    impl.match = move
    impl.loop = not impl.loop
""", path="kw.py")
    lib = generate(p).files["src/lib.rs"]
    assert "r#type {" in lib
    assert "r#match: u64," in lib
    assert "let mut l_move: u64 = d_impl.r#match.py_add(arg_ref).at(\"kw.py:11\")?;" in lib
    assert "d_impl.r#loop = !d_impl.r#loop;" in lib
    assert "fn ix_fn(" in lib


def test_expressions() -> None:
    p = compile_source(source="""
from suncoil import Mut, Signer, account, instruction, i64, u8

@account
class A:
    x: i64
    y: u8

@instruction
def f(s: Signer, a: Mut[A], n: i64) -> None:
    a.x = -n // 2 - (a.x % -3)
    a.x = -9223372036854775808 + n
    a.y = u8(n) if n > 0 and n < 256 else 0
""", path="e.py")
    lib = generate(p).files["src/lib.rs"]
    plain = re.sub(pattern=r'\.at\("e.py:\d+"\)', repl="", string=lib)  # every step that can fail names its line
    assert "d_a.x = arg_n.py_neg()?.py_floordiv(2i64)?.py_sub(d_a.x.py_mod((-3i64))?)?;" in plain
    assert "d_a.x = i64::MIN.py_add(arg_n)?;" in plain
    assert "{ rt::convert::<_, u8>(arg_n)? } else { 0u8 };" in plain


def test_write_crate_is_self_contained_and_incremental(tmp_path: Path) -> None:
    crate = generate(compile_file(ROOT / "examples/counter.py"))
    write_crate(crate=crate, out=tmp_path)
    assert (tmp_path / "Cargo.toml").read_text().count('suncoil-rt = { path = "suncoil-rt" }') == 1
    assert "[workspace]" not in (tmp_path / "suncoil-rt/Cargo.toml").read_text()
    assert (tmp_path / "suncoil-rt/src/lib.rs").read_text() == (RUNTIME_DIR / "src/lib.rs").read_text()
    assert (tmp_path / "Cargo.lock").read_text() == (RUNTIME_DIR / "Cargo.lock").read_text()

    # Unchanged files are not rewritten; a lockfile Cargo extended is kept.
    lib = tmp_path / "src/lib.rs"
    before = lib.stat().st_mtime_ns
    lock = tmp_path / "Cargo.lock"
    extended = lock.read_text() + '\n[[package]]\nname = "counter"\nversion = "0.0.0"\n'
    lock.write_text(extended)
    write_crate(crate=crate, out=tmp_path)
    assert lib.stat().st_mtime_ns == before
    assert lock.read_text() == extended

    # A lockfile that lost a pinned version is replaced.
    lock.write_text(extended.replace('name = "pinocchio"\nversion = "0.12.0"', 'name = "pinocchio"\nversion = "0.13.0"'))
    write_crate(crate=crate, out=tmp_path)
    assert lock.read_text() == (RUNTIME_DIR / "Cargo.lock").read_text()


def test_cli_emit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["emit", str(ROOT / "examples/counter.py"), "-o", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out/src/lib.rs").exists()
    assert "crate written to" in capsys.readouterr().out


def test_cli_build_without_toolchain(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                     monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(target=build_mod, name="find_cargo_build_sbf", value=lambda: None)
    assert main(["build", str(ROOT / "examples/counter.py"), "-o", str(tmp_path / "out")]) == 3
    err = capsys.readouterr().err
    assert "cargo-build-sbf not found" in err
    assert (tmp_path / "out/src/lib.rs").exists()  # the crate is still generated


def test_seed_byte_strings_are_escaped() -> None:
    p = compile_source(source='''
from suncoil import Payer, Init, Seed, account, instruction, u64

@account
class A:
    n: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ('a"b\\\\c', "é", self.n)

@instruction
def f(p: Payer, a: Init[A]) -> None:
    a.n = 1
''', path="s.py")
    lib = generate(p).files["src/lib.rs"]
    assert 'f(&[b"a\\x22b\\x5cc".as_slice(), b"\\xc3\\xa9".as_slice(), seed_2.as_slice()])' in lib


OUTPUT_OF_ALL = """
import hashlib, sys
from pathlib import Path
from suncoil.compiler.frontend import compile_file
from suncoil.compiler.idl import generate_idl
from suncoil.compiler.rust import generate
for path in sys.argv[1:]:
    program = compile_file(Path(path))
    text = repr(generate(program).files) + repr(generate_idl(program, "1" * 32))
    print(Path(path).stem, hashlib.sha256(text.encode()).hexdigest())
"""


NAMED_CALLS = [
    ("require(x > 0, 'no')", "require(message='no', condition=x > 0)"),
    ("emit(Done(x))", "emit(event=Done(n=x))"),
    ("pool.n = wrapping_add(x, 2)", "pool.n = wrapping_add(x, b=2)"),
    ("pool.n = pow(x, 2)", "pool.n = pow(base=x, exp=2)"),
    ("pool.n = pow(x, 2)", "pool.n = pow(exp=2, base=x)"),
    ("pool.n = u64(pool.small)", "pool.n = u64(value=pool.small)"),
    ("pool.owner = address_of(other)", "pool.owner = address_of(account=other)"),
    ("pool.n = lamports_of(other)", "pool.n = lamports_of(account=other)"),
    ("pool.owner = Address('11111111111111111111111111111111')",
     "pool.owner = Address(value='11111111111111111111111111111111')"),
    ("print(discriminator('x'))", "print(discriminator(name='x'))"),
    ("print(str(x))", "print(str(object=x))"),
    ("invoke(program, [readonly(other)], (raw(x),))",
     "invoke(program=program, accounts=[readonly(account=other)], data=(raw(value=x),))"),
]
"""Calls that mean the same, without and with the names of their arguments."""


def generated_code(statement: str) -> str:
    """The Rust code of a small program with this statement, without its comments."""
    source = f"""
from suncoil import (
    Address, AnyAccount, Mut, Program, account, address_of, discriminator, emit, event, instruction, invoke, lamports_of,
    raw, readonly, require, u8, u64, wrapping_add,
)

@account
class Pool:
    owner: Address
    n: u64
    small: u8

@event
class Done:
    n: u64

@instruction
def run(pool: Mut[Pool], other: AnyAccount, program: Program, x: u64) -> None:
    {statement}
"""
    code = generate(compile_source(source)).files["src/lib.rs"]
    return "\n".join(line for line in code.splitlines() if not line.strip().startswith("//"))


@pytest.mark.parametrize(argnames=("plain", "named"), argvalues=NAMED_CALLS)
def test_arguments_can_have_names(plain: str, named: str) -> None:
    assert generated_code(named) == generated_code(plain)


def test_builds_can_be_repeated() -> None:
    """The same source gives the same program in each process, so that people
    can check what is on the chain. Python shuffles sets in each process."""
    outputs = set()
    for hash_seed in ("0", "1", "2"):
        command = [sys.executable, "-c", OUTPUT_OF_ALL, *(str(path) for path in PROGRAMS)]
        done = subprocess.run(args=command, env={**os.environ, "PYTHONHASHSEED": hash_seed}, capture_output=True,
                              text=True, check=True)
        outputs.add(done.stdout)
    assert len(outputs) == 1
