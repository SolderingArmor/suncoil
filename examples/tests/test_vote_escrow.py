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
        return token_address(owner=self.address, mint=self.coin)

    def person(self, amount: int = 10**9) -> Keypair:
        person = self.chain.wallet()
        self.chain.mint_tokens(mint=self.coin, owner=person, authority=self.admin, amount=amount)
        return person

    def go_to(self, week: int) -> None:
        self.chain.set_time(START + week * WEEK + 5)
        self.update()

    def update(self) -> None:
        while self.program.update(escrow=self.address).returned:
            self.chain.advance(slots=1)
        self.chain.advance(slots=1)

    def lock(self, person: Keypair, amount: int, weeks: int) -> None:
        self.program.lock(owner=person, escrow=self.address, source=token_address(owner=person, mint=self.coin),
                          safe=self.safe,
                          amount=amount, weeks=weeks)
        self.chain.advance(slots=1)

    def pay_income(self, amount: int) -> None:
        self.program.pay_income(payer=self.admin, escrow=self.address,
                                source=token_address(owner=self.admin, mint=self.coin),
                                safe=self.safe, amount=amount)
        self.chain.advance(slots=1)

    def take(self, name: str, person: Keypair, owner: Keypair | None = None) -> int:
        call = getattr(self.program, name)
        returned = call(owner=person, escrow=self.address, lock=self.program.Lock.address(escrow=self.address, owner=owner or person),
                        safe=self.safe, target=token_address(owner=person, mint=self.coin)).returned
        self.chain.advance(slots=1)
        return int(returned or 0)


@pytest.fixture
def escrow(chain: LocalChain) -> Escrow:
    chain.set_time(START)
    program = chain.load(Path(__file__).parents[1] / "vote_escrow.py")
    admin = chain.wallet()
    coin = chain.create_mint(authority=admin, decimals=6)
    chain.mint_tokens(mint=coin, owner=admin, authority=admin, amount=10**12)
    address = program.Escrow.address(mint=coin)
    program.create(payer=admin, mint=coin, safe=token_address(owner=address, mint=coin))
    return Escrow(chain=chain, program=program, admin=admin, coin=coin, address=address)


def test_longer_locks_get_more(escrow: Escrow) -> None:
    alice, bob = escrow.person(), escrow.person()
    escrow.lock(person=alice, amount=1000, weeks=10)
    escrow.lock(person=bob, amount=1000, weeks=30)
    escrow.go_to(1)
    escrow.pay_income(4000)
    with pytest.raises(expected_exception=TransactionFailed, match="send `update` first"):
        escrow.chain.set_time(START + 2 * WEEK)
        escrow.take(name="claim", person=alice)
    escrow.update()
    assert escrow.take(name="claim", person=alice) == 1000 and escrow.take(name="claim", person=bob) == 3000
    assert escrow.take(name="claim", person=alice) == 0
    with pytest.raises(expected_exception=TransactionFailed, match="still locked"):
        escrow.take(name="unlock", person=alice)
    escrow.go_to(11)
    escrow.take(name="claim", person=alice)
    escrow.take(name="unlock", person=alice)
    assert escrow.chain.token_balance(mint=escrow.coin, owner=alice) == 10**9 + 1000


def test_income_without_locks_waits(escrow: Escrow) -> None:
    alice = escrow.person()
    escrow.pay_income(500)
    escrow.lock(person=alice, amount=7, weeks=1)  # counts from the next week on
    escrow.go_to(2)
    assert escrow.take(name="claim", person=alice) == 500
    escrow.pay_income(300)  # nobody
    escrow.take(name="unlock", person=alice)
    escrow.go_to(50)
    escrow.lock(person=alice, amount=7, weeks=5)
    escrow.go_to(52)
    assert escrow.take(name="claim", person=alice) == 300


def test_refused(escrow: Escrow) -> None:
    alice, mallory = escrow.person(), escrow.person()
    for amount, weeks in ((0, 5), (5, 0), (5, 104)):
        with pytest.raises(expected_exception=TransactionFailed, match="for 1 to 103 weeks"):
            escrow.lock(person=alice, amount=amount, weeks=weeks)
    escrow.lock(person=alice, amount=5, weeks=103)
    with pytest.raises(TransactionFailed):  # one lock for each person
        escrow.lock(person=alice, amount=5, weeks=103)
    escrow.go_to(1)
    with pytest.raises(expected_exception=TransactionFailed, match="not your lock"):
        escrow.take(name="claim", person=mallory, owner=alice)
    escrow.pay_income(10)
    escrow.go_to(104)
    with pytest.raises(expected_exception=TransactionFailed, match="claim the income first"):
        escrow.take(name="unlock", person=alice)
    escrow.take(name="claim", person=alice)
    escrow.take(name="unlock", person=alice)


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
        for number in rng.sample(population=range(5), k=3):
            person = people[number]
            if number not in locks:
                amount, weeks = rng.randrange(start=1, stop=10**6), rng.randrange(start=1, stop=25)
                escrow.lock(person=person, amount=amount, weeks=weeks)
                locks[number] = (amount, week + 1, week + 1 + weeks, week + 1)
                continue
            amount, first, end, following = locks[number]
            expected = sum(int(Fraction(numerator=income[w] * amount * (end - w), denominator=powers[w]))
                           for w in range(following, min(week, end)))
            assert escrow.take(name="claim", person=person) == expected
            locks[number] = (amount, first, end, max(week, following))
            if week >= end:
                escrow.take(name="unlock", person=person)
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
