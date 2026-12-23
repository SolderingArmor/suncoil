"""The ``suncoil`` command. Building and deploying are tested in
tests/backend and tests/client."""

from __future__ import annotations

import json
import tomllib
import subprocess
import sys
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair
from suncoil.compiler import doctor
from suncoil.compiler.build import BuildError
from suncoil.compiler.cli import main
from suncoil.compiler.new import template_names
from suncoil.project import program_address, program_keypair_path

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty current folder."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.mark.parametrize(argnames="template", argvalues=template_names())
def test_new_project(folder: Path, template: str, capsys: pytest.CaptureFixture[str],
                     monkeypatch: pytest.MonkeyPatch) -> None:
    assert main(["new", "my-app", "--template", template]) == 0
    project = folder / "my-app"
    assert "cd my-app" in capsys.readouterr().out
    monkeypatch.chdir(project / "tests")
    assert main(["check"]) == 0  # finds the program from any folder of the project
    test = (project / "tests/test_my_app.py").read_text()
    assert '"my_app.py"' in test and f"{template}.py" not in test
    ignored = (project / ".gitignore").read_text().splitlines()
    assert "*keypair*.json" in ignored and "target/" in ignored


@pytest.mark.parametrize(argnames="name", argvalues=["Bank", "1bank", "../bank", "class", "suncoil", "a b", ""])
def test_new_rejects_bad_names(folder: Path, name: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["new", name]) == 2
    assert "error:" in capsys.readouterr().err
    assert list(folder.iterdir()) == []


def test_new_never_overwrites(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (folder / "bank").mkdir()
    assert main(["new", "bank"]) == 2
    assert "exists already" in capsys.readouterr().err


def test_no_program(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check"]) == 2
    assert "which program?" in capsys.readouterr().err


def test_new_project_finds_suncoil(folder: Path) -> None:
    """From a repository: Suncoil is not in the package index."""
    main(["new", "bank"])
    settings = tomllib.loads((folder / "bank/pyproject.toml").read_text())
    assert settings["tool"]["uv"]["sources"]["suncoil"] == {"path": str(ROOT), "editable": True}


@pytest.mark.parametrize(argnames="arguments, text", argvalues=[
    (["check", "missing.py"], "missing.py: No such file"),
    (["check", "binary.py"], "binary.py is not a text file in UTF-8"),
    (["client", "wrong.json"], "wrong.json is not an IDL"),
    (["deploy", "missing.py", "--cluster", "devnett"], "unknown cluster `devnett`"),
])
def test_errors_without_traceback(folder: Path, arguments: list[str], text: str,
                                  capsys: pytest.CaptureFixture[str]) -> None:
    (folder / "binary.py").write_bytes(b"\xff\xfe")
    (folder / "wrong.json").write_text("{}")
    assert main(arguments) != 0
    assert text in capsys.readouterr().err


def test_idl_and_client(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    main(["new", "bank", "--template", "vault"])
    program = folder / "bank/bank.py"
    capsys.readouterr()
    assert main(["idl", str(program)]) == 0
    idl = json.loads(capsys.readouterr().out)
    keypair = program_keypair_path(program)
    assert keypair == folder / "bank/keys/bank-keypair.json"
    assert keypair.stat().st_mode & 0o777 == 0o600
    assert Address(idl["address"]) == Keypair.load(keypair).address == program_address(program)

    assert main(["client", str(program)]) == 0
    client = (folder / "bank/clients/bank.ts").read_text()
    assert f'programAddress = "{idl["address"]}"' in client, "the address stays the same"

    # A client can also be made from an IDL alone.
    (folder / "other.json").write_text(json.dumps(idl))
    assert main(["client", "other.json", "-o", "other.ts"]) == 0
    assert (folder / "other.ts").read_text() == client


def test_idl_follows_anchor() -> None:
    from suncoil.compiler.frontend import compile_file
    from suncoil.compiler.idl import generate_idl

    idl = generate_idl(program=compile_file(ROOT / "examples/vault.py"), address="address")
    assert idl["metadata"]["spec"] == "0.1.0"
    deposit = next(i for i in idl["instructions"] if i["name"] == "deposit")
    assert deposit == {
        "name": "deposit",
        "discriminator": [242, 35, 198, 137, 82, 225, 242, 182],  # sha256("global:deposit")[:8], as in Anchor
        "accounts": [
            {"name": "owner", "writable": True, "signer": True},
            {"name": "vault", "writable": True, "pda": {"seeds": [
                {"kind": "const", "value": list(b"vault")}, {"kind": "account", "path": "owner"}]}},
            {"name": "system_program", "address": "1" * 32},
        ],
        "args": [{"name": "amount", "type": "u64"}],
    }
    assert idl["errors"][0] == {"code": 6000, "name": "NotYourVault", "msg": "not your vault"}


def test_doctor_reports_problems(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(target=doctor, name="find_tool", value=lambda name: None)
    assert main(["doctor"]) == 3
    out = capsys.readouterr().out
    assert "FAIL  cargo-build-sbf: not found, needed to build programs; install the Solana CLI" in out
    assert "note  solana: not found" in out
    assert main(["doctor", "--json"]) == 3
    assert {"name": "test program", "ok": False} .items() <= json.loads(capsys.readouterr().out)[-1].items()


def test_broken_toolchain_is_noticed(monkeypatch: pytest.MonkeyPatch) -> None:
    if doctor.find_tool("cargo-build-sbf") is None:
        pytest.skip("cargo-build-sbf not installed")
    # A program that adds wrongly stands in for a toolchain that compiles wrongly.
    monkeypatch.setattr(target=doctor, name="CANARY",
                        value=doctor.CANARY.replace("box.total += i", "box.total += i + 1"))
    with pytest.raises(expected_exception=BuildError, match="do not work .wrong result"):
        doctor.run_canary(doctor.TOOLS_VERSION)


def test_compiler_needs_no_packages() -> None:
    """Checking and generating code work without solders or anything else."""
    code = ("import sys; sys.modules['solders'] = None\n"
            "from suncoil.compiler.cli import main\n"
            f"sys.exit(main(['check', {str(ROOT / 'examples/voting.py')!r}]))")
    r = subprocess.run(args=[sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
