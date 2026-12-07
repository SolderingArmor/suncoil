"""Rust back end: generated code, crate layout and CLI (no cargo needed;
building and running is tested in tests/backend)."""

from __future__ import annotations

from pathlib import Path

import pytest

from suncoil.compiler import build as build_mod
from suncoil.compiler.cli import main
from suncoil.compiler.frontend import compile_file, compile_source
from suncoil.compiler.rust import RUNTIME_DIR, crate_name, discriminator, generate, ident, write_crate

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = Path(__file__).resolve().parent / "golden"
EXAMPLES = sorted((ROOT / "examples").glob("*.py"))
# Examples, plus test programs whose generated code is worth reviewing in a diff.
EXAMPLES += [ROOT / "tests/backend/programs/pdas.py"]


@pytest.mark.parametrize("path", EXAMPLES, ids=[p.stem for p in EXAMPLES])
def test_examples_match_golden_rust(path: Path) -> None:
    lib = generate(compile_file(path), path.read_text(), path.name).files["src/lib.rs"]
    golden = GOLDEN / f"{path.stem}.rs"
    assert golden.exists(), f"missing golden file; expected:\n{lib}"
    assert lib == golden.read_text()


def test_discriminators_match_anchor() -> None:
    # Values from the spike's hand-written counter (spikes/0001-backend).
    assert list(discriminator("account", "Counter")) == [255, 176, 4, 245, 188, 253, 124, 25]
    assert list(discriminator("global", "increment")) == [11, 18, 104, 9, 104, 174, 59, 33]


@pytest.mark.parametrize(("name", "expected"), [
    ("counter", "counter"), ("My-Vault", "my_vault"), ("2fast", "program_2fast"), ("core", "core_program"),
])
def test_crate_name(name: str, expected: str) -> None:
    assert crate_name(name) == expected


@pytest.mark.parametrize(("name", "expected"), [
    ("count", "count"), ("type", "r#type"), ("match", "r#match"), ("self", "self_"), ("u64", "u64_"),
])
def test_ident(name: str, expected: str) -> None:
    assert ident(name) == expected


def test_keyword_names_are_escaped() -> None:
    p = compile_source("""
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
""", "kw.py")
    lib = generate(p).files["src/lib.rs"]
    assert "pub struct r#type {" in lib
    assert "pub r#match: u64," in lib
    assert "let mut l_move: u64 = d_impl.r#match.py_add(arg_ref)?;" in lib
    assert "d_impl.r#loop = !d_impl.r#loop;" in lib
    assert "fn ix_fn(" in lib


def test_expressions() -> None:
    p = compile_source("""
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
""", "e.py")
    lib = generate(p).files["src/lib.rs"]
    assert "d_a.x = ((arg_n.py_neg()?).py_floordiv(2i64)?).py_sub(d_a.x.py_mod((-3i64))?)?;" in lib
    assert "d_a.x = (i64::MIN).py_add(arg_n)?;" in lib
    assert ("d_a.y = if ((arg_n > 0i64) && (arg_n < 256i64)) { rt::convert::<_, u8>(arg_n)? } else { 0u8 };"
            in lib)


def test_write_crate_is_self_contained_and_incremental(tmp_path: Path) -> None:
    crate = generate(compile_file(ROOT / "examples/counter.py"))
    write_crate(crate, tmp_path)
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
    write_crate(crate, tmp_path)
    assert lib.stat().st_mtime_ns == before
    assert lock.read_text() == extended

    # A lockfile that lost a pinned version is replaced.
    lock.write_text(extended.replace('name = "pinocchio"\nversion = "0.12.0"', 'name = "pinocchio"\nversion = "0.13.0"'))
    write_crate(crate, tmp_path)
    assert lock.read_text() == (RUNTIME_DIR / "Cargo.lock").read_text()


def test_cli_emit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["emit", str(ROOT / "examples/counter.py"), "-o", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out/src/lib.rs").exists()
    assert "crate written to" in capsys.readouterr().out


def test_cli_build_without_toolchain(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                     monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(build_mod, "find_cargo_build_sbf", lambda: None)
    assert main(["build", str(ROOT / "examples/counter.py"), "-o", str(tmp_path / "out")]) == 3
    err = capsys.readouterr().err
    assert "cargo-build-sbf not found" in err
    assert (tmp_path / "out/src/lib.rs").exists()  # the crate is still generated


def test_seed_byte_strings_are_escaped() -> None:
    p = compile_source('''
from suncoil import Payer, Init, Seed, account, instruction, u64

@account
class A:
    n: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ('a"b\\\\c', "é", self.n)

@instruction
def f(p: Payer, a: Init[A]) -> None:
    a.n = 1
''', "s.py")
    lib = generate(p).files["src/lib.rs"]
    assert 'f(&[b"a\\x22b\\x5cc".as_slice(), b"\\xc3\\xa9".as_slice(), &s2])' in lib
