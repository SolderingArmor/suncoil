"""Do the tests of an example notice when one of its checks is missing?

Turns off one ``require`` after the other and runs the example's tests, also with
``--attack``. If they still pass, no test needs this check: a test is missing, or the check has no
use. Each program is built once, with a switch for each check in the file::

    uv run python tests/missing_checks.py escrow vault

With ``--no-attack`` it only runs the normal tests, which is faster and finds
more. Without names it takes all examples. This needs some minutes, so it is not a
part of the test suite."""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from dataclasses import dataclass, replace
from io import StringIO
from pathlib import Path
from typing import Any

import pytest

from suncoil.address import Address
from suncoil.client import LocalChain
from suncoil.compiler import build as build_module
from suncoil.compiler.build import build
from suncoil.compiler.frontend import compile_file
from suncoil.compiler.idl import generate_idl
from suncoil.compiler.rust import GeneratedCrate, generate

ROOT = Path(__file__).resolve().parents[1]
MARK = b"SUNCOIL-CHECK-OFF:"
CHECK = re.compile(pattern=r'rt::require\((.*?), (\d{4}), "((?:[^"\\]|\\.)*)"\)\?;', flags=re.DOTALL)
SWITCH = '''
/// The number of the check that is turned off, written into the built file.
#[inline(never)]
pub fn is_off(number: u32) -> bool {
    static SWITCH: [u8; 22] = *b"SUNCOIL-CHECK-OFF:\\xff\\xff\\xff\\xff";
    let found: [u8; 22] = unsafe { core::ptr::read_volatile(&SWITCH) };
    u32::from_le_bytes([found[18], found[19], found[20], found[21]]) == number
}
'''
WORKERS = 8
NO_ATTACK = "--no-attack"
ATTACK = ("--attack", "--attack-known", str(ROOT / "examples" / "tests" / "attacks.txt"))


def with_switches(crate: GeneratedCrate) -> tuple[GeneratedCrate, list[str]]:
    """The crate with a switch for each check, and the message of each."""
    messages: list[str] = []

    def switched(found: re.Match[str]) -> str:
        condition, code, message = found.groups()
        messages.append(message)
        return f'rt::require(({condition}) || crate::is_off({len(messages) - 1}), {code}, "{message}")?;'

    library = CHECK.sub(repl=switched, string=crate.files["src/lib.rs"]) + SWITCH
    return replace(crate, files={**crate.files, "src/lib.rs": library}), messages


@dataclass
class Checks:
    """An example, built with switches."""

    name: str
    messages: list[str]
    idl: dict[str, Any]
    code: bytes

    def without(self, number: int) -> bytes:
        """The program without one check."""
        place = self.code.index(MARK) + len(MARK)
        return self.code[:place] + number.to_bytes(length=4, byteorder="little") + self.code[place + 4:]


def prepare(name: str) -> Checks:
    """Builds an example next to its normal build."""
    program = compile_file(ROOT / "examples" / f"{name}.py")
    crate, messages = with_switches(generate(program))
    original = build_module.generate
    build_module.generate = lambda _: crate  # type: ignore[assignment]  # the same crate, with switches
    try:
        built = build(program=program, out=ROOT / "target" / "suncoil-checks" / name)
    finally:
        build_module.generate = original
    code = built.so_path.read_bytes()
    assert not messages or code.count(MARK) == 1
    return Checks(name=name, messages=messages, idl=generate_idl(program=program, address=str(Address(bytes(32)))),
                  code=code)


def passes(name: str, *options: str) -> bool:
    """Runs the tests of an example until one fails."""
    test = str(ROOT / "examples" / "tests" / f"test_{name}.py")
    with redirect_stdout(StringIO()):
        return pytest.main(["-q", "-x", "-p", "no:cacheprovider", *options, test]) == 0


def unnoticed(checks: Checks, with_attacks: bool) -> Iterator[str]:
    """The checks that no test needs."""
    original = LocalChain._deploy_source
    code = checks.code

    def deploy(chain: LocalChain, path: Path, address: Address | None) -> tuple[dict[str, Any], Address]:
        if path.stem != checks.name:
            return original(self=chain, path=path, address=address)
        folder = ROOT / "target" / "suncoil-checks" / checks.name
        changed = folder / "changed.so"
        changed.write_bytes(code)
        deployed = chain.deploy(path=changed, address=address)
        return {**checks.idl, "address": str(deployed)}, deployed

    LocalChain._deploy_source = deploy  # type: ignore[method-assign]  # for these runs only
    try:
        assert passes(checks.name), f"{checks.name}: the tests fail with all checks"
        # Otherwise each check would seem to be noticed.
        assert not with_attacks or passes(checks.name, *ATTACK), f"{checks.name}: an attack that is not in the list"
        for number, message in enumerate(checks.messages):
            code = checks.without(number)
            if passes(checks.name) and (not with_attacks or passes(checks.name, *ATTACK)):
                yield message
    finally:
        LocalChain._deploy_source = original  # type: ignore[method-assign]


def run_apart(name: str, options: list[str]) -> str:
    """One example in a process of its own."""
    done = subprocess.run(args=[sys.executable, __file__, "--here", name, *options], capture_output=True, text=True,
                          cwd=ROOT)
    return done.stdout + (done.stderr[-2000:] if done.returncode else "")


def main() -> None:
    names = sys.argv[1:]
    if names[:1] == ["--here"]:
        checks = prepare(names[1])
        found = list(unnoticed(checks=checks, with_attacks=NO_ATTACK not in names))
        print(f"{names[1]}: {len(checks.messages)} checks, {len(found)} unnoticed")
        for message in found:
            print(f"  examples/{message}")
        return
    options = [name for name in names if name == NO_ATTACK]
    names = [name for name in names if name != NO_ATTACK] or sorted(path.stem for path in (ROOT / "examples").glob("*.py"))
    with ThreadPoolExecutor(WORKERS) as workers:
        for output in workers.map(lambda name: run_apart(name=name, options=options), names):
            print(output, end="", flush=True)


if __name__ == "__main__":
    main()
