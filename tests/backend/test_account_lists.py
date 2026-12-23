"""Lists of accounts with a type: each one is checked, and written back."""

from __future__ import annotations

from dataclasses import replace

import pytest
from helpers import PROGRAMS, fails

from suncoil.client import Address, Keypair, LocalChain, Program


@pytest.fixture
def program(chain: LocalChain) -> Program:
    return chain.load(PROGRAMS / "account_lists.py")


@pytest.fixture
def alice(chain: LocalChain) -> Keypair:
    return chain.wallet()


def boxes(program: Program, owner: Keypair, count: int) -> list[Address]:
    for number in range(count):
        program.create(owner=owner, number=number)
    return [program.Box.address(owner=owner, number=number) for number in range(count)]


def new_total(program: Program, owner: Keypair) -> Keypair:
    total = Keypair()
    program.create_total(owner=owner, total=total)
    return total


def values(program: Program, addresses: list[Address]) -> list[int]:
    return [program.Box.at(address).value for address in addresses]


def test_every_way_out_of_a_round_saves(program: Program, alice: Keypair) -> None:
    mine, total = boxes(program=program, owner=alice, count=5), new_total(program=program, owner=alice)
    returned = program.add(owner=alice, total=total, boxes=mine, amount=10, stop_at=1000).returned
    assert (returned, program.Total.at(total).value) == (1000, 4)
    assert values(program=program, addresses=mine) == [10, 10, 25, 10, 0]
    returned = program.add(owner=alice, total=total, boxes=mine, amount=1, stop_at=53).returned
    assert (returned, program.Total.at(total).value) == (2, 4)  # returned in the third round
    assert values(program=program, addresses=mine) == [11, 11, 54, 10, 0]


def test_read(program: Program, alice: Keypair) -> None:
    mine, total = boxes(program=program, owner=alice, count=4), new_total(program=program, owner=alice)
    program.add(owner=alice, total=total, boxes=[mine[3], mine[0]], amount=5, stop_at=0)
    assert program.read(boxes=mine).returned == 5 + 6000
    assert program.read(boxes=[]).returned == 0
    assert program.read(boxes=[mine[3], mine[3]]).returned == 10 + 6000


def test_loops_in_expressions(program: Program, alice: Keypair) -> None:
    mine, total = boxes(program=program, owner=alice, count=3), new_total(program=program, owner=alice)
    program.add(owner=alice, total=total, boxes=mine, amount=5, stop_at=0)
    before = values(program=program, addresses=mine)
    assert before == [5, 5, 11]
    assert program.summary(boxes=mine, limit=6).returned == 1101
    assert program.summary(boxes=mine, limit=20).returned == 16
    assert program.summary(boxes=[], limit=0).returned == 0
    assert values(program=program, addresses=mine) == before


def test_the_same_account_twice(program: Program, alice: Keypair) -> None:
    """Each round sees what the round before has saved."""
    mine, total = boxes(program=program, owner=alice, count=1), new_total(program=program, owner=alice)
    program.add(owner=alice, total=total, boxes=[mine[0]] * 3, amount=5, stop_at=0)
    assert values(program=program, addresses=mine) == [15]


def test_wrong_accounts(chain: LocalChain, program: Program, alice: Keypair) -> None:
    mine, total = boxes(program=program, owner=alice, count=2), new_total(program=program, owner=alice)
    mallory = chain.wallet()
    with fails(code=6000, message="not your box"):
        program.add(owner=mallory, total=total, boxes=mine, amount=5, stop_at=0)
    with fails(3002):  # another type
        program.read(boxes=[mine[0], total.address])
    with fails(3007):  # another owner
        program.read(boxes=[mine[0], mallory.address])
    account = chain.account(mine[0])
    assert account is not None
    copy = Keypair().address
    chain.set_account(address=copy, account=account)
    with fails(2006):  # not at the address of its seeds
        program.read(boxes=[copy])
    chain.set_account(address=copy, account=replace(account, owner=mallory.address))
    with fails(3007):
        program.read(boxes=[copy])


def test_an_account_that_is_also_a_parameter(program: Program, alice: Keypair) -> None:
    total, other = new_total(program=program, owner=alice), new_total(program=program, owner=alice)
    program.mixed(total=total, totals=[other])
    with fails(2040):
        program.mixed(total=total, totals=[other, total])


def test_lamports(chain: LocalChain, program: Program, alice: Keypair) -> None:
    mine = boxes(program=program, owner=alice, count=3)
    for box in mine:
        chain.transfer(source=alice, target=box, lamports=1000)
    before = chain.balance(alice)
    program.collect(owner=alice, boxes=mine, amount=1000)
    assert chain.balance(alice) == before + 3000
    assert values(program=program, addresses=mine) == [1, 1, 1]


def test_token_accounts(chain: LocalChain, program: Program, alice: Keypair) -> None:
    mint, other = chain.create_mint(alice), chain.create_mint(alice)
    first, second = (chain.mint_tokens(mint=mint, owner=chain.wallet(), authority=alice, amount=n) for n in (5, 7))
    assert program.balances(mint=mint, accounts=[first, second]).returned == 125
    with fails(code=6001, message="wrong mint"):
        program.balances(mint=mint, accounts=[chain.mint_tokens(mint=other, owner=alice, authority=alice, amount=1)])
    with fails(3007):
        program.balances(mint=mint, accounts=[alice.address])
    with fails(5900):
        program.balances(mint=mint, accounts=[])


def test_signers(chain: LocalChain, program: Program, alice: Keypair) -> None:
    bob = chain.wallet()
    assert program.count_votes(owners=[alice, bob]).returned == 2
    with fails(2002):
        program.count_votes(owners=[alice, bob.address])
    with fails(code=6002, message="voted twice"):
        program.count_votes(owners=[alice, alice])
