"""``pytest --attack`` finds what is open, and says so in words."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from suncoil.compiler.build import find_cargo_build_sbf

pytestmark = pytest.mark.skipif(condition=find_cargo_build_sbf() is None, reason="cargo-build-sbf not installed")

SAFE = '''
from suncoil import Address, Init, Mut, Payer, Seed, Signer, account, instruction, require, transfer_lamports, u64

@account
class Box:
    owner: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("box", self.owner)

@instruction
def open(owner: Payer, box: Init[Box]) -> None:
    box.owner = owner.key

@instruction
def fill(sender: Mut[Signer], box: Mut[Box], amount: u64) -> None:
    transfer_lamports(sender, box, amount)

@instruction
def take(owner: Mut[Signer], box: Mut[Box], amount: u64) -> None:
    require(box.owner == owner.key, "not your box")
    transfer_lamports(box, owner, amount)
'''

TESTS = '''
from pathlib import Path

from suncoil.client import LocalChain

def test_box(chain: LocalChain) -> None:
    program = chain.load(Path(__file__).parent / "box.py")
    ann = chain.wallet()
    program.open(owner=ann)
    box = program.Box.address(owner=ann)
    program.fill(sender=ann, box=box, amount=5_000_000)
    before = chain.balance(box)
    program.take(owner=ann, box=box, amount=1_000_000)
    assert chain.balance(box) == before - 1_000_000  # attacks leave nothing behind
'''


CRASHES = SAFE.replace("require, transfer", "require, rust, transfer") + '''
@rust("native.rs")
def pick(place: u64) -> u64:
    raise NotImplementedError

@instruction
def look(owner: Signer, place: u64) -> u64:
    return pick(place)
'''

NATIVE = '''use suncoil_rt::ProgramError;

pub fn pick(place: u64) -> Result<u64, ProgramError> {
    let values = [1u64, 2, 3, 4];
    Ok(values[place as usize])
}
'''


def attack(folder: Path, program: str, *options: str) -> tuple[int, str]:
    """The exit code and the output of the tests."""
    (folder / "box.py").write_text(data=program, encoding="utf-8")
    (folder / "test_box.py").write_text(data=TESTS, encoding="utf-8")
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *options]
    done = subprocess.run(args=command, cwd=folder, capture_output=True, text=True)
    return done.returncode, done.stdout + done.stderr


def test_a_missing_check_is_found(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(data="", encoding="utf-8")
    options = ("--attack", "--attack-known", "known.txt")
    code, output = attack(tmp_path, SAFE, *options)
    assert code == 0, output
    known = (tmp_path / "known.txt").read_text(encoding="utf-8").splitlines()
    assert "box.fill: anybody can be `sender`" in known
    assert not any(line.startswith("box.take") for line in known)

    code, output = attack(tmp_path, SAFE, *options)
    assert code == 0 and "all of them known" in output, output

    unsafe = SAFE.replace('    require(box.owner == owner.key, "not your box")\n', "")
    code, output = attack(tmp_path, unsafe, *options)
    assert code == 1 and "box.take: anybody can be `owner`" in output, output
    assert "box.fill" not in output

    code, output = attack(folder=tmp_path, program=unsafe)
    assert code == 0 and "attacks" not in output, output


def test_a_crash_is_found(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(data="", encoding="utf-8")
    (tmp_path / "native.rs").write_text(data=NATIVE, encoding="utf-8")
    (tmp_path / "test_look.py").write_text(data=TESTS.replace("def test_box", "def test_look")
                                           + "    program.look(owner=ann, place=1)\n", encoding="utf-8")
    code, output = attack(tmp_path, CRASHES, "--attack")
    assert code == 1 and "box.look: a damaged argument crashes it" in output, output
