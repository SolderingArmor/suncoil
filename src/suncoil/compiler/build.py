"""Build a program: front end, Rust back end, then ``cargo build-sbf``."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import ir
from .rust import GeneratedCrate, generate, write_crate

# Where the Solana installer puts its tools when they are not on PATH.
SOLANA_BIN = Path.home() / ".local/share/solana/install/active_release/bin"


class BuildError(Exception):
    pass


@dataclass
class BuildResult:
    crate_dir: Path
    so_path: Path


def default_out_dir(program: ir.Program) -> Path:
    return Path("target") / "suncoil" / program.name


def emit(program: ir.Program, source: str, source_name: str, out: Path) -> GeneratedCrate:
    crate = generate(program, source, source_name)
    write_crate(crate, out)
    return crate


def find_cargo_build_sbf() -> str | None:
    found = shutil.which("cargo-build-sbf")
    if found:
        return found
    candidate = SOLANA_BIN / "cargo-build-sbf"
    return str(candidate) if candidate.is_file() and os.access(candidate, os.X_OK) else None


def build(
    program: ir.Program,
    source: str,
    source_name: str,
    out: Path,
    tools_version: str | None = None,
    quiet: bool = False,
) -> BuildResult:
    crate = emit(program, source, source_name, out)
    tool = find_cargo_build_sbf()
    if tool is None:
        raise BuildError(
            "cargo-build-sbf not found: install the Solana CLI (https://solana.com/docs/intro/installation) "
            f"and make sure it is on PATH. The generated crate is in {out}."
        )
    cmd = [tool, "--manifest-path", str(out / "Cargo.toml")]
    if tools_version:
        cmd += ["--tools-version", tools_version]
    r = subprocess.run(cmd, capture_output=quiet, text=True)
    if r.returncode != 0:
        detail = f"\n{r.stdout}{r.stderr}" if quiet else ""
        raise BuildError(f"cargo-build-sbf failed (exit {r.returncode}) for the crate in {out}{detail}")
    so = out / "target" / "deploy" / f"{crate.name}.so"
    if not so.is_file():
        raise BuildError(f"build finished but {so} is missing")
    return BuildResult(out, so)
