"""Dicts and sets across the border of the program: clients, accounts,
arguments, events, and data that an attacker sends."""

from __future__ import annotations

from pathlib import Path

import pytest
from helpers import fails

from suncoil.client import Address, Instruction, Keypair, LocalChain, Program
from suncoil.compiler.frontend import compile_file, compile_source
from suncoil.compiler.idl import generate_idl

PATH = Path(__file__).parent / "programs/dicts.py"


@pytest.fixture
def board(chain: LocalChain) -> tuple[Program, Keypair, Keypair]:
    """The program, its owner, and an account."""
    program, owner, account = chain.load(PATH), chain.wallet(), Keypair()
    program.create(payer=owner, board=account, shares={owner: 5})
    return program, owner, account


def test_client_gives_dicts_and_sets(board: tuple[Program, Keypair, Keypair]) -> None:
    program, owner, account = board
    ann, bob = Keypair().address, Keypair().address
    found = program.Board.at(account)
    assert found.shares == {owner.address: 5}
    assert (found.banned, found.roles, found.rounds, found.extra) == (set(), {}, [], None)

    receipt = program.add_share(owner=owner, board=account, holder=ann, amount=3)
    assert receipt.returned == 8
    assert receipt.events == [{"event": "Changed", "shares": {owner.address: 5, ann: 3}, "banned": set()}]
    assert list(program.Board.at(account).shares) == [owner.address, ann], "in the order of the program"

    assert program.give_roles(board=account, roles={ann: "ADMIN", bob: program.Role.GUEST}).returned == 1
    assert program.Board.at(account).roles == {ann: program.Role.ADMIN, bob: program.Role.GUEST}
    assert program.ban(board=account, holders={ann, bob}).returned == {owner.address: 5}
    found = program.Board.at(account)
    assert (found.banned, found.roles) == ({ann, bob}, {})
    with fails(code=6001, message="this holder is banned"):
        program.add_share(owner=owner, board=account, holder=bob, amount=1)


def test_nested(board: tuple[Program, Keypair, Keypair]) -> None:
    program, owner, account = board
    assert program.score(board=account, team=1, player="ann", points=5).returned == 5
    assert program.score(board=account, team=1, player="ben", points=2).returned == 7
    assert program.score(board=account, team=1, player="ann", points=1).returned == 8
    program.score(board=account, team=9, player="é", points=1)
    assert program.play(board=account, numbers={3, 1, 2}, extra={"x": True}).returned == 3
    assert program.play(board=account, numbers=[1, 9], extra=None).returned == 1
    found = program.Board.at(account)
    assert found.teams == {1: {"lead": owner.address, "points": {"ann": 6, "ben": 2}},
                           9: {"lead": owner.address, "points": {"é": 1}}}
    assert (found.rounds, found.extra) == ([{1, 2, 3}, {1, 9}], None)
    with fails(code=5914, message="the dict or set is full"):
        program.score(board=account, team=2, player="ann", points=5)


def test_no_key_twice_and_not_too_many(chain: LocalChain, board: tuple[Program, Keypair, Keypair]) -> None:
    """Python's client cannot build these arguments, but anybody can send them."""
    program, _, account = board
    holder = Keypair().address
    good: Instruction = program.ban.instruction(board=account, holders={holder})
    start = good.data[:8]

    def send(content: bytes) -> None:
        chain.send(Instruction(program=good.program, accounts=good.accounts, data=start + content),
                   signers=[chain.wallet()])

    other = Keypair().address
    with fails(102):
        send(b"\x02\0\0\0" + holder + holder)
    with fails(102):
        send(b"\x04\0\0\0" + b"".join(Keypair().address for _ in range(4)))
    with fails(102):
        send(b"\xff\xff\xff\xff" + holder)
    send(b"\x02\0\0\0" + holder + other)
    assert program.Board.at(account).banned == {holder, other}

    roles = program.give_roles.instruction(board=account, roles={holder: "GUEST"})
    with fails(102):
        chain.send(Instruction(program=roles.program, accounts=roles.accounts,
                               data=roles.data[:8] + b"\x02\0\0\0" + (holder + b"\x02") * 2),
                   signers=[chain.wallet()])


def test_bad_values_in_the_client(board: tuple[Program, Keypair, Keypair]) -> None:
    program, _, account = board
    with pytest.raises(expected_exception=TypeError, match="roles must be a dict"):
        program.give_roles(board=account, roles=[1])
    with pytest.raises(expected_exception=TypeError, match="holders must be a set"):
        program.ban(board=account, holders=5)
    with pytest.raises(expected_exception=ValueError, match="does not fit in u8"):
        program.play(board=account, numbers={300}, extra=None)
    assert "holders: set[Address]" in program.ban.usage
    assert "roles: dict[Address, Role]" in program.give_roles.usage


def test_idl_works_without_suncoil() -> None:
    """Other tools see lists, which have the same bytes."""
    idl = generate_idl(program=compile_file(PATH), address=str(Address(bytes(32))))
    types = {t["name"]: t["type"] for t in idl["types"]}
    fields = {f["name"]: f["type"] for f in types["Board"]["fields"]}
    assert fields["shares"] == {"vec": {"defined": {"name": "AddressToU64"}}}
    assert fields["banned"] == {"vec": "pubkey"}
    assert types["AddressToU64"]["fields"] == [{"name": "key", "type": "pubkey"}, {"name": "value", "type": "u64"}]
    own = idl["metadata"]["suncoil"]["types"]
    assert own["fields"]["Board"]["rounds"] == {"vec": {"set": "u8"}}
    assert own["args"]["ban"] == {"holders": {"set": "pubkey"}}
    assert own["returns"] == {"ban": {"dict": ["pubkey", "u64"]}}


def test_entries_have_names_of_their_own() -> None:
    """A class of the program can have the name that an entry would get."""
    idl = generate_idl(compile_source("""
from typing import Annotated
from suncoil import Max, instruction, struct, u8

@struct
class Text:
    a: u8

@struct
class TextToU8:
    a: u8

@instruction
def run(first: TextToU8, second: Annotated[dict[Annotated[str, Max(3)], u8], Max(3)],
        third: Annotated[dict[u8, Text], Max(3)], fourth: Annotated[dict[u8, Annotated[str, Max(3)]], Max(3)]) -> None:
    pass
"""))
    types = {t["name"]: t["type"] for t in idl["types"]}
    assert len(types) == len(idl["types"]) == 5
    names = [arg["type"]["vec"]["defined"]["name"] for arg in idl["instructions"][0]["args"][1:]]
    values = [types[name]["fields"][1]["type"] for name in names]
    assert values == ["u8", {"defined": {"name": "Text"}}, "string"]
    assert names[0] != "TextToU8"
