"""Methods of lists and wide arithmetic, compared with Python."""

from __future__ import annotations

import random
from math import isqrt
from typing import Any

import pytest
from helpers import PROGRAMS, fails

from suncoil.client import Keypair, LocalChain, Program, TransactionFailed

U128 = 2**128


@pytest.fixture
def program(chain: LocalChain) -> Program:
    return chain.load(PROGRAMS / "lists.py")


@pytest.fixture
def book(chain: LocalChain, program: Program) -> Keypair:
    keypair = Keypair()
    program.create(payer=chain.wallet(), book=keypair)
    return keypair


def test_random_changes(program: Program, book: Keypair) -> None:
    """The same steps as on a Python list, including the ones that fail."""
    rng = random.Random(7)
    expected: list[int] = []
    for step in range(150):
        index, value = rng.randrange(10), rng.randrange(5)
        what = rng.choice(["insert", "insert", "pop", "delete", "remove", "find"])
        before = list(expected)
        returned: Any = None
        try:
            match what:
                case "insert":
                    if len(expected) == 8:
                        raise IndexError
                    expected.insert(index, value)
                case "pop":
                    returned = expected.pop(index)
                case "delete":
                    del expected[index]
                case "remove":
                    expected.remove(value)
                case "find":
                    returned = expected.index(value)
        except (IndexError, ValueError):
            expected = before
            with pytest.raises(TransactionFailed):
                _run(program=program, book=book, what=what, index=index, value=value)
            continue
        assert _run(program=program, book=book, what=what, index=index, value=value) == returned
        assert program.Book.at(book).numbers == expected, (step, what, before)


def _run(program: Program, book: Keypair, what: str, index: int, value: int) -> Any:
    arguments = {"insert": {"index": index, "value": value}, "remove": {"value": value}, "find": {"value": value}}
    return getattr(program, what)(book=book, **arguments.get(what, {"index": index})).returned


def test_errors(program: Program, book: Keypair) -> None:
    with fails(code=5900, message="the index is out of range"):
        program.pop(book=book, index=0)
    with fails(code=5908, message="the list or text does not contain this value"):
        program.remove(book=book, value=1)
    with fails(5900):
        program.last_two(book=book)


def test_from_the_end(program: Program, book: Keypair) -> None:
    for value in (5, 6, 7):
        program.insert(book=book, index=99, value=value)
    assert program.last_two(book=book).returned == 8006
    assert program.pop_from_end(book=book).returned == 6
    assert program.Book.at(book).numbers == [5]
    assert program.fixed_end(book=book).returned == 31


def test_order_of_evaluation(program: Program, book: Keypair) -> None:
    program.tricky(book=book)
    numbers = [1, 2, 3]
    numbers.insert(numbers.pop(0), numbers.pop())
    numbers.append(numbers.pop(numbers.index(2)))
    assert numbers.pop(len(numbers) - 1) == 2
    assert program.Book.at(book).numbers == numbers


def test_sorted_orders(program: Program, book: Keypair) -> None:
    for number, size in enumerate([5, 9, 1, 9, 7]):
        program.place(book=book, id=number, size=size)
    assert [order.id for order in program.Book.at(book).orders] == [1, 3, 4, 0, 2]
    program.fill(book=book, amount=20)
    assert [(o.id, o.size) for o in program.Book.at(book).orders] == [(4, 5), (0, 5), (2, 1)]
    program.fill(book=book, amount=20)
    assert program.Book.at(book).orders == []
    assert program.Book.at(book).result == 9


def test_enumerate_accounts(chain: LocalChain, program: Program, book: Keypair) -> None:
    program.count(book=book, others=[Keypair().address for _ in range(4)])
    assert program.Book.at(book).result == 6


def test_wide_arithmetic(program: Program) -> None:
    rng = random.Random(3)
    assert program.ratio(a=2**63, b=10, divisor=2**62).returned == 20
    with fails(code=None, message="arithmetic"):
        program.ratio(a=2**63, b=10, divisor=1)
    special = [0, 1, 2, 2**64 - 1, 2**64, 2**64 + 1, 2**127, U128 - 2**64, U128 - 1]
    cases = [(rng.choice(special), rng.choice(special), rng.choice(special)) for _ in range(150)]
    cases += [(rng.getrandbits(rng.randrange(start=1, stop=129)), rng.getrandbits(rng.randrange(start=1, stop=129)),
               rng.getrandbits(rng.randrange(start=1, stop=129))) for _ in range(250)]
    for a, b, divisor in cases:
        up = rng.random() < 0.5
        exact = -(-a * b // divisor) if up and divisor else a * b // divisor if divisor else U128
        if exact >= U128:
            with fails(code=None, message="arithmetic"):
                program.wide_ratio(a=a, b=b, divisor=divisor, up=up)
        else:
            assert program.wide_ratio(a=a, b=b, divisor=divisor, up=up).returned == exact, (a, b, divisor, up)


def test_square_root(program: Program) -> None:
    rng = random.Random(4)
    values = [0, 1, 3, 4, U128 - 1, (2**64 - 1) ** 2, (2**64 - 1) ** 2 - 1, *(rng.getrandbits(128) for _ in range(30))]
    for value in values:
        assert program.root(value=value).returned == isqrt(value)
