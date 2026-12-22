"""Suncoil projects: where the program, its keypair and its output are."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

from .address import Address


class ProjectError(Exception):
    """The project is not set up as a command needs it."""


def read_idl(path: Path) -> dict[str, Any]:
    """The IDL of a program: a JSON file that describes how to call it."""
    try:
        idl = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise ProjectError(f"{path} is not a JSON file") from None
    if not isinstance(idl, dict) or "instructions" not in idl or "name" not in idl.get("metadata", {}):
        raise ProjectError(f"{path} is not an IDL in the format of Anchor 0.30 or later; "
                           "`anchor idl convert` updates older ones")
    return idl


def find_root(start: Path) -> Path:
    """The nearest folder with a ``pyproject.toml``, or ``start``."""
    folder = start.resolve()
    for candidate in [folder, *folder.parents]:
        if (candidate / "pyproject.toml").is_file():
            return candidate
    return folder


def default_program(start: Path | None = None) -> Path:
    """The program named in ``pyproject.toml``: ``[tool.suncoil] program = "..."``."""
    root = find_root(start or Path.cwd())
    manifest = root / "pyproject.toml"
    try:
        settings = tomllib.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else {}
    except ValueError as error:
        raise ProjectError(f"{manifest}: {error}") from None
    program = settings.get("tool", {}).get("suncoil", {}).get("program")
    if not isinstance(program, str):
        raise ProjectError("which program? Name its file, or set `program = \"...\"` under [tool.suncoil] "
                           "in pyproject.toml")
    return root / program


def program_keypair_path(program: Path) -> Path:
    """The keypair whose address the program gets. Not in ``target``, which
    people delete: losing it means deploying to a new address."""
    return find_root(program.parent) / "keys" / f"{program.stem}-keypair.json"


def ensure_program_keypair(program: Path) -> Address:
    """The address of a program; its keypair is created if missing."""
    address = program_address(program)
    if address is not None:
        return address
    from .client import Keypair

    keypair = Keypair()
    keypair.save(program_keypair_path(program))
    return keypair.address


def program_address(program: Path) -> Address | None:
    """The address of a program, if its keypair exists."""
    path = program_keypair_path(program)
    if not path.is_file():
        return None
    try:
        return Address(bytes(json.loads(path.read_text(encoding="utf-8")))[32:])
    except (ValueError, TypeError):
        raise ProjectError(f"{path} is damaged: restore it from a backup, or delete it to get a new address") from None
