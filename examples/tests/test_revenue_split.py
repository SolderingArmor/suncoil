"""Tests for revenue_split.py, also with random income, shares and payments."""

import random
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol


class Split:
    def __init__(self, chain: LocalChain, program: Program, shares: dict[Address, int]) -> None:
        self.chain, self.program, self.manager = chain, program, chain.wallet()
        program.create(manager=self.manager, id=1, shares=shares)
        self.address: Address = program.Split.address(manager=self.manager, id=1)

    def take(self, member: Address) -> int:
        returned = self.program.take(split=self.address, member=member).returned
        self.chain.advance(slots=1)
        assert isinstance(returned, int)
        return returned

    def change(self, shares: dict[Address, int], manager: Keypair | None = None) -> None:
        self.program.change_shares(manager=manager or self.manager, split=self.address, shares=shares)
        self.chain.advance(slots=1)

    def balance(self, member: Address) -> int:
        returned = self.program.balance_of(split=self.address, member=member).returned
        self.chain.advance(slots=1)
        assert isinstance(returned, int)
        return returned


@pytest.fixture
def program(chain: LocalChain) -> Program:
    return chain.load(Path(__file__).parents[1] / "revenue_split.py")


def test_shares(chain: LocalChain, program: Program) -> None:
    ann, bob = chain.wallet().address, chain.wallet().address
    split = Split(chain=chain, program=program, shares={ann: 3, bob: 1})
    chain.airdrop(address=split.address, lamports=sol(4))
    before = chain.balance(ann)
    assert split.balance(ann) == sol(3)
    assert split.take(ann) == sol(3)
    assert chain.balance(ann) - before == sol(3)
    with pytest.raises(expected_exception=TransactionFailed, match="nothing to take"):
        split.take(ann)
    chain.airdrop(address=split.address, lamports=sol(4))
    assert (split.take(bob), split.take(ann)) == (sol(2), sol(3))
    with pytest.raises(expected_exception=TransactionFailed, match="nothing to take"):
        split.take(chain.wallet().address)


def test_new_shares_count_from_now_on(chain: LocalChain, program: Program) -> None:
    ann, bob, carol = (chain.wallet().address for _ in range(3))
    split = Split(chain=chain, program=program, shares={ann: 1, bob: 1})
    chain.airdrop(address=split.address, lamports=sol(2))
    with pytest.raises(expected_exception=TransactionFailed, match="only the manager"):
        split.change(shares={carol: 1}, manager=chain.wallet())
    split.change({carol: 1})
    chain.airdrop(address=split.address, lamports=sol(5))
    assert [split.balance(member) for member in (ann, bob, carol)] == [sol(1), sol(1), sol(5)]
    receipt = program.take_all(split=split.address, members=[ann, carol, bob, ann])
    assert receipt.returned == sol(7)
    with pytest.raises(expected_exception=TransactionFailed, match="nothing to take"):
        split.take(ann)


def test_wrong_shares(chain: LocalChain, program: Program) -> None:
    ann, bob = chain.wallet().address, chain.wallet().address
    split = Split(chain=chain, program=program, shares={ann: 1})
    for shares, message in [({}, "somebody has to"), ({ann: 0}, "cannot be zero"), ({ann: 5000, bob: 5001}, "too many")]:
        with pytest.raises(expected_exception=TransactionFailed, match=message):
            split.change(shares)


@pytest.mark.parametrize(argnames="seed", argvalues=range(4))
def test_random_income(chain: LocalChain, program: Program, seed: int) -> None:
    """The split pays out everything but some lamports of rounding, and never
    more than a member's part."""
    rng = random.Random(seed)
    people = [chain.wallet().address for _ in range(6)]
    start = {person: chain.balance(person) for person in people}

    def some_shares() -> dict[Address, int]:
        return {person: rng.randint(a=1, b=1600) for person in rng.sample(population=people, k=rng.randint(a=1, b=6))}

    shares = some_shares()
    split = Split(chain=chain, program=program, shares=shares)
    rent = chain.balance(split.address)
    due = dict.fromkeys(people, 0.0)
    income, rounds = 0, 0
    for _ in range(40):
        action = rng.choice(["income", "income", "take", "take", "change", "all"])
        if action == "income":
            amount = rng.randint(a=10**6, b=10**9)
            chain.airdrop(address=split.address, lamports=amount)
            income += amount
            for person, share in shares.items():
                due[person] += amount * share / sum(shares.values())
        elif action == "change":
            shares = some_shares()
            split.change(shares)
            rounds += 1
        elif action == "all":
            program.take_all(split=split.address, members=people)
            rounds += 1
        else:
            person = rng.choice(people)
            if split.balance(person) > 0:
                split.take(person)
                rounds += 1
        chain.advance(slots=1)
        paid = {person: chain.balance(person) - start[person] for person in people}
        assert sum(paid.values()) + chain.balance(split.address) - rent == income
        assert all(paid[person] <= due[person] + rounds + 1 for person in people)
    program.take_all(split=split.address, members=people)
    assert 0 <= chain.balance(split.address) - rent < 6
    for person in people:
        # What rounding leaves over is shared later, perhaps with other shares.
        assert abs(chain.balance(person) - start[person] - due[person]) < 10 * (rounds + 1)
