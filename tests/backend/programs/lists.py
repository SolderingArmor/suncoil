"""Test program: methods of lists, enumerate, and wide arithmetic."""

from math import isqrt
from typing import Annotated

from suncoil import (
    AnyAccount, Exactly, Init, Max, Mut, Payer, account, address_of, instruction, mul_div, mul_div_up, require, struct, u8, u64, u128,
)


@struct
class Order:
    id: u64
    size: u64


@account
class Book:
    numbers: Annotated[list[u64], Max(8)]
    orders: Annotated[list[Order], Max(6)]
    fixed: Annotated[list[u8], Exactly(3)]
    result: u64


@instruction
def create(payer: Payer, book: Init[Book]) -> None:
    book.fixed = [1, 2, 3]


@instruction
def insert(book: Mut[Book], index: u64, value: u64) -> None:
    book.numbers.insert(index, value)


@instruction
def pop(book: Mut[Book], index: u64) -> u64:
    return book.numbers.pop(index)


@instruction
def delete(book: Mut[Book], index: u64) -> None:
    del book.numbers[index]


@instruction
def remove(book: Mut[Book], value: u64) -> None:
    book.numbers.remove(value)


@instruction
def find(book: Book, value: u64) -> u64:
    return book.numbers.index(value)


@instruction
def last_two(book: Mut[Book]) -> u64:
    """Constant negative indexes count from the end."""
    book.numbers[-1] += 1
    return book.numbers[-1] * 1000 + book.numbers[-2]


@instruction
def pop_from_end(book: Mut[Book]) -> u64:
    second = book.numbers.pop(-2)
    del book.numbers[-1]
    return second


@instruction
def fixed_end(book: Book) -> u64:
    return u64(book.fixed[-1]) * 10 + u64(book.fixed[-3])


@instruction
def tricky(book: Mut[Book]) -> None:
    """The index and the value read the list that changes."""
    book.numbers.extend([1, 2, 3])
    book.numbers.insert(book.numbers.pop(0), book.numbers.pop())  # [2] with 3 at index 1
    book.numbers.append(book.numbers.pop(book.numbers.index(2)))
    require(condition=book.numbers.pop(u64(len(book.numbers)) - 1) == 2, message="order")


@instruction
def place(book: Mut[Book], id: u64, size: u64) -> None:
    """Keeps the largest order first."""
    position: u64 = 0
    for i, order in enumerate(book.orders):
        if order.size < size:
            break
        position = i + 1
    book.orders.insert(position, Order(id=id, size=size))


@instruction
def fill(book: Mut[Book], amount: u64) -> None:
    left = amount
    while left > 0 and len(book.orders) > 0:
        best = book.orders[0]
        traded = min(left, best.size)
        left -= traded
        if traded == best.size:
            book.orders.pop(0)
        else:
            book.orders[0].size -= traded
    book.result = left


@instruction
def count(book: Mut[Book], others: list[AnyAccount]) -> None:
    total: u64 = 0
    for i, other in enumerate(others):
        require(condition=other.key != address_of(book), message="not the book")
        total += i
    book.result = total


@instruction
def ratio(a: u64, b: u64, divisor: u64) -> u64:
    return mul_div(a=a, b=b, divisor=divisor)


@instruction
def wide_ratio(a: u128, b: u128, divisor: u128, up: bool) -> u128:
    return mul_div_up(a=a, b=b, divisor=divisor) if up else mul_div(a=a, b=b, divisor=divisor)


@instruction
def root(value: u128) -> u128:
    return isqrt(value)
