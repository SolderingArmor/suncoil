"""Every kind of value and statement, compared with what Python does."""

from __future__ import annotations

import hashlib
from typing import Any

import pytest
from helpers import PROGRAMS, fails, line_of

from suncoil.client import Instruction, Keypair, LocalChain, Program

U64 = 2**64


@pytest.fixture
def program(chain: LocalChain) -> Program:
    return chain.load(PROGRAMS / "language.py")


@pytest.fixture
def data(chain: LocalChain, program: Program) -> Keypair:
    keypair = Keypair()
    program.create(payer=chain.wallet(), data=keypair, title="hé")
    return keypair


def set_values(program: Program, data: Keypair, **changes: Any) -> None:
    values: dict[str, Any] = {"status": "OPEN", "blob": b"", "maybe": None, "big": 0, "signed": 0,
                              "grid": [0, 0, 0, 0], "best": None}
    program.set_values(data=data, **{**values, **changes})


def test_new_account_is_empty(program: Program, data: Keypair) -> None:
    assert program.Data.at(data) == {
        "status": program.Status.OPEN, "title": "hé", "blob": b"", "digest": bytes(32), "items": [],
        "grid": [0, 0, 0, 0], "maybe": None, "big": 0, "signed": 0, "numbers": [], "best": None, "total": 0}


def test_every_type_round_trips(chain: LocalChain, program: Program, data: Keypair) -> None:
    best = {"name": "x" * 12, "votes": 3, "voter": chain.wallet().address}
    set_values(program=program, data=data, status=program.Status.DONE, blob=b"\x00\xff", maybe=U64 - 1, big=2**128 - 1,
               signed=-(2**127), grid=[1, 2, 3, 65535], best=best)
    stored = program.Data.at(data)
    assert stored.status == program.Status.DONE
    assert (stored.blob, stored.maybe, stored.big, stored.signed) == (b"\x00\xff", U64 - 1, 2**128 - 1, -(2**127))
    assert (stored.grid, stored.best) == ([1, 2, 3, 65535], best)
    assert stored.digest == hashlib.sha256(b"\x00\xff" + b"\x02" + b"\xff" * 16).digest()
    # A shorter value leaves nothing of the longer one behind.
    set_values(program=program, data=data)
    account = chain.account(data)
    assert account is not None and account.data[-100:] == bytes(100)


def test_too_long_values_are_rejected(chain: LocalChain, program: Program, data: Keypair) -> None:
    with fails(code=102, message="argument `title`"):
        program.create(payer=chain.wallet(), data=Keypair(), title="x" * 21)
    with fails(code=102, message="argument `blob`"):
        set_values(program=program, data=data, blob=bytes(17))
    with fails(code=102, message="argument `status`"):
        good = program.set_values.instruction(
            data=data, status="OPEN", blob=b"", maybe=None, big=0, signed=0, grid=[0] * 4, best=None)
        chain.send(Instruction(program=good.program, accounts=good.accounts,
                               data=good.data[:8] + b"\x03" + good.data[9:]))


def test_lists_of_structs(chain: LocalChain, program: Program, data: Keypair) -> None:
    for name in ("a", "b", "c", "d"):
        program.add_item(data=data, name=name)
    with fails(code=5902, message="the list is full", place=line_of(program="language.py", text="data.items.append")):
        program.add_item(data=data, name="e")
    voter = chain.wallet()
    program.vote(voter=voter, data=data, index=1, times=2)
    program.vote(voter=voter, data=data, index=3, times=5)
    items = program.Data.at(data)["items"]
    assert [item.votes for item in items] == [0, 2, 0, 5]
    assert [item.voter for item in items] == [None, voter.address, None, voter.address]
    with fails(code=5900, message="index is out of range"):
        program.vote(voter=voter, data=data, index=4, times=1)
    assert program.remove_item(data=data).returned == 5
    assert len(program.Data.at(data)["items"]) == 3


def test_optional_values(program: Program, data: Keypair) -> None:
    program.use_maybe(data=data)
    assert program.Data.at(data).total == 0
    with fails(code=6000, message="nothing there"):
        program.force_maybe(data=data)
    set_values(program=program, data=data, maybe=8, best={"name": "n", "votes": 1, "voter": None})
    program.use_maybe(data=data)
    assert program.Data.at(data).total == 9
    program.force_maybe(data=data)
    program.unwrap_best(data=data)
    stored = program.Data.at(data)
    assert (stored.total, stored.best.votes) == (8, 2)


@pytest.mark.parametrize(argnames="count", argvalues=[0, 1, 3, 100])
def test_loops(program: Program, data: Keypair, count: int) -> None:
    program.loops(data=data, count=count)
    numbers = [i * i for i in range(count) if i != 2 and i <= 6]
    stored = program.Data.at(data)
    assert (stored.numbers, stored.total, stored.grid) == (numbers, sum(numbers), [0, 1, 2, 3])


def test_loop_sees_appended_items(program: Program, data: Keypair) -> None:
    program.grow_while_looping(data=data)
    assert program.Data.at(data).numbers == [1, 2, 3, 4, 5]


def test_functions_and_methods(program: Program, data: Keypair) -> None:
    # bump_twice: total = 5, then 10; largest is 7; add(1) gives 11.
    assert program.helpers(data=data, amount=5).returned == 7 + 11
    assert program.Data.at(data).total == 11


def test_evaluation_order(program: Program, data: Keypair) -> None:
    program.order(data=data)


@pytest.mark.parametrize(argnames=("a", "b", "s"),
                         argvalues=[(3, 4, -9), (12, 0, 9), (2048, 5, -(2**63) + 1), (1, 63, 0)])
def test_operators(program: Program, a: int, b: int, s: int) -> None:
    assert program.operators(a=a, b=b, s=s).returned == {
        "power": a**b, "left": a << b, "right": s >> b, "bits": (a & 12) | (a ^ 5), "flipped": ~s,
        "smallest": min(a, 100), "distance": abs(s), "wrapped": (-a % U64) * (a + 1) % U64,
        "between": 1 < a <= 1024, "member": a in (1, 2, 2048),
        "hashed": hashlib.sha256(b"x" + a.to_bytes(length=8, byteorder="little")).digest(),
    }


@pytest.mark.parametrize(argnames=("a", "b", "s"), argvalues=[(3, 41, 0), (3, 63, 0), (1, 64, 0), (1, 1, -(2**63))])
def test_operators_overflow(program: Program, a: int, b: int, s: int) -> None:
    with fails(code=None, message="arithmetic overflow"):
        program.operators(a=a, b=b, s=s)


def test_contains(program: Program, data: Keypair) -> None:
    program.loops(data=data, count=5)
    assert program.contains(data=data, number=9).returned is True
    assert program.contains(data=data, number=4).returned is False


@pytest.mark.parametrize(argnames=("kind", "code", "text", "source"), argvalues=[
    (0, 5900, "index is out of range", "data.total = data.numbers[index]"),
    (1, 5903, "the list is empty", "        data.numbers.pop()"),
    (2, 5902, "the list is full", "            data.numbers.append(1)"),
    (3, None, "arithmetic overflow", "data.total - 1 - index"),
    (4, 5900, "index is out of range", "data.grid[index] = 1"),
])
def test_failures_name_the_line(program: Program, data: Keypair, kind: int, code: int | None, text: str,
                                source: str) -> None:
    with fails(code=code, message=text, place=line_of(program="language.py", text=source)):
        program.failing(data=data, kind=kind, index=2**64 - 1)


def test_custom_discriminator(program: Program, data: Keypair) -> None:
    assert program.short.instruction(data=data).data == b"\x07"
    program.short(data=data)
    assert program.Data.at(data).total == 7


def test_text_bytes_and_lists_grow(program: Program, data: Keypair) -> None:
    program.join(data=data, text="ö!", chunk=b"ab")
    stored = program.Data.at(data)
    assert (stored.title, stored.blob, stored.numbers) == ("hé-ö!", b"ab\x01\x02end", [1, 2, 1, 2])
    with fails(code=5907, message="the text is too long",
               place=line_of(program="language.py", text="data.title += text")):
        program.join(data=data, text="x" * 18, chunk=b"")
    with fails(code=5902, message="the list is full", place=line_of(program="language.py", text="data.blob += chunk")):
        program.join(data=data, text="", chunk=bytes(16))


def test_countdown(program: Program) -> None:
    assert program.countdown(start=2).returned == -3
    assert program.countdown(start=-9).returned == -9


BLOB = bytes(range(10, 25))
DIGEST = bytes(range(100, 132))


@pytest.mark.parametrize(argnames=("first", "last"),
                         argvalues=[(0, 15), (3, 7), (7, 3), (14, 99), (50, 60), (2**64 - 1, 2**64 - 1), (4, 4)])
def test_slices_are_cut_like_in_python(program: Program, first: int, last: int) -> None:
    pieces = program.cut(blob=BLOB, digest=DIGEST, first=first, last=last, status="PAUSED").events[0]
    assert (pieces.part, pieces.end) == (BLOB[first:last], BLOB[2:])
    assert (pieces.start, pieces.empty) == (DIGEST[-4:], bytes(32))
    assert pieces.number == int.from_bytes(bytes=DIGEST[:8], byteorder="big")
    assert (pieces.is_paused, pieces.is_other) == (True, True)


@pytest.mark.parametrize(
    argnames="blob", argvalues=[b"", b"\x01", b"\x01\x02\x03", b"\xff\xff\xff\xff", b"\x00\x00\x00\x00\x07", bytes(20)])
def test_numbers_from_bytes(program: Program, blob: bytes) -> None:
    for is_big in (True, False):
        value = int.from_bytes(bytes=blob, byteorder="big" if is_big else "little")
        if value < 2**32:
            assert program.number(blob=blob, is_big=is_big).returned == value
        else:
            with fails(code=4102, message="does not fit"):
                program.number(blob=blob, is_big=is_big)


def test_large_numbers_from_bytes(program: Program) -> None:
    assert program.large_number(blob=b"\xff" * 16 + bytes(4)).returned == 2**128 - 1
    for blob in (bytes(16) + b"\x01", b"\xff" * 20):
        with fails(code=4102, message="does not fit"):
            program.large_number(blob=blob)


def test_constant_lists(program: Program, data: Keypair) -> None:
    assert [program.table(row=r, column=c).returned for r in range(3) for c in range(3)] == list(range(1, 10))
    with fails(code=5900, message="index is out of range"):
        program.table(row=3, column=0)
    for index, (name, votes) in enumerate([("first", 2), ("second", 3)]):
        assert program.rename(data=data, index=index, name="new").returned is True
        item = program.Data.at(data)["items"][0]
        voter = "SysvarC1ock11111111111111111111111111111111" if index else None
        assert (item.name, item.votes, item.voter and str(item.voter)) == (name, votes, voter)
