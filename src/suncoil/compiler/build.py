"""Build a program: front end, Rust back end, then ``cargo build-sbf``."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ..project import find_root
from . import ir
from .rust import RUNTIME_DIR, GeneratedCrate, generate, write_crate

# Where the Solana installer puts its tools when they are not on PATH.
SOLANA_BIN = Path.home() / ".local/share/solana/install/active_release/bin"

TOOLS_VERSION = "v1.54"
"""Solana's platform-tools that Suncoil is tested with. cargo-build-sbf installs
them if needed, so programs do not depend on the installed Solana version."""
ARCHITECTURE = "v3"
"""The bytecode version (SBPF). Clusters no longer accept new programs with an
older one (SIMD-0500), but it is still the default of cargo-build-sbf."""

STACK_ERROR = re.compile(r"Function \S*?((?:ix|f|m)_\w+?)(?:17h[0-9a-f]{16}E)? (?:overflows|Stack offset)")


class BuildError(Exception):
    """The program could not be built; the message says what to do."""


@dataclass
class BuildResult:
    crate_dir: Path
    so_path: Path


def output_folder(program: Path) -> Path:
    """Where the crate of a program file goes, unless told otherwise."""
    return find_root(program.parent) / "target" / "suncoil" / program.stem


def emit(program: ir.Program, out: Path) -> GeneratedCrate:
    crate = generate(program)
    write_crate(crate=crate, out=out)
    return crate


def find_cargo_build_sbf() -> str | None:
    return find_tool("cargo-build-sbf")


def find_tool(name: str) -> str | None:
    """The path of a Solana command, also if it is not on PATH."""
    found = shutil.which(name)
    if found:
        return found
    candidate = SOLANA_BIN / name
    return str(candidate) if candidate.is_file() and os.access(path=candidate, mode=os.X_OK) else None


def build(
    program: ir.Program,
    out: Path,
    tools_version: str = TOOLS_VERSION,
) -> BuildResult:
    """Build ``program`` in the folder ``out``, unless nothing changed."""
    crate = emit(program=program, out=out)
    so = out / "target" / "deploy" / f"{crate.name}.so"
    fingerprint = _fingerprint(crate=crate, tools_version=tools_version)
    stamp = out / "target" / "suncoil.sha256"
    if so.is_file() and stamp.is_file() and stamp.read_text(encoding="utf-8") == _built(fingerprint=fingerprint, so=so):
        return BuildResult(crate_dir=out, so_path=so)
    tool = find_cargo_build_sbf()
    if tool is None:
        raise BuildError(
            "cargo-build-sbf not found: install the Solana CLI (https://solana.com/docs/intro/installation) "
            f"and make sure it is on PATH. The generated crate is in {out}."
        )
    cmd = [tool, "--manifest-path", str(out / "Cargo.toml"), "--tools-version", tools_version,
           "--arch", ARCHITECTURE]
    r = subprocess.run(args=cmd, capture_output=True, text=True)
    output = r.stdout + r.stderr
    if r.returncode != 0:
        raise BuildError(f"cargo-build-sbf failed (exit {r.returncode}) for the crate in {out}\n{output}")
    too_large = sorted(set(STACK_ERROR.findall(output)))
    if too_large:
        # cargo-build-sbf reports this, but succeeds; the program would crash.
        so.unlink(missing_ok=True)
        raise BuildError(
            f"too much data at once in {', '.join(f'`{name}`' for name in too_large)}: a function has 4096 bytes "
            "for its accounts, arguments and variables. Use smaller `Max(...)` sizes or fewer accounts in one "
            "instruction, move work into functions, or keep large data in an `AnyAccount` and use read(...) "
            "and write(...)."
        )
    if not so.is_file():
        raise BuildError(f"build finished but {so} is missing")
    stamp.write_text(data=_built(fingerprint=fingerprint, so=so), encoding="utf-8")
    return BuildResult(crate_dir=out, so_path=so)


def _fingerprint(crate: GeneratedCrate, tools_version: str) -> str:
    """Changes with everything that goes into a build."""
    digest = hashlib.sha256(repr((sorted(crate.files.items()), tools_version, ARCHITECTURE, find_cargo_build_sbf())).encode())
    for path in [RUNTIME_DIR / "Cargo.lock", RUNTIME_DIR / "Cargo.toml", *sorted((RUNTIME_DIR / "src").glob("*.rs"))]:
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _built(fingerprint: str, so: Path) -> str:
    """What the stamp of an up-to-date build says."""
    return f"{fingerprint} {hashlib.sha256(so.read_bytes()).hexdigest()}"
