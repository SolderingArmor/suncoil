"""The generated TypeScript client gives the same results as the Python one.

It runs in plain Node, without packages; types are checked if ``tsc`` is
installed.
"""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from suncoil.client import Address, Instruction, Keypair, Program
from suncoil.client.chain import Chain
from suncoil.compiler.frontend import compile_file
from suncoil.compiler.idl import generate_idl
from suncoil.compiler.typescript import UnsupportedIdl, generate_typescript

ROOT = Path(__file__).resolve().parents[2]
TEST_PROGRAMS = ROOT / "tests/backend/programs"
FILES = [f for f in [*sorted((ROOT / "examples").glob("*.py")), *sorted(TEST_PROGRAMS.glob("*.py"))]
         if "@instruction" in f.read_text(encoding="utf-8")]
ADDRESS = "6B2kQwpH1NSoaDKZ5xqqdGWv7m7fEXFKvbGNJpJCJ3Tk"
ALICE = Keypair(bytes(range(32))).address
BOB = Keypair(bytes(range(1, 33))).address

node = pytest.mark.skipif(condition=shutil.which("node") is None, reason="node not installed")

# The types of @solana/kit that instructions have to fit.
KIT_TYPES = """
type Address = { readonly '__brand:@solana/kit': 'Address' } & { readonly '__encoding:@solana/kit': 'base58' } & string;
enum AccountRole { READONLY = 0, WRITABLE = 1, READONLY_SIGNER = 2, WRITABLE_SIGNER = 3 }
export interface KitInstruction {
    readonly accounts?: readonly { readonly address: Address; readonly role: AccountRole }[];
    readonly data?: Omit<Uint8Array, 'copyWithin' | 'fill' | 'reverse' | 'set' | 'sort'>;
    readonly programAddress: Address;
}
"""


def idl_of(path: Path) -> dict[str, Any]:
    return generate_idl(program=compile_file(path), address=ADDRESS)


def python_client(path: Path) -> Program:
    """A client that only builds instructions, without a chain."""

    class NoChain:
        def account(self, address: object) -> None:
            return None

    chain: Chain = NoChain()  # type: ignore[assignment]
    return Program(idl=idl_of(path), chain=chain, address=Address(ADDRESS))


def run_node(folder: Path, script: str) -> Any:
    """Run a module script next to the generated files; it prints JSON."""
    file = folder / "script.ts"
    file.write_text("const show = (value: unknown) => console.log(JSON.stringify(value, (_, v) => "
                    "typeof v === 'bigint' ? `${v}n` : v instanceof Uint8Array ? [...v] : v));\n" + script)
    r = subprocess.run(args=["node", "--no-warnings", str(file)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def as_json(i: Instruction) -> dict[str, Any]:
    return {
        "programAddress": str(i.program),
        "accounts": [{"address": str(a.address), "role": 2 * a.signer + a.writable} for a in i.accounts],
        "data": list(i.data),
    }


@node
def test_instructions_match_python(tmp_path: Path) -> None:
    for path in (ROOT / "examples/voting.py", TEST_PROGRAMS / "language.py", TEST_PROGRAMS / "calls.py"):
        (tmp_path / f"{path.stem}.ts").write_text(generate_typescript(idl_of(path)))
    result = run_node(folder=tmp_path, script=f"""
import * as voting from "./voting.ts";
import * as language from "./language.ts";
import * as calls from "./calls.ts";
const alice = "{ALICE}", bob = {{ address: "{BOB}" }};
show([
    await voting.instructions.createPoll({{ author: alice, id: 7, question: "Tea or 咖啡?", endsAt: -5n }}),
    await voting.instructions.vote({{ voter: bob, poll: alice, option: 2 }}),
    await language.instructions.setValues({{
        data: alice, status: language.Status.DONE, blob: Uint8Array.of(0, 255), maybe: 2n ** 64n - 1n,
        big: 2n ** 128n - 1n, signed: -(2n ** 127n), grid: [1, 2, 3, 65535],
        best: {{ name: "é", votes: 3, voter: null }},
    }}),
    await language.instructions.short({{ data: alice }}, bob),
    await calls.instructions.say({{ text: "hi", signers: [{{ address: bob.address as any, role: 2 }}, alice] }}),
]);
""")
    voting, language = python_client(ROOT / "examples/voting.py"), python_client(TEST_PROGRAMS / "language.py")
    short = language.short.instruction(data=ALICE)
    expected = [
        voting.create_poll.instruction(author=ALICE, id=7, question="Tea or 咖啡?", ends_at=-5),
        voting.vote.instruction(voter=BOB, poll=ALICE, option=2),
        language.set_values.instruction(
            data=ALICE, status="DONE", blob=b"\x00\xff", maybe=2**64 - 1, big=2**128 - 1, signed=-(2**127),
            grid=[1, 2, 3, 65535], best={"name": "é", "votes": 3, "voter": None}),
        Instruction(program=BOB, accounts=short.accounts, data=short.data),
    ]
    assert result[:4] == [as_json(i) for i in expected]
    assert result[4]["accounts"][-2:] == [{"address": str(BOB), "role": 2}, {"address": str(ALICE), "role": 0}]


@node
def test_accounts_events_and_errors(tmp_path: Path) -> None:
    path = ROOT / "examples/voting.py"
    (tmp_path / "voting.ts").write_text(generate_typescript(idl_of(path)))
    voting = python_client(path)
    options = [{"name": "tea", "votes": 2**63}]
    data = voting.Poll.encode(author=ALICE, id=1, question="?", status="OPEN", ends_at=9, options=options, bump=250)
    # An event of another program with the same bytes must be ignored.
    content = bytes(idl_of(path)["events"][0]["discriminator"]) + ALICE + BOB + b"\x03"
    event = f"Program data: {base64.b64encode(content).decode()}"
    logs = [f"Program {ADDRESS} invoke [1]", f"Program {BOB} invoke [2]", event, f"Program {BOB} success", event,
            f"Program {ADDRESS} consumed 5 of 10 compute units", f"Program {ADDRESS} success"]
    result = run_node(folder=tmp_path, script=f"""
import {{ accounts, errors, events }} from "./voting.ts";
let problem = "";
try {{ accounts.Vote.decode(Uint8Array.from({list(data)})); }} catch (error) {{ problem = String(error); }}
show([
    accounts.Poll.decode(Uint8Array.from({list(data)})),
    await accounts.Poll.address({{ author: "{ALICE}", id: 1n }}),
    events({json.dumps(logs)}), errors[6000], problem,
]);
""")
    assert result == [
        {"author": str(ALICE), "id": "1n", "question": "?", "status": 1, "endsAt": "9n",
         "options": [{"name": "tea", "votes": f"{2**63}n"}], "bump": 250},
        str(voting.Poll.address(author=ALICE, id=1)),
        [{"name": "Voted", "data": {"poll": str(ALICE), "voter": str(BOB), "option": 3}}],
        "the poll is not open", "Error: the account is not a Vote",
    ]


@node
def test_dicts_and_sets_match_python(tmp_path: Path) -> None:
    path = TEST_PROGRAMS / "dicts.py"
    (tmp_path / "dicts.ts").write_text(generate_typescript(idl_of(path)))
    program = python_client(path)
    team = {"lead": ALICE, "points": {"é": 7}}
    data = program.Board.encode(owner=ALICE, shares={BOB: 2**60}, roles={ALICE: "ADMIN"}, banned={BOB}, teams={1: team},
                                rounds=[{3}, set()], extra={"x": True})
    result = run_node(folder=tmp_path, script=f"""
import {{ accounts, instructions, Role }} from "./dicts.ts";
const alice = "{ALICE}" as any, bob = "{BOB}" as any;
const board = accounts.Board.decode(Uint8Array.from({list(data)}));
show([
    await instructions.create({{ payer: alice, board: bob, shares: new Map([[bob, 5], [alice, 6n]]) }}),
    await instructions.play({{ board: bob, numbers: new Set([1, 2]), extra: null }}),
    await instructions.giveRoles({{ board: bob, roles: new Map([[alice, Role.ADMIN]]) }}),
    [...board.shares], [...board.roles], [...board.banned], board.teams.get(1)?.points.get("é"),
    board.rounds.map((round) => [...round]), [...(board.extra ?? [])],
]);
""")
    assert result == [
        as_json(program.create.instruction(payer=ALICE, board=BOB, shares={BOB: 5, ALICE: 6})),
        as_json(program.play.instruction(board=BOB, numbers={1, 2}, extra=None)),
        as_json(program.give_roles.instruction(board=BOB, roles={ALICE: "ADMIN"})),
        [[str(BOB), f"{2**60}n"]], [[str(ALICE), 2]], [str(BOB)], 7, [[3], []], [["x", True]],
    ]


@node
def test_optional_accounts_match_python(tmp_path: Path) -> None:
    path = TEST_PROGRAMS / "optional.py"
    (tmp_path / "optional.ts").write_text(generate_typescript(idl_of(path)))
    result = run_node(folder=tmp_path, script=f"""
import {{ instructions }} from "./optional.ts";
const alice = "{ALICE}", bob = "{BOB}";
show([
    await instructions.buy({{ buyer: alice, profile: bob, price: 5 }}),
    await instructions.buy({{ buyer: alice, profile: bob, referrer: null, price: 5 }}, bob),
    await instructions.buy({{ buyer: alice, profile: bob, referrer: alice, price: 5 }}),
    await instructions.writeNote({{ payer: alice, note: bob, number: 1 }}),
    await instructions.look({{}}),
]);
""")
    program = python_client(path)
    buy = program.buy.instruction(buyer=ALICE, profile=BOB, price=5)
    assert [str(a.address) for a in buy.accounts] == [str(ALICE), str(BOB), ADDRESS]
    assert not buy.accounts[2].writable
    assert result[0] == as_json(buy)
    assert result[1]["accounts"][2] == {"address": str(BOB), "role": 0}, "the address that the program has here"
    assert result[2] == as_json(program.buy.instruction(buyer=ALICE, profile=BOB, referrer=ALICE, price=5))
    assert result[3] == as_json(program.write_note.instruction(payer=ALICE, note=BOB, number=1))
    assert result[4] == as_json(program.look.instruction())


@node
def test_addresses_match_python(tmp_path: Path) -> None:
    (tmp_path / "vault.ts").write_text(generate_typescript(idl_of(ROOT / "examples/vault.py")))
    owners = [Keypair(bytes([n]) * 32).address for n in range(40)] + [Address(bytes(32)), Address(b"\xff" * 32)]
    result = run_node(folder=tmp_path, script=f"""
import {{ accounts, addressBytes }} from "./vault.ts";
const bad = ["", "0", "z".repeat(44), "1".repeat(33), "l" + "{ALICE}".slice(1)].map((text) => {{
    try {{ addressBytes(text); return "accepted"; }} catch {{ return "rejected"; }}
}});
const owners = {json.dumps([str(o) for o in owners])};
show([bad, await Promise.all(owners.map((owner) => accounts.Vault.address({{ owner }})))]);
""")
    assert result[0] == ["rejected"] * 5
    assert result[1] == [str(Address.derive(Address(ADDRESS), "vault", owner)) for owner in owners]


@node
@pytest.mark.parametrize(argnames=("call", "problem"), argvalues=[
    ("vault.instructions.deposit({ owner: alice, amount: -1 })", "RangeError: -1 does not fit in u64"),
    ("vault.instructions.deposit({ owner: alice, amount: 2n ** 64n })", "does not fit in u64"),
    ("vault.instructions.deposit({ owner: alice, amount: 1.5 })", "RangeError"),
    ("vault.instructions.deposit({ owner: 'x0', amount: 1 })", "RangeError: not an address: x0"),
])
def test_bad_input_is_rejected(tmp_path: Path, call: str, problem: str) -> None:
    (tmp_path / "vault.ts").write_text(generate_typescript(idl_of(ROOT / "examples/vault.py")))
    result = run_node(folder=tmp_path, script=f"""
import * as vault from "./vault.ts";
const alice = "{ALICE}";
show(await {call}.then(() => "accepted", (error) => String(error)));
""")
    assert problem in result


@pytest.mark.skipif(condition=shutil.which("tsc") is None, reason="tsc not installed")
def test_types(tmp_path: Path) -> None:
    """Every client is valid under strict rules, and fits @solana/kit."""
    for path in FILES:
        (tmp_path / f"{path.stem}.ts").write_text(generate_typescript(idl_of(path)))
    (tmp_path / "kit.ts").write_text(KIT_TYPES)
    (tmp_path / "use.ts").write_text(f"""
import type {{ KitInstruction }} from "./kit";
import {{ accounts, instructions }} from "./voting";
const signer = {{ address: "{ALICE}" }};
export const kit: Promise<KitInstruction> = instructions.vote({{ voter: signer, poll: "{BOB}", option: 1 }});
export const votes = (data: Uint8Array): bigint | undefined => accounts.Poll.decode(data).options[0]?.votes;
// @ts-expect-error  a required argument is missing
export const missing = instructions.vote({{ voter: signer, poll: "{BOB}" }});
// @ts-expect-error  wrong type
export const wrong = instructions.createPoll({{ author: signer, id: "1", question: "?", endsAt: 1 }});
""")
    r = subprocess.run(
        args=["tsc", "--noEmit", "--strict", "--noUncheckedIndexedAccess", "--exactOptionalPropertyTypes", "--target",
              "es2022", "--lib", "es2022,dom,dom.iterable", "--module", "esnext", "--moduleResolution", "bundler",
              *map(str, sorted(tmp_path.glob("*.ts")))], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout


def test_unsupported_idl() -> None:
    idl = idl_of(ROOT / "examples/vault.py")
    idl["types"].append({"name": "Shape", "type": {"kind": "enum", "variants": [
        {"name": "Circle", "fields": [{"name": "radius", "type": "u64"}]}]}})
    with pytest.raises(expected_exception=UnsupportedIdl, match="variants with values, as in `Shape`"):
        generate_typescript(idl)
