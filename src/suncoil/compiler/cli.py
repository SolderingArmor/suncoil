"""`suncoil` command line."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .build import BuildError, build, default_out_dir, emit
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
    for name, help_text in [
        ("emit", "generate the Rust crate for a program, without building it"),
        ("build", "generate the Rust crate and build it with cargo build-sbf"),
    ]:
        p = sub.add_parser(name, help=help_text)
        p.add_argument("file", type=Path)
        p.add_argument("-o", "--out", type=Path, help="crate directory (default: target/suncoil/<program>)")
        if name == "build":
            p.add_argument("--tools-version", help="platform-tools version passed to cargo build-sbf, e.g. v1.54")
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
    elif args.command == "check":
        n = len(program.instructions)
        print(f"{path}: ok ({n} instruction{'' if n == 1 else 's'}, {len(program.accounts)} account type(s))")
    else:
        out: Path = args.out or default_out_dir(program)
        if args.command == "emit":
            emit(program, source, path.name, out)
            print(f"crate written to {out}")
        else:
            try:
                result = build(program, source, path.name, out, tools_version=args.tools_version)
            except BuildError as e:
                print(f"error: {e}", file=sys.stderr)
                return 3
            print(f"built {result.so_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
