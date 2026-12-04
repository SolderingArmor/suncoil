"""`suncoil` command line."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .diagnostics import CompileError
from .frontend import compile_source
from .irtext import format_program


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="suncoil", description="Typed Python for Solana programs.")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="type-check a program and report errors")
    check.add_argument("file", type=Path)
    show_ir = sub.add_parser("ir", help="print the typed IR of a program")
    show_ir.add_argument("file", type=Path)
    args = parser.parse_args(argv)

    path: Path = args.file
    try:
        source = path.read_text(encoding="utf-8")
    except OSError as e:
        print(f"error: cannot read {path}: {e.strerror}", file=sys.stderr)
        return 2
    try:
        program = compile_source(source, str(path))
    except CompileError as e:
        for d in e.diagnostics:
            print(d.render(str(path), source) + "\n", file=sys.stderr)
        print(f"{len(e.diagnostics)} error(s) in {path}", file=sys.stderr)
        return 1

    if args.command == "ir":
        print(format_program(program), end="")
    else:
        n = len(program.instructions)
        print(f"{path}: ok ({n} instruction{'' if n == 1 else 's'}, {len(program.accounts)} account type(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
