"""The ``suncoil`` command."""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..project import ProjectError, default_program, ensure_program_keypair, find_root, read_idl
from . import ir
from .build import TOOLS_VERSION, BuildError, build, emit, output_folder
from .diagnostics import CompileError
from .frontend import compile_file
from .idl import generate_idl
from .irtext import format_program
from .typescript import UnsupportedIdl, generate_typescript

COMPILE_ERROR = 1
USAGE_ERROR = 2
BUILD_ERROR = 3


def main(argv: list[str] | None = None) -> int:
    """Run a command; returns the exit code."""
    arguments = sys.argv[1:] if argv is None else argv
    if arguments[:1] == ["test"]:  # everything after it is for pytest
        return run_tests(arguments[1:])
    args = _parser().parse_args(arguments)
    command: Callable[[argparse.Namespace], int] = args.run
    try:
        return command(args)
    except CompileError as error:
        path = _shown(_program_path(args))
        print(error.render(path.parent) + "\n", file=sys.stderr)
        print(f"{len(error.diagnostics)} error(s) in {path}", file=sys.stderr)
        return COMPILE_ERROR
    except (ProjectError, UnsupportedIdl) as error:
        print(f"error: {error}", file=sys.stderr)
        return USAGE_ERROR
    except BuildError as error:
        print(f"error: {error}", file=sys.stderr)
        return BUILD_ERROR
    except OSError as error:
        print(f"error: {error.filename or 'the system'}: {error.strerror or error}", file=sys.stderr)
        return USAGE_ERROR


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="suncoil", description="Solana programs in typed Python.")
    commands = parser.add_subparsers(metavar="command", required=True)

    def add(name: str, run: Callable[[argparse.Namespace], int], help_text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name=name, help=help_text, description=help_text)
        command.set_defaults(run=run)
        return command

    def add_with_program(name: str, run: Callable[[argparse.Namespace], int],
                         help_text: str) -> argparse.ArgumentParser:
        command = add(name=name, run=run, help_text=help_text)
        command.add_argument("file", type=Path, nargs="?",
                             help="the program (default: [tool.suncoil] program in pyproject.toml)")
        return command

    from .new import template_names

    new = add(name="new", run=create_project, help_text="Start a new project.")
    new.add_argument("name", help="name of the project and its folder")
    new.add_argument("--template", default="counter", choices=template_names(), help="the program to start from")
    add_with_program(name="check", run=check, help_text="Check a program and report errors.")
    commands.add_parser(name="test", help="Run the tests with pytest, e.g. `suncoil test -k deposit`.", add_help=False)
    build_command = add_with_program(name="build", run=build_program, help_text="Build a program (.so).")
    build_command.add_argument("-o", "--out", type=Path, help="folder for the Rust crate")
    build_command.add_argument("--tools-version", default=TOOLS_VERSION,
                               help="version of Solana's platform-tools (default: %(default)s)")
    client = add_with_program(name="client", run=write_client, help_text="Write a TypeScript client.")
    client.add_argument("-o", "--out", type=Path, help="the file to write (default: clients/<program>.ts)")
    idl = add_with_program(name="idl", run=write_idl,
                           help_text="Print the program's interface (IDL), compatible with Anchor.")
    idl.add_argument("-o", "--out", type=Path, help="write to a file instead")
    deploy_command = add_with_program(name="deploy", run=deploy_program, help_text="Deploy a program, or upgrade it.")
    deploy_command.add_argument("--cluster", default="devnet",
                                help="devnet, testnet, mainnet, localhost or an RPC address (default: %(default)s)")
    deploy_command.add_argument("--keypair", type=Path, help="who pays and may upgrade (default: that of the Solana CLI)")
    deploy_command.add_argument("--yes", action="store_true", help="do not ask before deploying to mainnet")
    doctor_command = add(name="doctor", run=run_doctor,
                         help_text="Check that everything needed is installed and works.")
    doctor_command.add_argument("--json", action="store_true", help="machine-readable output")
    add_with_program(name="ir", run=show_ir, help_text="Print the checked program as the compiler sees it.")
    emit_command = add_with_program(name="emit", run=emit_crate, help_text="Write the Rust crate without building it.")
    emit_command.add_argument("-o", "--out", type=Path, help="folder for the Rust crate")
    return parser


def _program_path(args: argparse.Namespace) -> Path:
    given: Path | None = getattr(args, "file", None)
    return given if given is not None else default_program()


def _compile(args: argparse.Namespace) -> tuple[Path, ir.Program]:
    path = _program_path(args)
    return path, compile_file(path)


def _shown(path: Path) -> Path:
    """A path as short as possible."""
    folder = Path.cwd()
    return path.relative_to(folder) if path.is_relative_to(folder) else path


# ---- commands ----


def create_project(args: argparse.Namespace) -> int:
    from .new import create

    folder = create(name=args.name, template=args.template, parent=Path.cwd())
    print(f"created {_shown(folder)}\n\n    cd {_shown(folder)}\n    uv run suncoil test")
    return 0


def check(args: argparse.Namespace) -> int:
    path, program = _compile(args)
    count = len(program.instructions)
    print(f"{_shown(path)}: ok ({count} instruction{'' if count == 1 else 's'}, {len(program.accounts)} account type(s))")
    return 0


def show_ir(args: argparse.Namespace) -> int:
    _, program = _compile(args)
    print(format_program(program), end="")
    return 0


def emit_crate(args: argparse.Namespace) -> int:
    path, program = _compile(args)
    out: Path = args.out or output_folder(path)
    emit(program=program, out=out)
    print(f"crate written to {_shown(out)}")
    return 0


def build_program(args: argparse.Namespace) -> int:
    from .doctor import check_toolchain_once

    path, program = _compile(args)
    print(f"building {_shown(path)} ...", file=sys.stderr)
    result = build(program=program, out=args.out or output_folder(path), tools_version=args.tools_version)
    check_toolchain_once(args.tools_version)
    print(f"built {_shown(result.so_path)} ({result.so_path.stat().st_size:,} bytes)")
    return 0


def run_tests(pytest_arguments: list[str]) -> int:
    """``suncoil test``: pytest, after a check that the toolchain works."""
    from .doctor import check_toolchain_once

    if importlib.util.find_spec("pytest") is None or importlib.util.find_spec("solders") is None:
        print('error: tests need more packages: uv add --dev "suncoil[test]"', file=sys.stderr)
        return USAGE_ERROR
    try:
        check_toolchain_once(TOOLS_VERSION)
    except BuildError as error:
        print(f"error: {error}", file=sys.stderr)
        return BUILD_ERROR
    return subprocess.run([sys.executable, "-m", "pytest", *pytest_arguments]).returncode


def write_client(args: argparse.Namespace) -> int:
    """From a program, or from the IDL (``.json``) of any Anchor program."""
    path = _program_path(args)
    if path.suffix == ".json":
        idl = read_idl(path)
        name = str(idl["metadata"]["name"])
    else:
        idl, name = generate_idl(program=compile_file(path), address=str(ensure_program_keypair(path))), path.stem
    out: Path = args.out or find_root(path.parent) / "clients" / f"{name}.ts"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(data=generate_typescript(idl), encoding="utf-8")
    print(f"wrote {_shown(out)}")
    return 0


def write_idl(args: argparse.Namespace) -> int:
    path, program = _compile(args)
    text = json.dumps(obj=generate_idl(program=program, address=str(ensure_program_keypair(path))), indent=2,
                      ensure_ascii=False)
    if args.out is None:
        print(text)
        return 0
    args.out.write_text(text + "\n", encoding="utf-8")
    print(f"wrote {_shown(args.out)}")
    return 0


def deploy_program(args: argparse.Namespace) -> int:
    from .deploy import deploy

    return deploy(path=_program_path(args), cluster=args.cluster, payer=args.keypair, confirmed=args.yes)


def run_doctor(args: argparse.Namespace) -> int:
    from .doctor import examine, report

    results = examine()
    print(json.dumps(obj=[vars(r) for r in results], indent=2) if args.json else report(results))
    return 0 if all(r.ok or r.optional for r in results) else BUILD_ERROR


if __name__ == "__main__":
    sys.exit(main())
