"""Tests for vote_escrow.py: random locks and income against exact fractions."""

import random
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, token_address

WEEK = 7 * 24 * 3600
START = 1_800_000_000


@dataclass
class Escrow:
    chain: LocalChain
    program: Program
    admin: Keypair
    coin: Address
    address: Address
    people: list[Keypair] = field(default_factory=list)

    @property
    def safe(self) -> Address:
        return token_address(self.address, self.coin)

    def person(self, amount: int = 10**9) -> Keypair:
        person = self.chain.wallet()
        self.chain.mint_tokens(self.coin, person, self.admin, amount)
        return person

    def go_to(self, week: int) -> None:
        self.chain.set_time(START + week * WEEK + 5)
        self.update()

    def update(self) -> None:
        while self.program.update(escrow=self.address).returned:
            self.chain.advance(slots=1)
        self.chain.advance(slots=1)

    def lock(self, person: Keypair, amount: int, weeks: int) -> None:
        self.program.lock(owner=person, escrow=self.address, source=token_address(person, self.coin), safe=self.safe,
                          amount=amount, weeks=weeks)
        self.chain.advance(slots=1)

    def pay_income(self, amount: int) -> None:
        self.program.pay_income(payer=self.admin, escrow=self.address, source=token_address(self.admin, self.coin),
                                safe=self.safe, amount=amount)
        self.chain.advance(slots=1)

    def take(self, name: str, person: Keypair, owner: Keypair | None = None) -> int:
        call = getattr(self.program, name)
        returned = call(owner=person, escrow=self.address, lock=self.program.Lock.address(escrow=self.address, owner=owner or person),
                        safe=self.safe, target=token_address(person, self.coin)).returned
        self.chain.advance(slots=1)
        return int(returned or 0)


@pytest.fixture
def escrow(chain: LocalChain) -> Escrow:
    chain.set_time(START)
    program = chain.load(Path(__file__).parents[1] / "vote_escrow.py")
    admin = chain.wallet()
    coin = chain.create_mint(admin, 6)
    chain.mint_tokens(coin, admin, admin, 10**12)
    address = program.Escrow.address(mint=coin)
    program.create(payer=admin, mint=coin, safe=token_address(address, coin))
    return Escrow(chain, program, admin, coin, address)


def test_longer_locks_get_more(escrow: Escrow) -> None:
    alice, bob = escrow.person(), escrow.person()
    escrow.lock(alice, 1000, 10)
    escrow.lock(bob, 1000, 30)
    escrow.go_to(1)
    escrow.pay_income(4000)
    with pytest.raises(TransactionFailed, match="send `update` first"):
        escrow.chain.set_time(START + 2 * WEEK)
        escrow.take("claim", alice)
    escrow.update()
    assert escrow.take("claim", alice) == 1000 and escrow.take("claim", bob) == 3000
    assert escrow.take("claim", alice) == 0
    with pytest.raises(TransactionFailed, match="still locked"):
        escrow.take("unlock", alice)
    escrow.go_to(11)
    escrow.take("claim", alice)
    escrow.take("unlock", alice)
    assert escrow.chain.token_balance(escrow.coin, alice) == 10**9 + 1000


def test_income_without_locks_waits(escrow: Escrow) -> None:
    alice = escrow.person()
    escrow.pay_income(500)
    escrow.lock(alice, 7, 1)  # counts from the next week on
    escrow.go_to(2)
    assert escrow.take("claim", alice) == 500
    escrow.pay_income(300)  # nobody
    escrow.take("unlock", alice)
    escrow.go_to(50)
    escrow.lock(alice, 7, 5)
    escrow.go_to(52)
    assert escrow.take("claim", alice) == 300


def test_refused(escrow: Escrow) -> None:
    alice, mallory = escrow.person(), escrow.person()
    for amount, weeks in ((0, 5), (5, 0), (5, 104)):
        with pytest.raises(TransactionFailed, match="for 1 to 103 weeks"):
            escrow.lock(alice, amount, weeks)
    escrow.lock(alice, 5, 103)
    with pytest.raises(TransactionFailed):  # one lock for each person
        escrow.lock(alice, 5, 103)
    escrow.go_to(1)
    with pytest.raises(TransactionFailed, match="not your lock"):
        escrow.take("claim", mallory, owner=alice)
    escrow.pay_income(10)
    escrow.go_to(104)
    with pytest.raises(TransactionFailed, match="claim the income first"):
        escrow.take("unlock", alice)
    escrow.take("claim", alice)
    escrow.take("unlock", alice)


def test_random_weeks(escrow: Escrow) -> None:
    """Claims are the exact shares, rounded down for each week."""
    rng = random.Random(6)
    people = [escrow.person() for _ in range(5)]
    locks: dict[int, tuple[int, int, int, int]] = {}  # amount, first and end week, next claim
    powers: dict[int, int] = {}
    income: dict[int, int] = {}
    week = 0
    carried = 0
    for _ in range(45):
        powers[week] = sum(amount * (end - week) for amount, first, end, _ in locks.values() if first <= week < end)
        income[week] = carried
        for number in rng.sample(range(5), 3):
            person = people[number]
            if number not in locks:
                amount, weeks = rng.randrange(1, 10**6), rng.randrange(1, 25)
                escrow.lock(person, amount, weeks)
                locks[number] = (amount, week + 1, week + 1 + weeks, week + 1)
                continue
            amount, first, end, following = locks[number]
            expected = sum(int(Fraction(income[w] * amount * (end - w), powers[w])) for w in range(following, min(week, end)))
            assert escrow.take("claim", person) == expected
            locks[number] = (amount, first, end, max(week, following))
            if week >= end:
                escrow.take("unlock", person)
                del locks[number]
        paid = rng.choice([0, rng.randrange(10**6)])
        escrow.pay_income(paid)
        income[week] += paid
        carried = income[week] if powers[week] == 0 else 0
        week += 1
        escrow.go_to(week)
    state = escrow.program.Escrow.at(escrow.address)
    assert state.active + state.joining == sum(amount for amount, _, end, _ in locks.values() if end > week)
    assert escrow.chain.token_account(escrow.safe).amount >= sum(amount for amount, *_ in locks.values()) + sum(state.unclaimed)
