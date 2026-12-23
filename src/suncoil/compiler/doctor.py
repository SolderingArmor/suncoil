"""Checks of the installation.

Versions alone do not show whether a toolchain works, so a small program is
built and run. ``suncoil build`` and ``suncoil test`` do this once for each
toolchain; ``suncoil doctor`` does it on demand and reports everything.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .build import ARCHITECTURE, TOOLS_VERSION, BuildError, build, find_tool
from .frontend import compile_source

INSTALL = "install the Solana CLI: https://solana.com/docs/intro/installation"

CANARY = '''
"""Uses what programs depend on: accounts, addresses, calls and errors."""
from suncoil import Address, Init, Mut, Payer, Seed, Signer, account, instruction, require, transfer_lamports, u64

@account
class Box:
    owner: Address
    total: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("box", self.owner)

@instruction
def create(owner: Payer, box: Init[Box]) -> None:
    box.owner = owner.key

@instruction
def add(owner: Mut[Signer], box: Mut[Box], amount: u64) -> None:
    require(box.owner == owner.key, "not the owner")
    for i in range(amount):
        box.total += i
    transfer_lamports(owner, box, amount)
'''


@dataclass
class Result:
    """The outcome of one check."""

    name: str
    ok: bool
    detail: str
    optional: bool = False


def examine() -> list[Result]:
    """Every check, for ``suncoil doctor``."""
    results = [Result(name="Python", ok=True, detail=sys.version.split()[0])]
    build_tool = _tool(name="cargo-build-sbf", optional=False)
    results += [build_tool, _tool(name="solana", optional=True), _package("solders"), _package("pytest"),
                _package("mypy")]
    if not build_tool.ok or not results[3].ok:
        return [*results, Result(name="test program", ok=False, detail="not run: something it needs is missing")]
    try:
        run_canary(TOOLS_VERSION)
    except BuildError as error:
        return [*results, Result(name="test program", ok=False, detail=str(error))]
    return [*results,
            Result(name="test program", ok=True, detail=f"builds with platform-tools {TOOLS_VERSION} and runs")]


def report(results: list[Result]) -> str:
    """The results as text."""
    lines = []
    for r in results:
        mark = "ok  " if r.ok else "note" if r.optional else "FAIL"
        lines.append(f"{mark}  {r.name}: {r.detail}")
    ready = all(r.ok or r.optional for r in results)
    return "\n".join([*lines, "", "Everything needed works." if ready else "Fix what is marked FAIL, then run this again."])


def check_toolchain_once(tools_version: str) -> None:
    """Run the test program if this toolchain has not passed before."""
    tool = find_tool("cargo-build-sbf")
    if tool is None or importlib.util.find_spec("solders") is None:
        return  # building reports the missing tool; without solders nothing can run
    state = f"{tool} {_version(tool)} {tools_version} {ARCHITECTURE} {CANARY}"
    passed = _cache_folder() / f"toolchain-{hashlib.sha256(state.encode()).hexdigest()[:16]}"
    if passed.is_file():
        return
    print("checking once that this Solana toolchain builds working programs ...", file=sys.stderr)
    run_canary(tools_version)
    passed.write_text(data=state, encoding="utf-8")


def run_canary(tools_version: str) -> None:
    """Build the test program and run it; raises ``BuildError`` if it does
    not do what it should."""
    from ..client import LocalChain, Program, TransactionFailed

    program = compile_source(source=CANARY, path="canary.py")
    result = build(program=program, out=_cache_folder() / "canary", tools_version=tools_version)
    chain = LocalChain()
    from .idl import generate_idl

    address = chain.deploy(result.so_path)
    canary: Program = chain.load(generate_idl(program=program, address=str(address)))
    alice, bob = chain.wallet(), chain.wallet()
    problem = ""
    try:
        canary.create(owner=alice)
        canary.add(owner=alice, amount=5)
        if canary.Box.get(owner=alice).total != 10:
            problem = "wrong result"
        else:
            canary.add(owner=bob, box=canary.Box.address(owner=alice), amount=1)
            problem = "a failing check did not stop the program"
    except TransactionFailed as error:
        if "not the owner" not in str(error):
            problem = str(error)
    if problem:
        raise BuildError(f"this Solana toolchain builds programs that do not work ({problem}). "
                         f"Update the Solana CLI, or report this with the output of `suncoil doctor`.")


def _cache_folder() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    folder = Path(base) / "suncoil"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _version(tool: str) -> str:
    r = subprocess.run(args=[tool, "--version"], capture_output=True, text=True)
    return ", ".join(r.stdout.split("\n")).strip(", ")


def _tool(name: str, optional: bool) -> Result:
    path = find_tool(name)
    if path is None:
        purpose = "needed for `suncoil deploy`" if optional else "needed to build programs"
        return Result(name=name, ok=False, detail=f"not found, {purpose}; {INSTALL}", optional=optional)
    return Result(name=name, ok=True, detail=f"{_version(path)} ({path})", optional=optional)


def _package(name: str) -> Result:
    try:
        return Result(name=name, ok=True, detail=importlib.metadata.version(name), optional=name == "mypy")
    except importlib.metadata.PackageNotFoundError:
        if name == "mypy":
            return Result(name=name, ok=False, detail="not installed; it finds more mistakes: uv add --dev mypy",
                          optional=True)
        return Result(name=name, ok=False, detail='not installed, needed for tests: uv add --dev "suncoil[test]"')
