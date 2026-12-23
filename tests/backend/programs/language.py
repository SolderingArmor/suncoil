"""Test program: every kind of value and statement."""

from copy import deepcopy
from enum import Enum
from typing import Annotated

from suncoil import (
    Address, Exactly, Init, Max, Mut, Payer, account, emit, event, instruction, require, sha256, struct, u8, u16, u32, u64, i64,
    i128, u128, wrapping_add, wrapping_mul, wrapping_sub,
)

LIMIT: u64 = 2 ** 10
DOUBLE_LIMIT: u64 = LIMIT * 2
SLOTS: u32 = 4
NAME: Annotated[str, Max(8)] = "sun"


class Status(Enum):
    OPEN = 0
    PAUSED = 1
    DONE = 2


@struct
class Item:
    name: Annotated[str, Max(12)]
    votes: u32
    voter: Address | None


@account
class Data:
    status: Status
    title: Annotated[str, Max(20)]
    blob: Annotated[bytes, Max(16)]
    digest: Annotated[bytes, Exactly(32)]
    items: Annotated[list[Item], Max(4)]
    grid: Annotated[list[u16], Exactly(SLOTS)]
    maybe: u64 | None
    big: u128
    signed: i128
    numbers: Annotated[list[u64], Max(8)]
    best: Item | None
    total: u64

    def add(self, amount: u64) -> u64:
        """Adds and returns the new total."""
        self.total += amount
        return self.total

    def is_done(self) -> bool:
        return self.status == Status.DONE


def largest(numbers: Annotated[list[u64], Max(8)]) -> u64:
    best: u64 = 0
    for number in numbers:
        if number > best:
            best = number
    return best


def bump_twice(data: Mut[Data], amount: u64) -> None:
    data.add(amount)
    data.add(data.total)


@instruction
def create(payer: Payer, data: Init[Data], title: Annotated[str, Max(20)]) -> None:
    data.title = title
    data.status = Status.OPEN


@instruction
def set_values(
    data: Mut[Data], status: Status, blob: Annotated[bytes, Max(16)], maybe: u64 | None, big: u128, signed: i128,
    grid: Annotated[list[u16], Exactly(SLOTS)], best: Item | None,
) -> None:
    data.status = status
    data.blob = blob
    data.maybe = maybe
    data.big = big
    data.signed = signed
    data.grid = grid
    data.best = best
    data.digest = sha256(blob, status, big)


@instruction
def add_item(data: Mut[Data], name: Annotated[str, Max(12)]) -> None:
    data.items.append(Item(name=name, votes=0, voter=None))


@instruction
def vote(voter: Payer, data: Mut[Data], index: u8, times: u32) -> None:
    data.items[index].votes += times
    data.items[index].voter = voter.key


@instruction
def remove_item(data: Mut[Data]) -> u32:
    last = data.items.pop()
    return last.votes


@instruction
def use_maybe(data: Mut[Data]) -> None:
    if data.maybe is not None:
        data.total = data.maybe + 1
    else:
        data.total = 0


@instruction
def force_maybe(data: Mut[Data]) -> None:
    value = data.maybe
    assert value is not None, "nothing there"
    data.total = value


@instruction
def unwrap_best(data: Mut[Data]) -> None:
    if data.best is not None:
        data.best.votes = data.best.votes + 1


@instruction
def loops(data: Mut[Data], count: u64) -> None:
    data.numbers.clear()
    for i in range(count):
        if i == 2:
            continue
        if i > 6:
            break
        data.numbers.append(i * i)
    total: u64 = 0
    left = len(data.numbers)
    while left > 0:
        left -= 1
        total += data.numbers[left]
    data.total = total
    for i in range(1, SLOTS):
        data.grid[i] = u16(i)


@instruction
def grow_while_looping(data: Mut[Data]) -> None:
    data.numbers = [1]
    for number in data.numbers:
        if number < 5:
            data.numbers.append(number + 1)


@instruction
def helpers(data: Mut[Data], amount: u64) -> u64:
    data.total = 0
    bump_twice(data=data, amount=amount)
    data.numbers = [3, amount, 7]
    return largest(data.numbers) + data.add(1)


@instruction
def order(data: Mut[Data]) -> None:
    """Python evaluates from left to right, also when a call changes data."""
    data.total = 1
    data.total = data.total + data.add(10)
    require(condition=data.total == 12, message="left side first")
    require(condition=data.total != data.add(1), message="compares the old value")
    data.numbers = [0, 0, 0]
    data.total = 1
    data.numbers[data.add(1)] = data.total
    require(condition=data.numbers[2] == 1, message="value before target")


@struct
class Results:
    power: u64
    left: u64
    right: i64
    bits: u64
    flipped: i64
    smallest: u64
    distance: i64
    wrapped: u64
    between: bool
    member: bool
    hashed: Annotated[bytes, Exactly(32)]


@instruction
def operators(a: u64, b: u8, s: i64) -> Results:
    return Results(
        power=a ** b,
        left=a << b,
        right=s >> b,
        bits=(a & 12) | (a ^ 5),
        flipped=~s,
        smallest=min(a, 100),
        distance=abs(s),
        wrapped=wrapping_mul(a=wrapping_sub(a=0, b=a), b=wrapping_add(a=a, b=1)),
        between=1 < a <= LIMIT,
        member=a in (1, 2, DOUBLE_LIMIT),
        hashed=sha256("x", a),
    )


@instruction
def contains(data: Mut[Data], number: u64) -> bool:
    return number in data.numbers and not data.is_done() and data.title != NAME


@instruction
def failing(data: Mut[Data], kind: u8, index: u64) -> None:
    if kind == 0:
        data.total = data.numbers[index]
    elif kind == 1:
        data.numbers.clear()
        data.numbers.pop()
    elif kind == 2:
        while True:
            data.numbers.append(1)
    elif kind == 3:
        data.total = data.total - 1 - index
    else:
        data.grid[index] = 1


@instruction(discriminator=b"\x07")
def short(data: Mut[Data]) -> None:
    data.total = 7


@instruction
def countdown(start: i64) -> i64:
    lowest = start
    for i in range(-3, start):
        lowest = min(lowest, i)
    return lowest


@instruction
def join(data: Mut[Data], text: Annotated[str, Max(20)], chunk: Annotated[bytes, Max(16)]) -> None:
    """Text, bytes and lists grow with ``+=``."""
    data.title += "-"
    data.title += text
    data.blob += chunk
    data.blob += bytes([1, len_of(chunk)])
    data.blob += b"end"
    data.numbers += [1, 2]
    data.numbers += data.numbers


def len_of(chunk: Annotated[bytes, Max(16)]) -> u8:
    return u8(len(chunk))


Hash = Annotated[bytes, Exactly(32)]
Row = Annotated[list[u8], Exactly(3)]
CLOCK: Address = Address("SysvarC1ock11111111111111111111111111111111")
ROWS: Annotated[list[Row], Exactly(3)] = [[1, 2, 3], [4, 5, 6], [7, 8, 9]]
ITEMS: Annotated[list[Item], Exactly(2)] = [Item(name="first", votes=1, voter=None),
                                            Item(name="second", votes=2, voter=CLOCK)]


@event
class Pieces:
    part: Annotated[bytes, Max(20)]
    end: Annotated[bytes, Max(20)]
    start: Annotated[bytes, Exactly(4)]
    empty: Hash
    number: u64
    is_paused: bool
    is_other: bool


@instruction
def cut(blob: Annotated[bytes, Max(20)], digest: Hash, first: u64, last: u64, status: Status) -> None:
    emit(Pieces(
        part=blob[first:last], end=blob[2:], start=digest[-4:], empty=bytes(32),
        number=u64.from_bytes(bytes=digest[:8], byteorder="big"), is_paused=status is Status.PAUSED,
        is_other=status is not Status.DONE,
    ))


@instruction
def number(blob: Annotated[bytes, Max(20)], is_big: bool) -> u32:
    return u32.from_bytes(bytes=blob, byteorder="big") if is_big else u32.from_bytes(bytes=blob, byteorder="little")


@instruction
def large_number(blob: Annotated[bytes, Max(20)]) -> u128:
    return u128.from_bytes(bytes=blob, byteorder="little")


@instruction
def table(row: u64, column: u64) -> u8:
    return ROWS[row][column]


@instruction
def rename(data: Mut[Data], index: u64, name: Annotated[str, Max(6)]) -> bool:
    """Short text fits where longer text does; constant lists give copies."""
    data.title = name
    data.items = [deepcopy(ITEMS[index])]
    data.items[0].votes += 1
    return data.title == name and data.items[0].name != name
