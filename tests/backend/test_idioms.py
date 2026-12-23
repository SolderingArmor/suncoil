"""Everyday Python, one construct at a time: each function gives the same
result, or fails in the same cases, as when Python runs it."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from differential import HEADER, Model, plain

from suncoil.compiler.frontend import compile_source
from suncoil.client import Keypair, LocalChain, TransactionFailed

DEFINITIONS = '''
import math
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from enum import Enum, auto
from typing import Self

class Color(Enum):
    RED = 0
    GREEN = 1
    BLUE = 2

@struct
class Order:
    price: u64
    size: u64 = 10
    color: Color = Color.GREEN

    def value(self, fee: u64 = 1) -> u64:
        return self.price * self.size + fee

    def is_larger(self, other: Order) -> bool:
        return self.value() > other.value(fee=0)

BEST: Order = Order(5)
NOTHING: u64 | None = None

def least_and_most(items: Annotated[list[u16], Max(5)]) -> tuple[u16, u16]:
    return min(items), max(items)

def pair_and_list(z: u8) -> tuple[Pair, Annotated[list[u16], Max(5)]]:
    return Pair(z), [u16(z), 2]

def power(base: u64, exponent: u8 = 2) -> u64:
    return pow(base, exponent)

class Rank(Enum):
    LOW = 1
    MIDDLE = 5
    HIGH = 10

    def is_above(self, other: "Rank") -> bool:
        return self.value > other.value

    @staticmethod
    def both(first: "Rank", second: "Rank | None") -> "Annotated[list[Rank], Max(2)]":
        return [first] if second is None else [first, second]

class Level(Enum):
    HIGH = -300
    LOW = 10
    NEXT = auto()

    def is_low(self) -> bool:
        return self == Level.LOW

    @property
    def double(self) -> i64:
        return self.value * 2

    @staticmethod
    def of(number: u8) -> Level:
        return Level.LOW if number < 9 else Level.HIGH

BASE = 5
Amount = u64

@struct
class Shape:
    """Something with a size."""

    LIMIT: ClassVar[u64] = 40
    SIDES = 4
    TWICE = SIDES * 2
    NAMES: ClassVar[Annotated[list[u16], Exactly(3)]] = [3, 1, 2]

    width: u64
    height: Amount = LIMIT

    @property
    def area(self) -> u64:
        return self.width * self.height

    def grown(self, by: u64 = TWICE) -> u64:
        return self.area + by + self.LIMIT

    @staticmethod
    def largest(a: u64, b: u64) -> u64:
        return a if a > b else b

    @classmethod
    def square(cls, side: u64) -> Self:
        return cls(side, side + cls.SIDES)

@struct
class Solid(Shape):
    LIMIT: ClassVar[u64] = 7

    depth: u64 = 2
    height: u64 = 9

    @property
    def area(self) -> u64:
        return super().area * self.depth

    def grown(self, by: u64 = 1) -> u64:
        return super().grown(by) + self.SIDES

@struct
class Cube(Solid):
    def grown(self, by: u64 = 2) -> u64:
        return super().grown(by) * 2 + self.area

class TooLarge(Exception):
    """The number is too large."""

class MuchTooLarge(TooLarge):
    pass

def number_of(color: Color) -> i64:
    match color:
        case Color.RED:
            return 10
        case Color.GREEN | Color.BLUE:
            return 20

def most(first: u64, *others: u64) -> u64:
    """The largest of its arguments."""
    best = first
    for other in others:
        best = max(best, other)
    return best

def weigh(*items: u64, base: u64 = 1, limit: u64) -> u64:
    return min(sum(items) + base + u64(len(items)), limit)

def scaled(value: u64, /, by: u64 = 3, *, plus: u64 = 0) -> u64:
    return value * by + plus

def largest_first(pair: Pair) -> i64:
    return -pair.b

def ends(pair: tuple[u64, u64]) -> u64:
    return pair[0] * 10 + pair[-1]

@contextmanager
def counted(state: Mut[State], by: u64 = 1) -> Iterator[u64]:
    """Counts up before, and down after."""
    before = state.count
    state.count += by
    yield before
    state.count -= 1
    state.small = 9

@contextmanager
def doubled(state: Mut[State]) -> Iterator[None]:
    yield
    state.count *= 2

@contextmanager
def shadowed(state: Mut[State]) -> Iterator[u64]:
    before = state.count
    def plus(before: u64) -> u64:
        n = before + 1
        return n
    n = plus(before * 2) + before
    yield n
    state.count += plus(n) + before

@struct
class Bag:
    size: u64

    def plus(self, *more: u64, times: u64 = 1) -> u64:
        return (self.size + sum(more)) * times

FEES: Annotated[dict[u8, u16], Max(3)] = {1: 30, 2: 500}
PRIMES: Annotated[set[u8], Max(4)] = {2, 3, 5, 7}

def add_vote(votes: Annotated[dict[u8, u16], Max(4)], key: u8, by: u16 = 1) -> None:
    votes[key] = votes.get(key, 0) + by

def winner(votes: Annotated[dict[u8, u16], Max(4)]) -> u8:
    best = max(votes.values())
    for key, count in votes.items():
        if count == best:
            return key
    return 0

def add_all(items: Annotated[list[u16], Max(5)], n: u8) -> None:
    if len(items) < 5:
        items.append(u16(n))
    items[0] = items[0] // 2

def take(box: Box) -> i64:
    return i64(box.items.pop()) if box.items else -1

def take_first(state: Mut[State]) -> i64:
    box = state.box
    return take(box) * 2 + take(box)

def raise_pair(pair: Pair, by: i64 = 1) -> None:
    pair.b += by

def raise_first(pairs: Annotated[list[Pair], Max(4)], by: i64 = 5) -> None:
    raise_pair(pairs[0], by)
    pairs[0].a = 3

def swap_items(a: Annotated[list[u16], Max(5)], b: Annotated[list[u16], Max(5)]) -> None:
    a[0], b[0] = b[0], a[0]

def take_last(items: Annotated[list[u16], Max(5)]) -> u16:
    return items.pop()

def extend_by(items: Annotated[list[u16], Max(5)]) -> None:
    items += [8]

@struct
class Counter:
    total: u64
    steps: Annotated[list[u64], Max(3)]

    def up(self, by: u64 = 1) -> None:
        self.total += by
        self.steps.append(by)

@contextmanager
def unchanged(state: Mut[State]) -> Iterator[None]:
    before = state.count
    try:
        yield
    finally:
        if state.count != before:
            raise TooLarge
'''

ALL_CASES = {
    "quoted types": "a, b = Rank(5), Rank.HIGH if z > 9 else Rank.LOW\nr = Rank.both(a, b if b.is_above(a) else None)\n"
                    "return i64(len(r)) * 10 + (1 if a.is_above(b) else 0)",
    "or None": "a = u64(z) if z > 9 else None\nb = None if x < 9 else x % 100\nc = a if a is not None else None\n"
               "return (i64(a) if a is not None else -1) + (i64(b) if b is not None else -7) + (3 if c == a else 0)",
    "None or an option": "a = u64(z) if z > 9 else None\nb = a if x > 0 else None\nreturn i64(b) if b is not None else -1",
    "list or None": "a = state.numbers[:] if z > 9 else None\nif a is not None:\n    a.append(4)\n"
                    "return i64(sum(a)) if a is not None else i64(len(state.numbers))",
    "item of a new list": "found = [Rank.LOW, Rank.LOW, Rank.MIDDLE, Rank.HIGH][z % 4]\nn = [3, u64(z), 5][z % 3]\n"
                          "return i64(found.value) + i64(n)",
    "last of a new list": "return i64([u64(z), 7][-1]) + i64([z, 7][z % 3])",
    "keep some of a dict": "votes: Annotated[dict[u8, Counter], Max(5)] = {n: Counter(u64(n), [1]) for n in range(u8(5))}\n"
                           "votes = {n: c for n, c in votes.items() if c.total % 2 == u64(z % 2)}\n"
                           "for n in votes:\n    votes[n].up(3)\n"
                           "return i64(sum(c.total for c in votes.values())) * 10 + i64(len(votes))",
    "other keys for the same values": "votes: Annotated[dict[u8, Counter], Max(5)] = {n: Counter(u64(n), [1]) for n in range(u8(5))}\n"
                                      "votes = {n // 2: c for n, c in votes.items() if n != z}\nvotes[1].up()\n"
                                      "return i64(votes[0].total + 10 * votes[1].total + 100 * votes[2].total)",
    "endless loop": "n: u64 = 0\nwhile True:\n    n += 1\n    if n > u64(z):\n        return i64(n)\n"
                    "    for i in range(5):\n        if i > 2:\n            break\n        n += i",
    "endless loop with a break": "n: u64 = 0\nwhile True:\n    n += 3\n    if n > u64(z):\n        break\nreturn i64(n)",
    "shorter text": "name = \"  ab \" if z > 5 else \"abc\"\nshort: Annotated[str, Max(3)] = name.strip()\n"
                    "again: Annotated[str, Max(3)] = name[:]\nreturn i64(len(short)) * 10 + i64(len(again))",
    "swap": "a = x\nb = u64(z)\na, b = b, a\nreturn i64(a % 1000) - i64(b)",
    "fibonacci": "a: u64 = 0\nb: u64 = 1\nfor _ in range(z % 20):\n    a, b = b, a + b\nreturn i64(a)",
    "swap items": "state.numbers = [5, u16(z), 9]\nn = state.numbers\ni = u64(z) % 4\n"
                  "state.numbers[0], state.numbers[i] = state.numbers[i], state.numbers[0]\nreturn 1",
    "index first": "state.numbers = [1, 2, 3]\ni: u64 = 0\ni, state.numbers[i] = 2, 50\nreturn i64(i)",
    "filter structs": "state.pairs = [Pair(1, 5), Pair(z, 6), Pair(3, y)]\n"
                      "state.pairs = [p for p in state.pairs if p.b != 6]\nstate.pairs[1].b = 77\n"
                      "state.pairs.append(Pair(9))\nreturn i64(sum(p.a for p in state.pairs))",
    "filter a local list": "pairs: Annotated[list[Pair], Max(4)] = [Pair(1, 5), Pair(z, 6)]\n"
                           "pairs = [p for p in pairs if p.a > 4]\npairs.append(Pair(2))\nreturn pairs[0].b",
    "comprehension that says its type": "large = [v * 2 for v in state.numbers if v > 1]\nlarge.append(1 if z == 3 else 2)\n"
                                        "return i64(sum(large))",
    "a list has the room of its source": "large = [v for v in state.numbers if v > 1]\nfor _ in range(z % 6):\n    large.append(7)\n"
                                         "return i64(len(large))",
    "comparison with one call": "a = 3 < state.bump(z) <= x % 90\nb = u64(z) < state.bump(1) != 7\n"
                                "return i64(state.count % 1000) * 4 + i64(a) * 2 + i64(b)",
    "chained": "state.count = c = x % 50\nd: i8 = 0\nstate.small = d = -3\nreturn i64(c) + i64(d)",
    "divmod": "q, r = divmod(y, i64(z) - 5)\nreturn q * 1000 + r",
    "return tuple": "low, high = least_and_most([4, u16(z), 90])\nreturn i64(low) * 1000 + i64(high)",
    "tuple index": "t = least_and_most([4, u16(z)])\nreturn i64(t[0]) - i64(t[1])",
    "tuple parts can change": "p, items = pair_and_list(z)\np.b += 3\nitems.append(4)\nstate.numbers = items\n"
                              "state.pair = p\nreturn p.b",
    "ignored part": "_, high = least_and_most([4, u16(z)])\nlow, _ = least_and_most([4, u16(z)])\nreturn i64(low) + i64(high)",
    "three of a list": "a, b, c = TABLE[:3]\nreturn i64(a) + i64(b) * 2 + i64(c)",
    "step": "t: i64 = 0\nfor i in range(1, z, 3):\n    t = t * 3 % 1000 + i64(i)\nreturn t",
    "step to the end": "t: i64 = 0\nfor i in range(u8(250), u8(255), 3):\n    t += i64(i)\nreturn t",
    "down": "t: i64 = 0\nfor i in range(z, -1, -1):\n    t = t * 3 % 1000 + i64(i)\nreturn t",
    "down to a limit": "t: i64 = 0\nfor i in range(z, 3, -2):\n    t = t * 3 % 1000 + i64(i)\nreturn t",
    "down signed": "t: i64 = 0\nfor i in range(y % 50, -4, -5):\n    t = t * 3 + i\nreturn t",
    "reversed range": "t: i64 = 0\nfor i in reversed(range(3, z)):\n    t = t * 3 % 1000 + i64(i)\nreturn t",
    "reversed list": "t: i64 = 0\nstate.numbers = [1, 2, u16(z)]\nfor v in reversed(state.numbers):\n"
                     "    t = t * 3 + i64(v)\nreturn t",
    "reversed list that shrinks": "t: i64 = 0\nstate.numbers = [1, 2, 3, 4]\nfor i, v in enumerate(reversed(state.numbers)):\n"
                                  "    t = t * 5 + i64(v) * i64(i)\n    if v == 4 and z > 9:\n        state.numbers.clear()\nreturn t",
    "enumerate start": "t: i64 = 0\nn = u64(z)\nfor i, v in enumerate(state.numbers, n):\n    n += 1\n    t += i64(i) * i64(v)\nreturn t",
    "zip": "t: i64 = 0\nfor a, b in zip(state.numbers, state.signed):\n    t = t * 7 + i64(a) - i64(b)\nreturn t",
    "zip and enumerate": "t: i64 = 0\nfor i, (p, a) in enumerate(zip(state.pairs, TABLE)):\n    t += i64(i) * p.b + i64(a)\nreturn t",
    "literal tuple": "t: i64 = 0\nfor v in (3, x % 7, 9):\n    t = t * 10 + i64(v)\nreturn t",
    "enum": "t: i64 = 0\nfor color in Color:\n    t = t * 100 + number_of(color)\nreturn t",
    "for else": "for v in state.numbers:\n    if v == u16(z):\n        break\nelse:\n    return -1\nreturn 1",
    "for else, inner break": "for v in state.numbers:\n    for w in state.numbers:\n        break\nelse:\n    return -1\nreturn 1",
    "for else, break in inner else": "for v in state.numbers:\n    for w in state.numbers:\n        pass\n    else:\n"
                                     "        break\nelse:\n    return -1\nreturn 1",
    "while else": "n: u8 = 0\nwhile n < 10:\n    if n == z:\n        break\n    n += 1\nelse:\n    return -5\nreturn i64(n)",
    "sum": "return i64(sum(state.numbers)) + sum(p.b for p in state.pairs if p.a != 1)",
    "sum of nothing": "state.numbers.clear()\nreturn i64(sum(state.numbers))",
    "sum of bools": "return i64(sum(v > 6 for v in state.numbers))",
    "sum of two loops": "return sum(i64(a) * i64(b) for a in state.numbers for b in state.signed if b != 0)",
    "min and max": "return i64(min(state.numbers)) * 1000 + i64(max(v % 100 for v in state.numbers))",
    "min of nothing": "state.numbers.clear()\nreturn i64(min(state.numbers))",
    "min default": "return min((p.b for p in state.pairs if p.a > 1), default=77)",
    "min of many": "return min(y, 5, i64(z), -2) + max(1, 2, i64(z))",
    "any stops": "return i64(any(100 // v > 3 for v in (20, u64(z), 1)))",
    "all stops": "return i64(all(100 // v > 3 for v in (20, u64(z), 1)))",
    "any of a list": "flags: Annotated[list[bool], Max(3)] = [False, z > 9]\nreturn i64(any(flags)) * 2 + i64(all(flags))",
    "count": "return i64(state.numbers.count(7)) + i64(state.numbers.count(u16(z)))",
    "comprehension": "state.numbers = [v * 2 for v in state.numbers if v != 9]\nreturn i64(len(state.numbers))",
    "comprehension with too many items": "state.numbers = [i for i in range(u16(z % 8))]\nreturn 1",
    "comprehension of structs": "state.pairs = [Pair(p.a, p.b + 1) for p in state.pairs]\nreturn 1",
    "comprehension with names of its own": "y2 = y % 5\nstate.signed = [i32(y) for y in (1, 2)]\nreturn y2 + y % 7",
    "sort": "state.numbers = [5, u16(z), 1, 65535, 5]\nstate.numbers.sort()\nstate.signed.sort(reverse=True)\nreturn 1",
    "sorted": "best = sorted(state.numbers, reverse=True)\nreturn i64(best[0]) - i64(best[-1])",
    "sorted with a filter": "state.numbers = sorted(v for v in TABLE if v != 7)\nreturn 1",
    "reverse": "state.numbers.reverse()\nstate.pairs.reverse()\nreturn i64(state.numbers[0])",
    "list +": "state.numbers = state.numbers[:2] + [u16(z)] + state.numbers[:1]\nreturn 1",
    "list + too long": "state.numbers = state.numbers + state.numbers\nreturn 1",
    "list + in a variable": "both = state.numbers + state.box.items\nreturn i64(len(both))",
    "repeated": "zeros: Annotated[list[u16], Exactly(4)] = [0] * 4\nzeros[1] = u16(z)\nstate.numbers = [1, 2] * 2\nreturn i64(sum(zeros))",
    "copy": "items = state.numbers.copy()\nitems.append(1)\nreturn i64(len(items)) * 10 + i64(len(state.numbers))",
    "compare with a literal": "return i64(state.numbers == [7, 5, 7])",
    "truth of lists": "t: i64 = 0\nif state.numbers:\n    t += 1\nif not state.box.items[2:]:\n    t += 2\n"
                      "if state.text and z > 3:\n    t += 4\nreturn t",
    "bool": "return i64(bool(state.numbers)) + 2 * i64(bool(z)) + i64(u8(z > 7))",
    "match numbers": "match z:\n    case 0:\n        return 1\n    case 1 | 2 | 3:\n        return 2\n"
                     "    case _ if z > 200:\n        return 3\n    case other:\n        return i64(other)",
    "match optional": "match state.maybe:\n    case None:\n        return -1\n    case 5:\n        return 5\n    case _:\n        return 6",
    "match text": 'match state.text:\n    case "4":\n        return 1\n    case "":\n        return 2\nreturn 3',
    "match bool": "match z > 9:\n    case True:\n        return 1\n    case False:\n        return 2",
    "match evaluates once": "match state.bump(1) % 3:\n    case 0:\n        return 1\n    case 1:\n        return 2\n    case 2:\n        return 3\nreturn 4",
    "enum numbers": "color = Color(z)\nreturn i64(color.value) + i64(Color.BLUE.value) * 10 + i64(color == Color.BLUE)",
    "defaults": "return i64(power(u64(z))) + i64(power(u64(z), 1)) + i64(power(base=2, exponent=3))",
    "struct methods": "order = Order(u64(z))\nif order.is_larger(BEST):\n    return i64(order.value(fee=3))\n"
                      "return i64(Order(price=1, color=Color.RED).size) + i64(order.color.value)",
    "constant None": "return 1 if NOTHING is None else 2",
    "constant length": "return i64(len(TABLE)) * 10 + i64(BEST.size)",
    "text": 'state.text = "a" + str(z) + "-" + str(z > 9)\nreturn i64("a1" in state.text) + 2 * i64(state.text.endswith("True"))',
    "text of a number": "state.text = str(y)\nreturn i64(state.text.startswith(\"-\"))",
    "text to bytes": 'data = state.text.encode() + b"xy"\nstate.text = data.decode() + data.hex()\n'
                     'return i64(len(data)) + i64(b"4x" in data) + i64(data.startswith(b"4"))',
    "not text": 'state.text = bytes([z]).decode()\nreturn 1',
    "to_bytes": 'little, big = x.to_bytes(8, "little"), x.to_bytes(9, "big")\n'
                "return i64(little[0]) * 1000 + i64(big[8]) - i64(big[1])",
    "to_bytes too small": 'return i64(x.to_bytes(1, "little")[0])',
    "assigned in both branches": "if z > 5:\n    rate: u64 = 3\nelif z > 3:\n    rate = 4\nelse:\n    return -1\n"
                                 "rate += 1\nreturn i64(rate)",
    "assigned in all cases": "match Color(z % 3):\n    case Color.RED:\n        name = \"red\"\n    case _:\n"
                             "        name = \"any\"\nstate.text = name\nreturn 1",
    "assigned deeper": "if z > 5:\n    if z > 100:\n        a = x\n    else:\n        a = x // 2\n    a //= 3\nelse:\n"
                       "    b = u64(z)\n    a = b\nreturn i64(a % 1000)",
    "a list assigned in both branches": "if z > 5:\n    items = state.box.items[:]\nelse:\n    items = state.numbers[:]\n"
                                        "items.append(9)\nreturn i64(items[-1]) + i64(len(items))",
    "ellipsis": "...\nreturn 1",
    "enum with gaps": "level = Level(10 if y > 0 else y)\nreturn i64(level == Level.HIGH) + level.value + Level.NEXT.value",
    "enum with gaps from u8": "return Level(z + 1).value",
    "enum methods": "level = Level.of(z)\nreturn level.double + i64(level.is_low()) + i64(Level.NEXT.is_low()) + Level.LOW.double",
    "match enum with gaps": "match Level.of(z):\n    case Level.LOW:\n        return 1\n    case Level.HIGH:\n        return 2\n"
                            "    case Level.NEXT:\n        return 3",
    "constants without a type": "a: u8 = BASE\nreturn i64(x % 100) * BASE + i64(z) + BASE + i64(a)",
    "class constants": "s = Shape(u64(z))\nreturn i64(Shape.LIMIT + s.LIMIT + s.height) + Shape.TWICE + i64(Shape.NAMES[1]) + s.SIDES",
    "loop over a class constant": "t: i64 = 0\nfor n in Shape.NAMES:\n    t = t * 10 + i64(n)\nreturn t",
    "property": "return i64(Shape(u64(z), 3).area) + i64(Shape(2).area)",
    "static methods": "s = Shape.square(u64(z))\nreturn i64(Shape.largest(s.width, 9)) + i64(s.largest(1, 2)) + i64(s.area)",
    "inheritance": "s = Solid(u64(z))\nreturn i64(s.area) * 1000 + i64(s.height + s.depth + s.LIMIT) + i64(s.grown())",
    "inheritance twice": "c = Cube(u64(z), 2, 3)\nreturn i64(c.grown()) + i64(c.grown(9)) + i64(c.area) + i64(Cube.TWICE)",
    "inherited class method": "s = Solid.square(u64(z))\nreturn i64(s.depth) * 100 + i64(s.area)",
    "method of a new value": "return i64(Shape.square(u64(z)).grown()) + i64(Solid.square(2).area)",
    "properties of accounts": "before = state.rest\nstate.bump(z)\nreturn i64(before) * 10 + i64(state.rest) + i64(state.limited(x))",
    "constants of accounts": "return i64(State.LIMIT + state.LIMIT * State.STEPS) + i64(State.limited(x)) + i64(state.STEPS)",
    "own exceptions": "if z > 100:\n    raise TooLarge\nif z > 50:\n    raise MuchTooLarge(\"far\")\nif z > 8:\n    raise TooLarge()\n"
                      "return 1",
    # lambdas
    "lambda": "double = lambda n: n * 2\nreturn i64(double(x % 100)) + double(y % 7) + i64(double(3))",
    "lambda uses what is around it": "k = x % 10\nadd = lambda n: n + k\na = add(1)\nk = 100\nreturn i64(a * 1000 + add(1))",
    "lambda with defaults": "f = lambda a, b=5: a * b\nreturn i64(f(u64(z))) + i64(f(u64(z), 2)) + i64(f(b=3, a=1))",
    "lambda with a type": "f: Callable[[u64, u64], u64] = lambda a, b: a // b\nreturn i64(f(100, u64(z)))",
    "lambda evaluates arguments once": "f = lambda n: n + n + n\nr = f(state.bump(1))\nreturn i64(r)",
    "lambda evaluates arguments always": "f = lambda n: u64(5)\nr = f(state.bump(3))\nreturn i64(r)",
    "lambda evaluates arguments in order": "f = lambda a, b: b * 1000 + a\nreturn i64(f(state.bump(3), state.count))",
    "lambda calls a lambda": "f = lambda n: n + 1\ng = lambda n: f(n) * f(n + 1)\nreturn i64(g(u64(z)))",
    "lambda with a comprehension": "f = lambda k: sum(n for n in state.numbers if n > k)\nreturn i64(f(5)) + i64(f(u16(z)))",
    "lambda changes an account": "state.count = 1\nf = lambda n: state.bump(n)\nf(4)\nf(z)\nreturn i64(state.count)",
    "lambda reads what its argument changes": "f = lambda n: n + state.count\nreturn i64(f(state.bump(1)))",
    "lambda with a name of its own": "f = lambda k: sum(k for k in state.numbers) + k\nk: u64 = 3\nreturn i64(f(u16(5))) + i64(f(u16(z)))",
    "lambda in a loop": "t: u64 = 0\nfor i in range(3):\n    f = lambda n: n * i\n    t += f(state.bump(1))\nreturn i64(t)",
    "lambda takes an account": "f = lambda s, by: s.bump(by) + s.count\nreturn i64(f(state, z))",
    "lambda fails in its argument": "f = lambda n: z\nreturn i64(f(state.count // u64(z)))",
    # nested functions
    "nested function": "def twice(n: u64) -> u64:\n    return n * 2\nreturn i64(twice(u64(z))) + i64(twice(4))",
    "nested function sees changes": "k: u64 = 1\ndef add(n: u64) -> u64:\n    return n + k\na = add(5)\nk = 100\n"
                                    "return i64(a * 1000 + add(5))",
    "nested function changes an account": "def up(by: u64) -> None:\n    state.count += by\nup(3)\nup(u64(z))\nreturn i64(state.count)",
    "nested functions call each other": "k = u64(z)\ndef a(n: u64) -> u64:\n    return n + k\ndef b(n: u64) -> u64:\n"
                                        "    return a(n) * a(1)\nreturn i64(b(7))",
    "nested in nested": "def outer(n: u64) -> u64:\n    m = n + 1\n    def inner(q: u64) -> u64:\n        return q * m + x % 5\n"
                        "    return inner(2) + inner(m)\nreturn i64(outer(u64(z)))",
    "nested function with a default and args": "def f(*n: u64, plus: u64 = 2) -> u64:\n    return sum(n) + plus\n"
                                              "return i64(f(1, 2) + f(u64(z), plus=1) + f())",
    # *args
    "args": "return i64(most(u64(z), 9, 40)) + i64(most(3)) + i64(most(1, u64(z)))",
    "args from a list": "items: Annotated[list[u64], Max(4)] = [u64(z), 50]\nitems.append(7)\n"
                        "return i64(most(2, *items)) + i64(weigh(*items, limit=9999))",
    "args and keywords": "return i64(weigh(1, 2, limit=100, base=u64(z))) + i64(weigh(limit=9)) + i64(scaled(4, plus=1) + scaled(1, 2))",
    "args of methods": "return i64(state.raised(1, 2, u64(z))) * 100 + i64(state.raised()) + i64(Bag(u64(z)).plus(1, 2, times=2))",
    "args are a list": "def f(*n: u64) -> u64:\n    m = [v + 1 for v in n if v > 2]\n    return sum(m) * 100 + u64(len(n)) + (n[-1] if len(n) > 1 else 0)\n"
                       "return i64(f(u64(z), 4, 5)) + i64(f())",
    # tuples
    "tuple variable": "pair = (u64(z), x % 9)\na, b = pair\nreturn i64(a * 10 + b + pair[0] + pair[-1]) + i64(len(pair))",
    "tuple with a type": "pair: tuple[u8, i64] = (z, 5)\nreturn i64(pair[0]) + pair[1]",
    "tuple parameter": "return i64(ends((u64(z), 4)))",
    "tuple from a function": "result = split(x)\nreturn i64(result[0] % 1000) + i64(result[1])",
    "compare tuples": "a = (u64(z), y > 0)\nb = (u64(5), True)\nreturn i64(a == b) + 2 * i64(a != b)",
    "list of tuples": "pairs: Annotated[list[tuple[u64, u8]], Max(3)] = [(1, 2)]\npairs.append((u64(z), 7))\nt: u64 = 0\n"
                      "for a, b in pairs:\n    t = t * 100 + a + u64(b)\nreturn i64(t)",
    "loop over a tuple": "t = (u64(z), u64(4), u64(5))\ns: u64 = 0\nfor n in t:\n    s = s * 10 + n\nreturn i64(s) + i64(u64(4) in t)",
    "new value for a tuple": "t = (u64(1), z)\nt = (u64(z), 3)\nreturn i64(t[0]) + i64(t[1])",
    "tuple keeps its value": "a = x % 7\nt = (a, z)\na += 1\nreturn i64(t[0] * 10 + a)",
    # :=
    "walrus": "if (n := x % 10) > 4:\n    return i64(n)\nreturn i64(n) + 100",
    "walrus in and": "if z > 3 and (n := x % 10) > 4:\n    return i64(n)\nreturn -1",
    "walrus in while": "t: u64 = 0\nwhile (n := state.bump(1)) < 5:\n    t += n\nreturn i64(t * 1000 + n)",
    "walrus evaluates once": "a = (b := state.bump(2)) + b\nreturn i64(a + b)",
    "walrus changes a variable": "n: u64 = 5\na = n + (n := u64(z)) + n\nreturn i64(a * 10 + n)",
    "walrus in a comprehension condition": "items = [n for n in state.numbers if n > 6]\nif (k := len(items)) > 2:\n    return i64(k)\n"
                                           "return -i64(k)",
    "walrus in a chain": "k: i64 = -1\nif i64(z) < 100 < y < (m := i64(state.bump(1))) + 1000:\n    k = 1\nreturn k",
    "in computed choices": "return i64(state.count in (state.bump(1), state.bump(z), u64(7) // u64(z)))",
    # with
    "with": "with counted(state) as before:\n    state.count *= 2\n    state.small = 1\nreturn i64(before) * 10000 + i64(state.count)",
    "with and return": "with counted(state, by=u64(z)):\n    if z > 5:\n        return i64(state.count)\n    state.count += 7\nreturn -1",
    "with in a loop": "for i in range(4):\n    with counted(state, by=3) as before:\n        if before % 2 == 0:\n            continue\n"
                      "        if i == 2:\n            break\n        state.count += 1\nreturn i64(state.count)",
    "loop in with": "with counted(state, 10):\n    for i in range(5):\n        if i == u64(z):\n            break\n"
                    "        state.count += 1\nreturn i64(state.count)",
    "with that fails": "with unchanged(state):\n    state.count += u64(z) // 100\nreturn 1",
    "two with": "with counted(state) as a, counted(state, 5) as b:\n    state.count += 1\nreturn i64(a * 1000 + b)",
    "with leaves in order": "for i in range(3):\n    with counted(state) as a, doubled(state):\n        with counted(state, 7):\n"
                            "            if i == 1:\n                break\n            if z == 7:\n                return i64(state.count)\n"
                            "return i64(state.count)",
    "with keeps names apart": "before: u64 = 3\nwith shadowed(state) as inner:\n    state.count += inner + before\nreturn i64(state.count) + i64(before)",
    "return in both branches of with": "with counted(state):\n    if z > 5:\n        return 1\n    else:\n        return i64(state.count)",
    # slices
    "step slice": "n = state.numbers[::2]\nreturn i64(n[0]) * 1000 + i64(sum(n)) + i64(len(n))",
    "reversed slice": "n = state.numbers[::-1]\nm = state.numbers[2:0:-1]\nstate.numbers = n\nreturn i64(len(m)) + i64(m[-1])",
    "negative bounds": "state.numbers.append(1)\na = state.numbers[-2:]\nb = state.numbers[:-1]\nc = state.numbers[-9:2]\n"
                       "return i64(sum(a)) * 1000 + i64(sum(b)) + i64(len(c)) + i64(len(state.numbers[-1:-3]))",
    "signed bounds": "i = y % 5 - 2\na = state.numbers[i:]\nb = state.numbers[:i]\nc = state.numbers[i::2]\nd = state.numbers[:i:-1]\n"
                     "return i64(len(a)) * 1000 + i64(len(b)) * 100 + i64(len(c)) * 10 + i64(len(d))",
    "slices of a constant list": "a = TABLE[1::2]\nb = TABLE[::-1]\nreturn i64(a[1]) * 10 + i64(b[0]) + i64(len(b)) + i64(TABLE[-2:][0])",
    "slice of structs": "p = deepcopy(state.pairs[1:])\np[0].b = 50\nreturn p[0].b * 100 + state.pairs[1].b",
    "slice assignment": "state.numbers[1:2] = [u16(z), 5, 6]\nreturn i64(len(state.numbers))",
    "slice assignment shrinks": "state.numbers[0:2] = [9]\nstate.numbers[5:9] = [4]\nreturn i64(state.numbers[-1])",
    "slice assignment with any bounds": "i = u64(z) % 5\nj = y % 4\nstate.numbers[i:j] = [8]\nreturn i64(len(state.numbers))",
    "slice assignment grows": "state.numbers[1:1] = [u16(n) for n in range(z % 3)]\nreturn i64(len(state.numbers))",
    "slice assignment of itself": "state.numbers[1:] = state.numbers\nreturn i64(len(state.numbers))",
    "slice of an exact list": "n: Annotated[list[u16], Exactly(4)] = [1, 2, 3, 4]\nn[1:3] = [u16(z), 9]\nreturn i64(sum(n)) * 10 + i64(n[2])",
    "delete a slice": "del state.numbers[1:]\nstate.numbers.append(3)\ndel state.numbers[:u64(z) % 3]\nreturn i64(len(state.numbers))",
    # star
    "star": "first, *rest = state.numbers\nreturn i64(first) * 100 + i64(sum(rest)) + i64(len(rest))",
    "star in the middle": "state.numbers = [u16(n) for n in range(z % 6)]\na, *b, c = state.numbers\nreturn i64(a) * 100 + i64(len(b)) * 10 + i64(c)",
    "star first": "*a, b = TABLE\nreturn i64(len(a)) + i64(b)",
    "star of a tuple": "a, *b = (u64(z), u64(5), u64(6))\nreturn i64(a + sum(b))",
    "unpack a list": "state.numbers = [u16(n) for n in range(z % 6)]\na, b = state.numbers\nreturn i64(a) * 10 + i64(b)",
    # key=
    "sort by key": "state.pairs = [Pair(1, 5), Pair(z, 6), Pair(3, y % 10), Pair(4, 5)]\nstate.pairs.sort(key=lambda p: p.b)\nreturn i64(state.pairs[0].a)",
    "sort by key in reverse": "state.pairs = [Pair(1, 5), Pair(z, 6), Pair(3, y % 10), Pair(4, 5)]\n"
                              "state.pairs.sort(key=lambda p: p.b, reverse=True)\nreturn i64(state.pairs[0].a)",
    "sorted by function": "p = sorted(deepcopy(state.pairs), key=largest_first)\nreturn i64(p[0].a) * 10 + i64(p[1].a)",
    "sorted numbers by key": "n = sorted(state.numbers, key=lambda v: v % 5)\nreturn i64(n[0]) * 10000 + i64(n[1]) * 100 + i64(n[2])",
    "max by key": "p = max(state.pairs, key=lambda p: p.b)\nq = min(state.pairs, key=lambda p: p.a)\nreturn i64(p.a) * 1000 + q.b",
    "max by key is the item": "p = max(state.pairs, key=lambda p: p.a)\nreturn i64(p.a) * 10 + p.b",
    "min by key of nothing": "state.pairs.clear()\nreturn min(state.pairs, key=lambda p: p.b).b",
    "max by key with a default": "best = max((n for n in state.numbers if n < 9), key=lambda n: n % 5, default=1)\nreturn i64(best)",
    # next, list, extend
    "next": "n = next(n for n in state.numbers if n > 7)\nreturn i64(n)",
    "next with a default": "return i64(next((n * 2 for n in state.numbers if n > 7), 5))",
    "next or None": "p = next((p for p in state.pairs if p.a == 5), None)\nif p is None:\n    return -1\nreturn p.b",
    "list of a range": "n = list(range(4))\nm = list(state.numbers)\nm.append(1)\nreturn i64(sum(n)) + i64(len(m)) * 100 + i64(len(state.numbers))",
    "extend with a comprehension": "state.numbers.clear()\nstate.numbers.extend(u16(n) for n in range(z % 7))\n"
                                   "state.signed += [i32(n) for n in range(2)]\nreturn i64(sum(state.numbers))",
    # modules
    "import a module": "return i64(math.isqrt(x)) % 1000",
    # text
    "length of text": 'state.text = "né€𝄞" + str(z)\nreturn i64(len(state.text)) * 10 + i64(len("né"))',
    "characters": 'state.text = "né€𝄞" + str(z)\n'
                  "state.text = state.text[1] + state.text[-1] + state.text[3] + state.text[u64(z) % 5]\nreturn 1",
    "character out of range": "return i64(len(str(z)[u64(y > 0) + 1]))",
    "text slices": 'text = "né€𝄞-" + str(x)\ni = y % 7 - 3\n'
                   'state.text = f"{text[1:3]}|{text[-2:]}|{text[:-1]}|{text[i:]}|{text[:i]}"\nreturn i64(len(text[i:3]))',
    "text slices with a step": 'text = "né€𝄞-" + str(x)\nstate.text = text[::-1] + text[1::2]\ni = y % 7 - 3\n'
                               "return i64(len(text[i::-2])) * 10 + i64(len(text[:i:3]))",
    "loop over text": 'state.text = ""\nt: i64 = 0\nfor i, c in enumerate("aé" + str(x)):\n    if c in "02468":\n        continue\n'
                      '    if i > 9:\n        break\n    state.text += c + "."\n    t += i64(i)\nreturn t',
    "loop over changing text": 'state.text = "ab" + str(z)\nfor c in state.text:\n    state.text += c\nfor c in reversed(state.text):\n'
                               "    state.text += c\nreturn 1",
    "comprehensions over text": 'digits = [c for c in str(x) if c > "4"]\nstate.text = "+".join(digits[:9])\n'
                                'return i64(sum(1 for c in str(x) if c == "5")) + i64(len(digits))',
    "upper and lower": 'state.text = "Straße é ÀB" + str(z > 5)\nstate.text = state.text.upper() + state.text.lower()\n'
                       "return i64(state.text.upper() == state.text)",
    "lower fails": 'state.text = ("Ab" if z != 5 else "ab").lower()\nreturn i64(len(str(z).lower()))',
    "strip": 'text = "  \\t" + str(z) + " x\\n "\nstate.text = f"[{text.strip()}|{text.lstrip()}|{text.rstrip()}]"\n'
             "return i64(len(text.strip()))",
    "strip characters": 'text = str(x)\nstate.text = f"{text.strip(\'135\')}|{text.lstrip(\'13\')}|{text.rstrip(\'05é\')}"\nreturn 1',
    "remove prefix": 'state.text = str(x).removeprefix("1") + "|" + str(x).removesuffix("0")\nreturn i64(len(state.text))',
    "replace": 'state.text = str(x).replace("5", "é") + str(z).replace("0", "") + "ab".replace("", "-") + "aaa".replace("aa", "b")\n'
               "return 1",
    "count and find": 'text = "é" + str(x) + "a"\n'
                      'return i64(text.count("5")) * 1000 + text.find("a") * 10 + text.find("77") + i64(text.count(""))',
    "index of text": 'return i64(("é" + str(z)).index("5"))',
    "split and unpack": 'a, b = str(z).split("5")\nstate.text = b + "|" + a\nreturn i64(len(a))',
    "split": 'parts: Annotated[list[Annotated[str, Max(9)]], Max(5)] = ("a," + str(z) + ",,b").split(",")\n'
             'state.text = "-".join(parts)\nreturn i64(len(parts)) * 10 + i64(len(parts[1]))',
    "split at most": 'text = str(z) + ":5:" + str(z)\nkey, value = text.split(":", 1)\nstate.text = value + key\n'
                     'return i64(len(str(z).split("0", 0)))',
    "split words": 'a, b, c = f" {z}  ab\\tc ".split()\nstate.text = c + a + b\nreturn 1',
    "loop over parts": 't: i64 = 0\nfor part in str(z).split("5"):\n    t = t * 10 + i64(len(part)) + 1\nreturn t',
    "join": 'state.text = ", ".join(str(n) for n in state.numbers)\n'
            'state.text += "/".join(["a", str(z)]) + "-".join("xyz")\nreturn 1',
    "comprehension over parts": 'sizes = [len(part.strip()) for part in f"{z}, a".split(",")]\nreturn i64(sum(sizes))',
    "format numbers": 'state.text = f"{x:>25}{y:<+22}{z:^7}|"\nreturn 1',
    "format numbers with zeros": 'state.text = f"{y:022}|{z:05}|{z:<05}|{x:3}"\nreturn 1',
    "format numbers with separators": 'state.text = f"{x:,}|{y:_}"\nreturn 1',
    "format separators and zeros": 'state.text = f"{z:08,}|{i64(z):+09,}|{x % 100000:012,}|{z:09_b}"\nreturn 1',
    "format bases": 'state.text = f"{z:x}|{z:#X}|{z:b}|{z:#010b}|{z:o}|{y % 300 - 150:#x}"\nreturn 1',
    "format separators in bases": 'state.text = f"{x:_x}|{z:#_b}|{z:#020_b}"\nreturn 1',
    "format smallest number": 'n = i64(-9223372036854775808) if z > 5 else y\nstate.text = f"{n:,}|{n:x}"\nreturn 1',
    "format fills": 'state.text = f"{z:*>6}{z:é^7}{y % 9 - 4:0=5}{y % 9 - 4: }{z:x=+6}"\nreturn 1',
    "format text": 'text = "é" + str(z)\n'
                   'state.text = f"{text:>6}|{text:<5}|{text:*^7}|{text:.2}|{text:05}|{text:>4.1}|{text:s}"\nreturn 1',
    "format constants": 'state.text = f"{255:#x}{7:03}{z:{2 + 3}}"\nreturn 1',
    "format in print": 'print(f"{z:>5}")\nreturn 1',
    "repeat text": 'state.text = "-" * 5 + 2 * str(z) + "x" * 0\nreturn 1',
    "ord and chr": 'state.text = chr(ord(str(z)[0]) + 1) + chr(u64(z) + 900)\nreturn i64(ord("€")) + i64(ord(str(z)))',
    "conversions": 'state.text = f"{z!s}|{z!r}|{z=}"\nreturn 1',
    "text methods in a chain": 'state.text = str(x).replace("4", " ").strip().upper()[:5].lower()\nreturn 1',
    "digits": 'text = str(z) + ("" if y > 0 else "a")\n'
              'return i64(all("0" <= c <= "9" for c in text)) + 2 * i64(any(c == "5" for c in text))',
    "parse a number": 't: u64 = 0\nfor c in str(z):\n    t = t * 10 + ord(c) - ord("0")\nreturn i64(t)',
    "best character": 'best: Annotated[str, Max(4)] = "0"\nfor c in str(x):\n    if c > best:\n        best = c\nreturn i64(ord(best))',
    "text in lists": 'names: Annotated[list[Annotated[str, Max(8)]], Max(4)] = ["b", str(z), "é"]\nnames.sort()\n'
                     'names.sort(key=lambda n: len(n))\nstate.text = "".join(names)\nreturn i64(len(names[0]))',
    # functions that change what they get
    "change a list of the caller": "add_all(state.numbers, z)\nadd_all(state.box.items, 3)\nitems = state.numbers[:]\nadd_all(items, 1)\n"
                                   "return i64(sum(items)) * 100 + i64(len(state.numbers))",
    "change a struct of the caller": "p = Pair(z, 5)\nraise_pair(p, 3)\nraise_pair(p)\nraise_pair(state.pair, y % 9)\nraise_pair(state.box.pair)\nreturn p.b",
    "change an item": "raise_pair(state.pairs[1], 4)\nraise_pair(state.pairs[-1])\nraise_pair(state.pairs[u64(z) % 3])\nreturn state.pairs[1].b",
    "change through two functions": "raise_first(state.pairs, 2)\nlocal = deepcopy(state.pairs)\nraise_first(local)\nreturn local[0].b * 100 + state.pairs[0].b",
    "change two fields": "swap_items(state.numbers, state.box.items)\na: Annotated[list[u16], Max(5)] = [state.numbers[0], 9]\nb = state.box.items[:]\nswap_items(a, b)\nreturn i64(a[0]) * 10 + i64(b[0])",
    "changed argument after an index with a call": "raise_pair(state.pairs[state.bump(1) % 2], i64(state.bump(1)) % 7)\nreturn i64(state.count)",
    "a function that takes and returns": "n = take_last(state.numbers) + take_last(state.numbers)\nreturn i64(n) * 10 + i64(len(state.numbers))",
    "method that changes a struct": "c = Counter(u64(z), [])\nc.up()\nc.up(5)\nc.up(by=c.total)\nreturn i64(c.total) * 10 + i64(len(c.steps))",
    "add in place": "extend_by(state.numbers)\nreturn i64(len(state.numbers))",
    "nested function changes a list": "items = state.numbers[:]\ndef push(n: u16) -> None:\n    items.append(n)\npush(4)\nif z > 5:\n    push(u16(z))\n"
                                      "return i64(sum(items)) * 10 + i64(len(items))",
    "lambda changes a list": "last = lambda items: items.pop()\na = last(state.numbers)\nb = last(state.numbers)\nreturn i64(a) * 1000 + i64(b)",
    "change a new list": "return i64(take_last([1, u16(z)]))",
    "loop with a function that changes": "for i in range(len(state.pairs)):\n    raise_pair(state.pairs[i], i64(i))\nreturn state.pairs[1].b",
    "change a list to its end": "for i in range(z % 7):\n    add_all(state.numbers, u8(i))\nreturn 1",
    "change an optional list": "def push(items: Annotated[list[u16], Max(5)] | None) -> None:\n    if items is not None:\n        items.append(3)\n"
                               "        items.sort(reverse=True)\nitems: Annotated[list[u16], Max(5)] | None = [1, 2]\npush(items)\npush(None)\n"
                               "if items is None:\n    return 0\nreturn i64(items[0]) * 10 + i64(len(items))",
    "loop over an optional list": "m: Annotated[list[u16], Max(5)] | None = state.numbers[:] if z > 3 else None\nif m is None:\n    return -1\n"
                                  "t: u16 = 0\nfor a in m:\n    t += a % 9\n    if len(m) < 4:\n        m.append(a // 2)\n"
                                  "m += [7]\ndel m[0]\nm[0] = 1\nif 7 in m:\n    t += u16(m.index(7) + m.count(7))\n"
                                  "return i64(t + sum(m) + max(m)) + i64(len(sorted(m)) + len([a for a in m]))",
    "optional text and number": "t: Annotated[str, Max(8)] | None = 'ab' if z > 3 else None\nn: u64 | None = u64(z) if z > 5 else None\n"
                                "if t is None:\n    return -1\nk = len(t.upper()) + t.count('a')\nfor c in t:\n    k += 1 if c in t else 3\n"
                                "if n is None:\n    return i64(k)\nn += k\nn *= 2\nreturn i64(n)",
    "unpack an optional list": "m: Annotated[list[u16], Max(5)] | None = [1, u16(z)]\nif m is None:\n    return 0\na, b = m\nc, *d = m\nreturn i64(a + b * 10 + c) + i64(len(d))",
    "loop over a changed argument": "def halve(items: Annotated[list[u16], Max(5)]) -> None:\n    for i, item in enumerate(items):\n        items[i] = item // 2\n"
                                    "halve(state.numbers)\nreturn i64(sum(state.numbers))",
    "change items of two lists": "def swap(a: Pair, b: Pair) -> None:\n    a.b, b.b = b.b, a.b\nswap(state.pairs[z % 2], state.box.pair)\nreturn state.box.pair.b",
    "clear a list": "def reset(items: Annotated[list[u16], Max(5)]) -> None:\n    del items[:]\n    items += [1, 2]\n    items[0] = 7\n    items.sort(reverse=True)\nreset(state.numbers)\nreturn i64(state.numbers[0])",
    # dicts and sets
    "dict entry": "state.votes[z] = 4\nstate.votes[3] = u16(z)\ndel state.votes[2]\nstate.votes[z] += 1\nreturn i64(state.votes[z]) + i64(len(state.votes))",
    "dict without the key": "return i64(state.votes[5])",
    "dict entry that its new value removes": "state.votes[2] ^= state.votes.pop(2) + 1\nstate.votes[z] = state.votes.pop(z, 4) + 1\nreturn i64(state.votes[2])",
    "dict get": "a = state.votes.get(5)\nb = state.votes.get(z, 9)\nc = state.votes.get(200)\nif a is None:\n    return i64(b)\nreturn i64(a) + (i64(1) if c is None else 2)",
    "dict count": "for n in state.numbers:\n    state.votes[u8(n % 7)] = state.votes.get(u8(n % 7), 0) + 1\nreturn i64(state.votes[0])",
    "dict loops": "t = 0 * y\nfor k in state.votes:\n    t = t * 10 + i64(k)\nfor v in state.votes.values():\n    t = t * 3 + i64(v)\n"
                  "for k, v in state.votes.items():\n    t += i64(k) * i64(v)\nfor i, (k, v) in enumerate(state.votes.items()):\n    t += i64(i) * i64(k)\n"
                  "for pair in state.votes.items():\n    t += i64(pair[0]) - i64(pair[1])\nfor i, k in enumerate(state.votes, 1):\n    t += i64(i) * i64(k)\n"
                  "for k in state.votes.keys():\n    state.votes[k] = 1\nreturn t",
    "dict that grows in a loop": "for k in state.votes:\n    state.votes[k + 1] = 2\nreturn 1",
    "dict that shrinks in a loop": "for k in state.votes:\n    if k == 2:\n        del state.votes[k]\nreturn 1",
    "dict that shrinks before break": "for k in state.votes:\n    if k == 2:\n        del state.votes[k]\n        break\nreturn 1",
    "dict loop over a copy": "for k in list(state.votes):\n    if k > 1:\n        del state.votes[k]\nreturn i64(len(state.votes))",
    "dict literal": "d: Annotated[dict[u64, bool], Max(4)] = {x // 2: True, 3: z > 5, 3: False}\nreturn i64(len(d)) * 10 + (i64(1) if d[3] else 0) + (i64(5) if d.get(x) else 0)",
    "dict comprehension": "d = {u8(n % 5): n for n in state.numbers if n != 8}\nstate.votes = {k: v // 2 for k, v in d.items()}\nstate.votes = {k: v for k, v in state.votes.items() if v > 3}\n"
                          "e: Annotated[dict[u8, u8], Max(3)] = {i: i * 2 for i in range(z % 4)}\nreturn i64(len(d)) + i64(len(e)) * 10",
    "dict pop": "a = state.votes.pop(2)\nb = state.votes.pop(99, 7)\nc = state.votes.pop(98, None)\nd = state.votes.pop(z)\nstate.votes.pop(z, 0)\n"
                "return i64(a) * 100 + i64(b) * 10 + (i64(0) if c is None else i64(c)) + i64(d)",
    "dict popitem": "k, v = state.votes.popitem()\nif z > 5:\n    state.votes.popitem()\nreturn i64(k) * 100 + i64(v)",
    "dict popitem of nothing": "state.votes.clear()\nk, v = state.votes.popitem()\nreturn i64(k)",
    "dict setdefault": "a = state.votes.setdefault(5, u16(z))\nstate.votes.setdefault(2, 1)\nstate.groups.setdefault(3, []).append(5)\nstate.groups.setdefault(3, []).append(6)\n"
                       "return i64(a) + i64(state.groups[3][1])",
    "dict update": "state.votes.update({3: 1, 2: 8})\nother: Annotated[dict[u8, u16], Max(2)] = {z: 5}\nstate.votes.update(other)\nstate.votes |= {2: 9}\n"
                   "both = state.votes | other\nmore = {**other, 200: 1}\nmore[1] = 1\nreturn i64(len(both)) * 10 + i64(both[z]) + i64(len(more))"
                   .replace("more = {**", "more: Annotated[dict[u8, u16], Max(6)] = {**"),
    "dict is full": "for i in range(z % 9):\n    state.votes[100 + u8(i)] = 1\nreturn i64(len(state.votes))",
    "dict of lists": "state.groups[7].append(3)\nstate.groups[7][0] += 5\nif z in state.groups and len(state.groups[u16(z)]) == 0:\n    state.groups[u16(z)] = [4, 5]\n"
                     "t = 0 * y\nfor k, items in state.groups.items():\n    t += i64(k) * i64(sum(items))\nfor items in state.groups.values():\n    t += i64(len(items))\n"
                     "add_all(state.groups[7], 0)\nreturn t".replace("add_all(state.groups[7], 0)", "state.groups[7].sort()").replace("z in state", "u16(z) in state"),
    "dict get of a list": "a = state.groups.get(7)\nb = state.groups.get(8, [9])\nc = state.groups.pop(7)\nd = state.groups.pop(7, None)\nif a is None or d is not None:\n    return -1\n"
                          "return i64(len(b) + len(c)) + i64(b[0])",
    "dict in functions": "add_vote(state.votes, z)\nadd_vote(state.votes, 9, 2)\nlocal = state.votes.copy()\nadd_vote(local, 9)\nreturn i64(winner(state.votes)) * 1000 + i64(local[9])",
    "dict totals": "return i64(sum(state.votes.values())) + i64(max(state.votes)) * 10 + i64(min(state.votes.values())) + i64(max(state.votes, key=lambda k: state.votes[k])) + i64(len(state.votes.keys()))",
    "dict sorted": "a = sorted(state.votes)\nb = sorted(state.votes, key=lambda k: state.votes[k], reverse=True)\nc = list(state.votes.values())\nd = sorted(state.votes.values())\n"
                   "e = [k for k, v in state.votes.items() if v < 5]\nreturn i64(a[0]) + i64(b[0]) * 7 + i64(c[0]) * 13 + i64(d[0]) * 17 + i64(len(e))",
    "dict any and all": "a = any(v > 4 for v in state.votes.values())\nb = all(k < 50 for k in state.votes)\nc = 5 in state.votes.values()\nd = z in state.votes.keys()\n"
                        "return (i64(1) if a else 0) + (i64(2) if b else 0) + (i64(4) if c else 0) + (i64(8) if d else 0) + (i64(16) if state.votes else 0) + (i64(32) if 77 not in state.votes else 0)",
    "dict equality": "a: Annotated[dict[u8, u16], Max(3)] = {2: 5}\na[z] = 3\nr: i64 = 1 if a == state.votes else 2\na[z] = 9\nreturn r * 10 + (i64(1) if state.votes != a else 0) + (i64(5) if state.votes == {z: 3, 2: 5} else 0)",
    "dict with text and tuples": "d: Annotated[dict[Annotated[str, Max(8)], u64], Max(3)] = {'a': 1, f'{z}': 2}\nd['a'] += 1\n"
                                 "e: Annotated[dict[tuple[u8, bool], u64], Max(3)] = {(z, True): x // 2}\ne[(1, False)] = 5\nreturn i64(d['a'] + d.get('5', 7)) + i64(len(e)) + i64(e[(z, True)] % 9)",
    "dict of structs": "d: Annotated[dict[Color, Pair], Max(3)] = {Color.RED: Pair(z, 1)}\nd[Color.BLUE] = Pair(2)\nd[Color.RED].b += 5\nfor k in d:\n    d[k].b *= 2\nraise_pair(d[Color.BLUE], 3)\n"
                       "return sum(p.b for p in d.values()) + d[Color.RED].b * 100",
    "dict from pairs": "d = dict(zip(state.numbers, state.signed))\ne = dict(d)\ne[1] = 5\nf = {n: i for i, n in enumerate(state.numbers)}\nreturn i64(len(d)) * 100 + i64(len(e)) * 10 + i64(f[7])",
    "dict delete without the key": "del state.votes[77]\nreturn 1",
    "constant dict": "return i64(FEES[1]) + i64(FEES.get(z, 77)) + sum(i64(v) for v in FEES.values()) + (i64(1) if z in PRIMES else 0) + i64(len(PRIMES))",
    "default is evaluated": "a = state.votes.get(z, u16(state.bump(1) % 9))\nb = state.votes.pop(z, u16(state.bump(1) % 9))\nreturn i64(a) + i64(b) + i64(state.count)",
    "key evaluated once": "state.votes[2] = 1\nstate.votes[u8(state.bump(1) % 2) + 2] = 5\nstate.votes[2] += u16(state.bump(2) % 7)\nstate.votes[u8(2 + 0 * state.bump(1))] += 1\nreturn i64(state.count)",
    "set changes": "state.tags.add(5)\nstate.tags.add(4)\nstate.tags.discard(77)\nstate.tags.discard(9)\nif 4 in state.tags:\n    state.tags.remove(4)\nreturn i64(len(state.tags))",
    "set without the item": "state.tags.remove(77)\nreturn 1",
    "set is full": "for i in range(z % 9):\n    state.tags.add(100 + u16(i))\nreturn i64(len(state.tags))",
    "set operators": "a: Annotated[set[u16], Max(4)] = {1, 4, u16(z)}\nb = state.tags | a\nc = state.tags & a\nd = state.tags - a\ne = a ^ {4, 6}\n"
                     "return i64(len(b)) * 1000 + i64(sum(c)) + i64(sum(d)) * 3 + i64(sum(e)) + i64(len(b | {500, 501, 502}))",
    "set in place": "state.tags |= {1, 4}\nstate.tags &= {1, 4, 5, u16(z)}\nstate.tags -= {5}\nstate.tags ^= {1, 8}\nstate.tags |= state.tags\nreturn i64(sum(state.tags))",
    "set methods": "a = state.tags.union({3})\nb = state.tags.intersection({9, 3})\nstate.tags.update([3, u16(z), 4])\nc = state.tags.difference(b)\nd = a.symmetric_difference({3})\n"
                   "state.tags.difference_update({3})\nstate.tags.intersection_update({4, 9})\nreturn i64(sum(a)) + i64(sum(b)) * 3 + i64(sum(c)) * 5 + i64(sum(d)) * 7",
    "set comparisons": "a: Annotated[set[u16], Max(3)] = {4, 9}\nr: i64 = 1 if a <= state.tags else 0\nr += 2 if a < state.tags else 0\nr += 4 if state.tags >= {4} else 0\nr += 8 if a > {4, 9} else 0\n"
                       "r += 16 if a == {9, 4} else 0\nr += 32 if a.issubset(state.tags) else 0\nr += 64 if a.isdisjoint({1, u16(z)}) else 0\nr += 128 if state.tags.issuperset(a) else 0\nreturn r",
    "set comprehension": "a = {n % 3 for n in state.numbers}\nb = set(state.numbers)\nc = set(n // 2 for n in state.numbers)\nd: Annotated[set[u64], Max(4)] = set()\nd.add(x // 3)\n"
                         "e = [n for n in a if n > 0]\nreturn i64(len(a)) + i64(len(b)) * 10 + i64(sum(c)) * 100 + i64(len(e)) + i64(len(d))",
    "set loop": "t = 0 * y\nfor tag in state.tags:\n    t += i64(tag)\nif state.tags and u16(z) in state.tags:\n    t += i64(max(state.tags)) + i64(sorted(state.tags)[0])\nreturn t",
    "set that changes in a loop": "for tag in state.tags:\n    state.tags.discard(tag)\nreturn 1",
    "set pop": "n = i64(len(state.tags))\none: Annotated[set[u8], Max(2)] = {z}\nreturn i64(one.pop()) + n + i64(len(one))",
    "in a set of values": "return (i64(1) if z in {1, 2, 5} else 0) + (i64(2) if z not in {7, 9} else 0)",
    "dict: join": "d: Annotated[dict[Annotated[str, Max(4)], u8], Max(3)] = {'a': 1, 'b': 2}\nt = ','.join(d)\nreturn i64(len(t))",
    "dict: enumerate sorted": 't = 0 * y\nfor i, k in enumerate(sorted(state.votes)):\n    t += i64(i) * i64(k)\nreturn t',
    "dict: zip dict": 't: u64 = 0\nfor k, n in zip(state.votes, state.numbers):\n    t += u64(k) + u64(n)\nfor v, k in zip(state.votes.values(), state.votes):\n    t += u64(v) * u64(k)\nreturn i64(t)',
    "dict: sorted items key": 'a = sorted(state.votes.items(), key=lambda p: p[1], reverse=True)\nreturn i64(a[0][0])',
    "dict: max items key": 'k, v = max(state.votes.items(), key=lambda p: p[1])\nreturn i64(k) + i64(v)',
    "dict: sum gen": 'return i64(sum(k * 2 for k in state.votes)) + i64(sum(v for k, v in state.votes.items() if k > 1))',
    "dict: nested loops": 't = 0 * y\nfor a in state.votes:\n    for b in state.votes:\n        t += i64(a) * i64(b)\nreturn t',
    "dict: nested loops change": 'for a in state.votes:\n    for b in state.tags:\n        state.votes[a] += b\nreturn i64(state.votes[2])',
    "dict: walrus": 'if (v := state.votes.get(2)) is not None:\n    return i64(v)\nreturn -1',
    "dict: ternary": 'e: Annotated[dict[u8, u16], Max(4)] = {1: 2}\nd = state.votes.copy() if z > 3 else e.copy()\nreturn i64(len(d))',
    "dict: continue": 't = 0 * y\nfor k, v in state.votes.items():\n    if k == 2:\n        continue\n    t += i64(v)\nelse:\n    t += 100\nreturn t',
    "dict: while pop": 't = 0 * y\nwhile state.votes:\n    k, v = state.votes.popitem()\n    t = t * 10 + i64(v % 10)\nreturn t',
    "dict: set of tuples": 's: Annotated[set[tuple[u8, u8]], Max(4)] = {(z, 1), (1, z)}\nreturn i64(len(s)) + (i64(1) if (z, 1) in s else 0)',
    "dict: list of dicts": 'l: Annotated[list[Annotated[dict[u8, u8], Max(2)]], Max(2)] = [{1: z}]\nl.append({2: 3})\nl[0][5] = 1\nreturn i64(l[0][1]) + i64(len(l[0])) + i64(l[1][2])',
    "dict: tuple with dict": 'p = (state.votes.copy(), z)\nreturn i64(len(p[0]))',
    "dict: optional dict": 'd: Annotated[dict[u8, u8], Max(2)] | None = None\nif z > 3:\n    d = {1: z}\nif d is not None and 1 in d:\n    return i64(d[1])\nreturn 0',
    "dict: nested dict": 'd: Annotated[dict[u8, Annotated[dict[u8, u8], Max(2)]], Max(2)] = {1: {2: 3}}\nd[1][z] = 4\nd[1][2] += 1\ndel d[1][z]\nd.setdefault(4, {})[7] = z\nd.setdefault(4, {})[7] += 1\nreturn i64(d[1].get(2, 0)) + i64(d[4][7])',
    "dict: dict of sets": 'd: Annotated[dict[u8, Annotated[set[u8], Max(3)]], Max(3)] = {}\nd.setdefault(z, set()).add(4)\nd.setdefault(z, set()).add(5)\nd[z] |= {4, 6}\nreturn i64(sum(d[z]))',
    "dict: assert len": "assert len(state.votes) < 5, 'x'\nreturn i64(len(set(state.votes.values())))",
    "dict: unpack": 'a, b = sorted(state.votes)\nreturn i64(a) + i64(b)',
    "dict: list(set)": 'l = list(state.tags)\nl.sort()\nreturn i64(l[0])',
    "dict: len comp": 'return i64(len({k for k in state.votes if k > 1}))',
    "dict: in tuple values": 'return i64(1) if (2, 5) in state.votes.items() else 2',
    "dict: dict isnot": 'return i64(1) if not state.votes else 2',
    "dict: reversed": 't = 0 * y\nfor k in reversed(list(state.votes)):\n    t = t * 10 + i64(k)\nreturn t',
    "dict: next": 'return i64(next(k for k, v in state.votes.items() if v == 5))',
    "dict: min default": 'return i64(min(state.votes.values(), default=3))',
    "dict: any gen over set": 'return i64(1) if any(t > 5 for t in state.tags) else 0',
    "dict: swap": 'state.votes[2], state.votes[z] = state.votes[z], state.votes[2]\nreturn i64(state.votes[2])',
    "dict: chained": 'state.votes[3] = state.votes[4] = 8\nreturn i64(state.votes[3])',
    "dict: slice": 'l = list(state.votes)[:1]\nreturn i64(l[0])',
    "dict: match": 'match state.votes.get(z):\n    case None:\n        return 1\n    case 3:\n        return 2\n    case _:\n        return 3',
    "dict: own key loop": 'for k, v in state.votes.items():\n    state.votes[k] = v + u16(k)\nreturn i64(sum(state.votes.values()))',
    # changing something by another name, and more ordinary Python
    "item": "p = state.pairs[0]\np.a = 9\n"
            "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7",
    "item read": "p = state.pairs[-1]\np.a += 9\nreturn i64(p.a) * 1000 + i64(state.pairs[-1].a)",
    "loop": "for p in state.pairs:\n    p.a += 1\n"
            "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7",
    "loop enum": "for i, p in enumerate(state.pairs):\n    p.a = u8(i)\n    i = 0\n    p.b = 3\n"
                 "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7",
    "loop var index": "i: u64 = 0\np = state.pairs[i]\ni = 1\np.a = 77\n"
                      "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7",
    "pop after": "p = state.pairs[1]\np.a = 5\nstate.pairs.pop(0)\n"
                 "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7 + i64(p.a)",
    "replaced after": "p = state.pairs[0]\np.a = 5\nstate.pairs[z % 2] = Pair(1, 1)\n"
                      "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7 + i64(p.a)",
    "two names no read": "p = state.pairs[0]\nq = state.pairs[1]\np.a = 5\nq.a = 6\n"
                         "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7",
    "alias chain": "p = state.pairs[0]\nq = p\nq.a = 5\nreturn i64(p.a) + i64(state.pairs[0].a) * 10",
    "loop nested": "t = 0 * y\nfor p in state.pairs:\n    for q in state.pairs:\n        q.a += 1\n    t += 1\n"
                   "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7 + t",
    "rebind in body": "p = state.pairs[0]\np.a = 1\np = state.pairs[1]\n"
                      "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7 + i64(p.b)",
    "defined in loop": "for i in range(2):\n    p = state.pairs[i]\n    p.b = i64(i + 3)\n"
                       "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7",
    "while": "i: u64 = 0\nwhile i < len(state.pairs):\n    p = state.pairs[i]\n    i += 1\n"
             "    p.a = u8(i)\n"
             "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7",
    "box part": "q = state.box.pair\nq.a = 6\nreturn i64(state.box.pair.a)",
    "box list": "n = state.box.items\nn.append(4)\nreturn i64(sum(state.box.items)) + i64(len(n))",
    "box list loop": "n = state.box.items\nfor i in range(2):\n    n.append(u16(i))\nn.sort()\n"
                     "return i64(sum(state.box.items)) + i64(n[0])",
    "box pop": "n = state.box.items\nn.append(4)\nk = n.pop()\nreturn i64(k) + i64(len(state.box.items))",
    "box both": "b = state.box\nq = b.pair\nq.a = 6\nb.items.append(2)\n"
                "return i64(state.box.pair.a) + i64(len(state.box.items)) + i64(b.pair.a)",
    "dict values": "for g in state.groups.values():\n    g.append(1)\n"
                   "return i64(sum(sum(g) for g in state.groups.values()))",
    "dict items": "for k, g in state.groups.items():\n    g.append(1)\n    g[0] = 7\n"
                  "return i64(sum(sum(g) for g in state.groups.values()))",
    "dict get by name": "state.groups[4] = [1, 2]\ng = state.groups[4]\ng.append(3)\n"
                        "return i64(sum(state.groups[4])) + i64(len(g))",
    "dict key changes": "k: u16 = u16(z) % 2\nstate.groups = {0: [1], 1: [2]}\ng = state.groups[k]\nk = 1 - k\n"
                        "g.append(3)\nreturn i64(sum(state.groups[0])) + i64(len(g))",
    "zip by name": "for p, n in zip(state.pairs, state.numbers):\n    p.a = u8(n % 200)\n"
                   "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7",
    "unpack": "p, q = state.pairs[0], state.pairs[1]\np.a, q.a = q.a, p.a\n"
              "return i64(state.pairs[0].a) * 1000 + i64(state.pairs[1].a)",
    "stored copy": "p = state.pairs[0]\nstate.pair = deepcopy(p)\np.a = 5\n"
                   "return i64(state.pair.a) + i64(state.pairs[0].a) * 5",
    "sort after": "p = state.pairs[0]\np.a = 200\nstate.pairs.sort(key=lambda q: q.a)\n"
                  "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7",
    "branch": "p = state.pairs[0]\nif z > 3:\n    p.a = 1\nelse:\n    p.b = 2\n"
              "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7 + i64(p.a)",
    "branch moves leaves": "p = state.pairs[0]\nif z > 3:\n    state.pairs.pop(0)\n    return 1\np.a = 1\n"
                           "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7",
    "break": "for p in state.pairs:\n    if p.a > 2:\n        p.a = 1\n        break\n    p.b = 3\n"
             "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7",
    "value reads home": "p = state.pairs[0]\np.b = i64(state.pairs[0].a)\np.b += state.pairs[0].b % 100\n"
                        "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7",
    "slice": "n = state.box.items\nn[:1] = [9]\ndel n[0]\nreturn i64(len(state.box.items))",
    "augment": "n = state.numbers\nn += [1]\nn[0] = 4\n"
               "return i64(sum(m % 1000 for m in state.numbers)) + i64(len(n))",
    "grow while loop": "for p in state.pairs:\n    p.a = 1\n    if len(state.pairs) < 4:\n"
                       "        state.pairs.append(Pair(8, 8))\n"
                       "return i64(sum(p.a for p in state.pairs)) + i64(sum(p.b for p in state.pairs)) * 7",
    "fresh list typed": "l: Annotated[list[Pair], Max(4)] = [Pair(1, 2), Pair(3, 4)]\nfor p in l:\n"
                        "    p.a += z % 9\nm = l[0]\nm.b = 7\nreturn i64(sum(i64(p.a) * p.b for p in l))",
    "deep": "l: Annotated[list[Box], Max(3)] = [Box(Pair(1, 2), [1]), Box(Pair(3, 4), [2])]\n"
            "for b in l:\n    q = b.pair\n    q.a += z % 9\n    for i in range(2):\n"
            "        b.items.append(u16(i))\n"
            "return i64(sum(b.pair.a for b in l)) + i64(sum(sum(b.items) for b in l))",
    "optional": "m: Annotated[list[u8], Max(3)] | None = [1]\nif m is not None:\n    n = m\n    n.append(2)\n"
                "    return i64(len(n))\nreturn 0",
    "text param": "t = state.text\nt = t.strip()\nreturn i64(len(t))",
    "param": "x = x % 100\nx += 1\nif z > 3:\n    y = 5\nz = z // 2\nreturn i64(x) + i64(z) + y % 7",
    "param loop": "for _ in range(3):\n    x //= 2\nreturn i64(x % 1000)",
    "compare types": "return i64(z < x) + 2 * i64(z == len(state.numbers)) + 4 * i64(y < x) + 8 * i64(y >= z) + 16 * i64(x != z)",
    "min tuples": "best = max((n, z) for n in state.numbers)\nreturn i64(best[0] % 1000)",
    "sorted tuples": "l = sorted((p.b, p.a) for p in state.pairs)\nreturn i64(l[0][0]) * 1000 + i64(l[0][1])",
    "two for": "return i64(sum(a * b for a in (1, 2, u64(z) % 5) for b in range(3)))",
    "two for any": "return i64(any(a % 7 == b for a in state.numbers for b in range(2))) + 2 * i64(all(a % 7 != b for a in state.numbers for b in (5, 6)))",
    "three for any": "return i64(any(a + b + c == z for a in range(3) for b in range(3) if b != 1 for c in range(2)))",
    "two for list": "l = [a * 10 + b for a in range(3) for b in range(2) if a != b]\n"
                    "return i64(sum(i * n for i, n in enumerate(l)))",
    "exact": "l: Annotated[list[u64], Exactly(3)] = [i * x % 100 for i in range(3)]\n"
             "g: Annotated[list[Annotated[list[u64], Exactly(2)]], Exactly(3)] = [[a, a + i] for i, a in enumerate(l)]\n"
             "return i64(sum(sum(r) for r in g))",
    "exact two": "l: Annotated[list[u64], Exactly(4)] = [a + b for a in (0, 2) for b in range(2)]\n"
                 "return i64(l[3]) * 10 + i64(l[1])",
    "join bytes": "d = b''.join([bytes([z]), b'ab', bytes([1, 2])])\n"
                  "e = b''.join(n.to_bytes(8, 'big') for n in (x, x ^ 1))\n"
                  "return i64(len(d)) + i64(e[7]) * 100 + i64(d[0])",
    "bytes list": "l: Annotated[list[u8], Max(4)] = [1, z]\nreturn i64(bytes(l)[1]) + i64(len(bytes(l)))",
    "parse": "return i64('12') + i64(' -1_000 ') + i64(u8('+7'))",
    "parse f": "return i64(f'{y}') % 1000",
    "parse u": "return i64(u8(f'{x}'))",
    "not a number 0": "return i64('') % 1000",
    "not a number 1": "return i64('-') % 1000",
    "not a number 2": "return i64('1_') % 1000",
    "not a number 3": "return i64('_1') % 1000",
    "not a number 4": "return i64('1__0') % 1000",
    "not a number 5": "return i64('1 2') % 1000",
    "parse 6": "return i64('-0') % 1000",
    "not a number 7": "return i64('0x1') % 1000",
    "not a number 8": "return i64('--1') % 1000",
    "not a number 9": "return i64(' ') % 1000",
    "not a number 10": "return i64('+') % 1000",
    "parse 11": "return i64('00012') % 1000",
    "parse 12": "return i64('9223372036854775807') % 1000",
    "not a number 13": "return i64('9223372036854775808') % 1000",
    "parse 14": "return i64('-9223372036854775808') % 1000",
    "tests": "n: i64 = 0\nfor s in ('', 'a1', '12', 'ab', 'AB', ' ', 'aB', 'a!', '!'):\n"
             "    n = n * 2 + i64(s.isdigit())\n    n = n * 2 + i64(s.isalpha())\n"
             "    n = n * 2 + i64(s.isalnum())\n    n = n * 2 + i64(s.isspace())\n"
             "    n = n * 2 + i64(s.islower())\n    n = n * 2 + i64(s.isupper())\nreturn n",
    "shift": "m = x & (1 << z % 60)\nm |= 1 << (z % 9)\nk = sum(1 << b for b in (1, 2, z % 30))\n"
             "return i64(m % 1000) + i64(k)",
    "shift u8": "m: u8 = 1 << (z % 9)\nreturn i64(m)",
    "small set": "return i64(len({x, 5, u64(z)}))",
    "reverse var": "l = sorted(state.numbers, reverse=z > 3)\n"
                   "state.signed.sort(reverse=y > 0, key=lambda n: n % 5)\n"
                   "return i64(l[0] % 1000) + i64(state.signed[0])",
    "index opt": "k: u64 | None = 1 if z > 3 else 0\nreturn i64(state.numbers[k] % 100)",
    "index opt text": "k: u64 | None = 1 if z > 3 else 0\nreturn i64(ord('abc'[k]))",
    "new alias": "p = Pair(1, 2)\nq = p\nq.b += y % 9\nreturn p.b",
    "new alias loop after": "p = Pair(1, 2)\nq = p\nt = 0 * y\nfor _ in range(2):\n    q.b += y % 9\n    t = t * 7 + p.b\n"
                            "return t",
    "new alias loop before": "p = Pair(1, 2)\nq = p\nt = 0 * y\nfor _ in range(2):\n    t = t * 7 + p.b\n    q.b += y % 9\n"
                             "return t",
    "new list alias": "p = deepcopy(state.numbers)\nq = p\nq.append(4)\nreturn i64(sum(p))",
    "new list alias loop": "p = deepcopy(state.numbers)\nq = p\nt = 0 * y\nfor _ in range(2):\n"
                           "    t = t * 7 + i64(sum(p))\n    q[0] = 4\nreturn t",
    "lambda in value": "p = state.pairs[0]\np.a = max(state.votes, key=lambda k: k % 5)\n"
                       "return i64(state.pairs[0].a)",
    "genexp in append": "n = state.box.items\nn.append(next((i for i in state.numbers if i > 7), 6))\n"
                        "return i64(len(state.box.items))",
    "genexp of itself": "n = state.box.items\nn.append(sum(i for i in n))\nreturn i64(sum(state.box.items))",
    "nested loops": "for p in state.pairs:\n    for n in state.numbers:\n"
                    "        p.b += i64(n) + sum(i64(m) for m in state.numbers)\n"
                    "return sum(p.b % 1000 for p in state.pairs)",
    "twin stored after": "p = Pair(1, 2)\nq = p\nq.b = 5\nstate.pair = p\nreturn state.pair.b * 10 + q.b",
    "three names": "p = Pair(1, 2)\nq = p\nr = q\nr.b = 5\nreturn p.b * 100 + q.b * 10 + r.b",
    "twin in branch": "p = Pair(1, 2)\nif z > 3:\n    q = p\n    q.b = 5\nreturn p.b",
    "twin part": "b = Box(Pair(1, 2), [1])\nc = b\nc.pair.b = 7\nc.items.append(3)\n"
                 "return b.pair.b * 10 + i64(len(b.items))",
    "twin loop": "xs: Annotated[list[u64], Max(4)] = [1, 2, 3, 4]\nys = xs\nfor v in xs:\n    ys.remove(v)\n"
                 "return i64(sum(xs))",
    "four names": "a = Pair(1, 2)\nb = a\nc = b\nd = c\nfor i in range(3):\n    d.b += i64(i)\n"
                  "return a.b * 1000 + b.b * 100 + c.b * 10",
    "max of bytes": "return i64(max(b'ab', b'cd') == b'cd') + i64(max((x, z), (x // 2, z // 2))[1] == z) * 2",
    "list of names": "p, q = state.pairs[0].a, state.pairs[1].a\nn = [p, q, 5]\nreturn i64(n[x % 3])",
    "list of one": "n = [x]\nn[0] += 1\nreturn i64(n[0] % 1000)",
    "list with none": "n = [state.maybe, 5]\nreturn i64(len(n)) if n[z % 2] is None else 7",
    "list with none 2": "n = [None, x]\nreturn 1 if n[z % 2] is None else 2",
    "list of texts": "n = ['a', 'bcd', state.text]\nreturn i64(len(n[z % 3]) + len(''.join(n)))",
    "list of pairs": "n = [Pair(1), Pair(z)]\nn[1].a //= 2\nreturn i64(sum(p.a for p in n))",
    "list of booleans": "n = [z > 3, x > 9, y > 0]\nreturn i64(sum(n)) * 10 + i64(any(n))",
    "list by calls": "n = [ends((x % 9, 1)), 3]\nreturn i64(max(n))",
    "list for loop": "t: i64 = 0\nfor n in [z, 7]:\n    t += i64(n)\nreturn t",
    "list negative": "n = [y, -1]\nreturn min(n)",
    "list compared": "n = [z, 3]\nreturn i64(n == [z, 3]) + i64([z, 4] < n)",
    "list in list": "n = [z, 3]\nreturn i64(3 in n) + i64(z in [n[1], 4])",
    "zip of texts": "n: i64 = 0\nfor name, p in zip(('ab', 'c'), state.pairs):\n    n = n * 100 + i64(len(name)) * i64(p.a % 10)\nreturn n",
    "zip numbers": "n: i64 = 0\nfor a, b in zip((x, 2, 3), (z, 5)):\n    n += i64(a % 100) * i64(b)\nreturn n",
    "tuples of types 2": "return i64((u64(z), state.text) == (z, '4')) + i64((state.numbers[0], z) >= (state.count, x)) * 2",
    "named pops": "b = state.box\nreturn i64(b.items.pop()) * 10 + i64(b.items.pop())",
    "named pops 2": "b = state.box\nn = i64(b.items.pop()) - i64(b.items.pop())\nreturn n * 100 + i64(len(state.box.items))",
    "named push pop": "b = state.box\nb.items.append(b.items.pop() + b.items.pop())\nreturn i64(state.box.items[-1])",
    "named index pop": "b = state.box\nb.items.append(4)\nb.items[b.items.pop() % 2] = b.items.pop()\nreturn i64(state.box.items[0])",
    "named add": "b = state.box\nn: i64 = 5\nn += take(b) * take(b)\nreturn n + i64(sum(state.box.items))",
    "named if": "b = state.box\nif b.items.pop() > 1:\n    state.box.items.append(9)\nreturn i64(sum(state.box.items))",
    "named elif": "b = state.box\nif z > 200:\n    return 1\nelif take(b) == 2:\n    return i64(sum(state.box.items))\nreturn 0",
    "named return": "b = state.box\nif x > 5:\n    return take(b) * 3 + take(b)\nreturn take_first(state)",
    "named return list": "return take_first(state) + i64(len(state.box.items))",
    "named other field": "b = state.box\nstate.count = u64(b.items.pop())\nreturn i64(state.count)",
    "named other field 2": "b = state.box\nstate.numbers[1] = b.items.pop() + state.numbers[0]\nreturn i64(state.numbers[1])",
    "named condition": "b = state.box\nn = take(b) if z > 9 else 0\nreturn n * 10 + i64(len(state.box.items))",
    "named and": "b = state.box\nn = z > 9 and take(b) > 0\nreturn i64(n) * 10 + i64(len(state.box.items))",
    "named in loop": "n: i64 = 0\nstate.groups = {1: [5, 6], 2: [u16(z)]}\nfor g in state.groups.values():\n    n += i64(g.pop()) + 1\nreturn n + i64(sum(len(g) for g in state.groups.values()))",
    "named item": "state.groups[4] = [1, 2]\ng = state.groups[4]\nn = i64(g.pop()) * 10 + i64(g.pop())\nreturn n + i64(len(state.groups[4]))",
    "named twin": "b = Box(Pair(1), [4, 5, 6])\nc = b\nn = i64(c.items.pop()) * 10 + i64(c.items.pop())\nreturn n + i64(len(b.items))",
    "named fstring": "b = state.box\nt = f'{take(b)}{take(b)}'\nreturn i64(t)",
    "named tuple": "b = state.box\nm, n = take(b), take(b)\nreturn m * 10 + n + i64(len(state.box.items))",
    "named chain": "b = state.box\nm = n = take(b)\nreturn m * 10 + n + i64(len(state.box.items))",
}
ARGUMENTS = [(0, 0, 0), (1, -1, 1), (7, 5, 2), (300, -321, 5), (2**64 - 1, 2**63 - 1, 7), (12, -7, 9), (40, 99, 200), (5, 5, 255)]


PART, PARTS = map(int, os.environ.get(key="SUNCOIL_PART", default="0/1").split("/"))
"""``SUNCOIL_PART=1/4`` runs every fourth case, in a smaller program."""
CASES = {name: body for number, (name, body) in enumerate(ALL_CASES.items()) if number % PARTS == PART}


def source() -> str:
    text = HEADER + DEFINITIONS
    for number, body in enumerate(CASES.values()):
        lines = "".join(f"    {line}\n" for line in body.splitlines())
        text += f"\n@instruction\ndef run_{number}(state: Mut[State], x: u64, y: i64, z: u8) -> i64:\n{lines}"
    return text


@pytest.fixture(scope="module")
def path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("idioms") / "idioms.py"
    compile_source(source())  # reports an error once, not for each test
    path.write_text(data=source(), encoding="utf-8")
    return path


@pytest.mark.parametrize(argnames="name", argvalues=CASES)
def test_like_python(chain: LocalChain, path: Path, name: str) -> None:
    program, model, state = chain.load(path), Model(source()), Keypair()
    program.create(payer=chain.wallet(), state=state)
    function = f"run_{list(CASES).index(name)}"
    results = set()
    for x, y, z in ARGUMENTS:
        for called in ("fill", function):
            expected = model.run(name=called, x=x, y=y, z=z)
            reason = "worked"
            try:
                found = getattr(program, called)(state=state, x=x, y=y, z=z).returned
            except TransactionFailed as failure:
                assert "the program crashed" not in str(failure)
                found, reason = None, str(failure)
            chain.advance(slots=1)
            assert found == expected, f"{called}({x}, {y}, {z}): {reason}"
            assert plain(program.State.at(state)) == plain(model.state)
            model.separate()
        results.add(found)
    is_failing = name in ("list + too long", "min of nothing", "min by key of nothing", "dict that grows in a loop",
                            "dict that shrinks in a loop", "dict popitem of nothing",
                            "dict delete without the key", "set without the item", "set that changes in a loop") or name.startswith("not a number")
    assert (results == {None}) == is_failing, results
