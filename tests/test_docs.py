"""Code in the documentation is correct: programs compile, the rest parses."""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path

import pytest
import reference

from suncoil.client import Keypair, LocalChain, TransactionFailed, sol, transfer
from suncoil.compiler.build import find_cargo_build_sbf
from suncoil.compiler.frontend import compile_source

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs/GUIDE.md"
TUTORIAL = ROOT / "docs/TUTORIAL.md"
COOKBOOK = ROOT / "docs/COOKBOOK.md"
RUST_FILE = "pub fn square_root(value: u64) -> Result<u64, ProgramError> { Ok(value) }"
BLOCKS = [(path.name, block) for path in (ROOT / "README.md", GUIDE, TUTORIAL, COOKBOOK)
          for block in re.findall(pattern=r"```python\n(.*?)```", string=path.read_text(encoding="utf-8"),
                                  flags=re.DOTALL)]


@pytest.mark.parametrize(argnames="block", argvalues=[b for _, b in BLOCKS],
                         ids=[f"{n}-{i}" for i, (n, _) in enumerate(BLOCKS)])
def test_code_is_valid(block: str, tmp_path: Path) -> None:
    if "@instruction" in block:
        (tmp_path / "math.rs").write_text(RUST_FILE)
        compile_source(source=block, path=str(tmp_path / "example.py"))
    else:
        ast.parse(block)


@pytest.mark.skipif(condition=find_cargo_build_sbf() is None, reason="cargo-build-sbf not installed")
def test_guide_test_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chain: LocalChain) -> None:
    """The test in the guide passes for the guide's first program."""
    blocks = [b for name, b in BLOCKS if name == GUIDE.name]
    program = next(b for b in blocks if "class Vault" in b)
    test = next(b for b in blocks if "def test_only_the_owner" in b)
    (tmp_path / "bank.py").write_text(program)
    monkeypatch.chdir(tmp_path)
    names: dict[str, object] = {}
    exec(test, names)
    run = names["test_only_the_owner"]
    assert callable(run)
    run(chain)


def _tutorial_steps() -> list[tuple[str, str]]:
    """Each test of the tutorial, with the program that is above it."""
    steps: list[tuple[str, str]] = []
    program = ""
    for name, block in BLOCKS:
        if name != TUTORIAL.name:
            continue
        if "@instruction" in block:
            program = block
        elif "def test_" in block:
            steps.append((program, block))
    return steps


@pytest.mark.skipif(condition=find_cargo_build_sbf() is None, reason="cargo-build-sbf not installed")
@pytest.mark.parametrize(argnames="step", argvalues=range(4))
def test_tutorial(step: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chain: LocalChain) -> None:
    steps = _tutorial_steps()
    assert len(steps) == 4
    program, test = steps[step]
    (tmp_path / "piggy.py").write_text(program)
    monkeypatch.chdir(tmp_path)
    names: dict[str, object] = {}
    exec(test, names)
    (run,) = [value for name, value in names.items() if name.startswith("test_")]
    assert callable(run)
    run(chain)


@pytest.mark.skipif(condition=find_cargo_build_sbf() is None, reason="cargo-build-sbf not installed")
def test_signed_voucher(tmp_path: Path, chain: LocalChain) -> None:
    """The recipe for signed messages, also with stolen and used vouchers."""
    blocks = [b for name, b in BLOCKS if name == COOKBOOK.name]
    (tmp_path / "shop.py").write_text(next(b for b in blocks if "class Used" in b))
    send = next(b for b in blocks if "message = " in b)
    program = chain.load(tmp_path / "shop.py")
    owner, alice, thief = chain.wallet(), chain.wallet(), chain.wallet()
    program.open_shop(owner=owner)
    shop = program.Shop.address(owner=owner)
    chain.send(transfer(source=owner, target=shop, lamports=sol(5)))
    values = {"chain": chain, "program": program, "owner": owner, "shop": shop, "amount": sol(1)}

    exec(send, {**values, "user": alice, "voucher": 1})
    assert chain.balance(shop) >= sol(4)
    before = chain.balance(shop)
    with pytest.raises(TransactionFailed):  # used
        exec(send, {**values, "user": alice, "voucher": 1})
    with pytest.raises(TransactionFailed, match="the owner did not sign this"):
        exec(send, {**values, "user": thief, "voucher": 2, "owner": thief})
    assert chain.balance(shop) == before


def test_guide_cart(tmp_path: Path, chain: LocalChain) -> None:
    path = tmp_path / "cart.py"
    path.write_text(data=next(b for name, b in BLOCKS if name == GUIDE.name and "class Cart" in b), encoding="utf-8")
    program, cart = chain.load(path), Keypair()
    program.create(payer=chain.wallet(), cart=cart)
    with pytest.raises(TransactionFailed, match="the cart is empty"):
        program.checkout(cart=cart, size=0)
    program.add(cart=cart, price=30, count=1)
    program.add(cart=cart, price=20, count=2)
    result = program.checkout(cart=cart, size=1)
    assert program.Cart.at(cart).prices == [20, 30]
    assert result.returned == 90  # 30 + 40 + 20 for shipping
    assert [line for line in result.logs if ". " in line][:2] == ["Program log: 1. 30", "Program log: 2. 20"]


def test_reference_is_up_to_date() -> None:
    text = reference.render()
    if os.environ.get("SUNCOIL_UPDATE_GOLDEN"):
        reference.REFERENCE.write_text(data=text, encoding="utf-8")
    assert reference.REFERENCE.read_text(encoding="utf-8") == text, "SUNCOIL_UPDATE_GOLDEN=1 updates it"


def test_reference_has_every_error() -> None:
    runtime = (ROOT / "src/suncoil/runtime/src/errors.rs").read_text(encoding="utf-8")
    assert {int(code) for code in re.findall(pattern=r"pub const \w+: u32 = (\d+)",
                                             string=runtime)} == set(reference.RUNTIME_ERRORS)
    compiler = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "src/suncoil/compiler").glob("*.py"))
    assert set(re.findall(pattern=r"\bSC0\d{3}\b", string=compiler)) == set(reference.COMPILE_ERRORS)


def _sections(text: str) -> set[str]:
    headings = re.findall(pattern=r"^#+ (.*)$", string=text, flags=re.MULTILINE)
    return {re.sub(pattern=r"[^\w -]", repl="", string=heading.lower()).replace(" ", "-") for heading in headings}


REPOSITORY_FILES = r"\]\(https://github\.com/SolderingArmor/suncoil/(?:blob|tree)/main/"


def test_links() -> None:
    """Links between files, and to sections, lead somewhere."""
    for path in [ROOT / "README.md", ROOT / "examples/README.md", *(ROOT / "docs").rglob("*.md")]:
        text = path.read_text(encoding="utf-8")
        # The README is also shown on PyPI, so its links are complete addresses.
        text = re.sub(pattern=REPOSITORY_FILES, repl=f"]({ROOT}/", string=text)
        for link in re.findall(pattern=r"\]\(([^)#\s]+)(?:#[^)]*)?\)", string=text):
            assert "://" in link or (path.parent / link).exists(), f"{path.name}: {link}"
        assert set(re.findall(pattern=r"\]\(#([^)]+)\)", string=text)) <= _sections(text), path.name


def test_examples_are_listed() -> None:
    index = (ROOT / "examples/README.md").read_text(encoding="utf-8")
    assert {p.name for p in (ROOT / "examples").glob("*.py")} == set(re.findall(
        pattern=r"\]\((\w+\.py)\)", string=index))
