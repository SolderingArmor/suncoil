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
'''

ALL_CASES = {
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
}
ARGUMENTS = [(0, 0, 0), (1, -1, 1), (7, 5, 2), (300, -321, 5), (2**64 - 1, 2**63 - 1, 7), (12, -7, 9), (40, 99, 200), (5, 5, 255)]


PART, PARTS = map(int, os.environ.get("SUNCOIL_PART", "0/1").split("/"))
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
    path.write_text(source(), encoding="utf-8")
    return path


@pytest.mark.parametrize("name", CASES)
def test_like_python(chain: LocalChain, path: Path, name: str) -> None:
    program, model, state = chain.load(path), Model(source()), Keypair()
    program.create(payer=chain.wallet(), state=state)
    function = f"run_{list(CASES).index(name)}"
    results = set()
    for x, y, z in ARGUMENTS:
        for called in ("fill", function):
            expected = model.run(called, x, y, z)
            reason = "worked"
            try:
                found = getattr(program, called)(state=state, x=x, y=y, z=z).returned
            except TransactionFailed as failure:
                assert "the program crashed" not in str(failure)
                found, reason = None, str(failure)
            chain.advance(slots=1)
            assert found == expected, f"{called}({x}, {y}, {z}): {reason}"
            assert dict(program.State.at(state)) == plain(model.state)
            model.separate()
        results.add(found)
    is_failing = name in ("list + too long", "min of nothing")
    assert (results == {None}) == is_failing, results
