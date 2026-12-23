"""Tests for shared_expenses.py, also with random expenses and payments."""

import random
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol


class Trip:
    def __init__(self, chain: LocalChain, program: Program, size: int = 4) -> None:
        self.chain, self.program = chain, program
        self.people = [chain.wallet() for _ in range(size)]
        self.host = self.people[0]
        program.start(host=self.host, name="Lisbon", friends={p.address for p in self.people[1:]})
        self.address: Address = program.Trip.address(host=self.host, name="Lisbon")

    def spend(self, payer: Keypair, amount: int, friends: list[Keypair]) -> None:
        self.program.spend(payer=payer, trip=self.address, what="food", amount=amount,
                           friends={friend.address for friend in friends})
        self.chain.advance(slots=1)

    def settle(self, debtor: Keypair, creditor: Address, amount: int) -> None:
        self.program.settle(debtor=debtor, trip=self.address, creditor=creditor, amount=amount)
        self.chain.advance(slots=1)

    def balances(self) -> list[int]:
        found = self.program.Trip.at(self.address).balances
        return [found[person.address] for person in self.people]


@pytest.fixture
def trip(chain: LocalChain) -> Trip:
    return Trip(chain=chain, program=chain.load(Path(__file__).parents[1] / "shared_expenses.py"))


def test_a_trip(trip: Trip) -> None:
    ann, bob, carol, dave = trip.people
    trip.spend(payer=ann, amount=sol(4), friends=trip.people)
    assert trip.balances() == [sol(3), -sol(1), -sol(1), -sol(1)]
    trip.spend(payer=bob, amount=sol(2), friends=[carol, dave])  # for others only
    assert trip.balances() == [sol(3), sol(1), -sol(2), -sol(2)]
    payment = trip.program.next_payment(trip=trip.address).returned
    assert payment.creditor == ann.address and payment.debtor in (carol.address, dave.address) and payment.amount == sol(2)
    with pytest.raises(expected_exception=TransactionFailed, match="somebody still owes"):
        trip.program.end(host=ann, trip=trip.address)
    before = trip.chain.balance(ann)
    trip.settle(debtor=carol, creditor=ann.address, amount=sol(2))
    assert trip.chain.balance(ann) - before == sol(2)
    trip.settle(debtor=dave, creditor=ann.address, amount=sol(1))
    trip.settle(debtor=dave, creditor=bob.address, amount=sol(1))
    assert trip.balances() == [0, 0, 0, 0]
    trip.program.end(host=ann, trip=trip.address)
    assert not trip.program.Trip.exists(host=ann, name="Lisbon")


def test_wrong_expenses(trip: Trip) -> None:
    ann, bob, *_ = trip.people
    stranger = trip.chain.wallet()
    for payer, amount, friends, message in [
        (stranger, 5, [ann], "not on this trip"), (ann, 5, [stranger], "not on this trip"),
        (ann, 0, [bob], "nothing to share"), (ann, 5, [], "nothing to share"),
    ]:
        with pytest.raises(expected_exception=TransactionFailed, match=message):
            trip.spend(payer=payer, amount=amount, friends=friends)
    with pytest.raises(TransactionFailed):  # more than an i64
        trip.spend(payer=ann, amount=2**63, friends=[bob])


def test_wrong_payments(trip: Trip) -> None:
    ann, bob, carol, _ = trip.people
    trip.spend(payer=ann, amount=100, friends=[bob])
    for debtor, creditor, amount in [(bob, ann, 101), (bob, ann, 0), (bob, carol, 1), (carol, ann, 1), (ann, bob, 1),
                                     (trip.chain.wallet(), ann, 1), (bob, ann, 2**64 - 1)]:
        with pytest.raises(expected_exception=TransactionFailed,
                           match="more than is owed|could not|too large|overflow|does not fit"):
            trip.settle(debtor=debtor, creditor=creditor.address, amount=amount)
    assert trip.balances() == [100, -100, 0, 0]


def test_who_may_change_the_trip(trip: Trip) -> None:
    ann, bob, *_ = trip.people
    new = trip.chain.wallet()
    with pytest.raises(expected_exception=TransactionFailed, match="only the host"):
        trip.program.add_friend(host=bob, trip=trip.address, friend=new.address)
    trip.spend(payer=ann, amount=100, friends=[bob])
    trip.program.add_friend(host=ann, trip=trip.address, friend=bob.address)  # keeps the balance
    assert trip.balances() == [100, -100, 0, 0]
    trip.program.add_friend(host=ann, trip=trip.address, friend=new.address)
    trip.spend(payer=new, amount=7, friends=[new, ann])
    with pytest.raises(expected_exception=TransactionFailed, match="only the host"):
        trip.program.end(host=bob, trip=trip.address)


@pytest.mark.parametrize(argnames="seed", argvalues=range(4))
def test_random_trips(chain: LocalChain, seed: int) -> None:
    """`next_payment` always ends all debts, in fewer steps than friends."""
    rng = random.Random(seed)
    size = rng.randint(a=2, b=10)
    trip = Trip(chain=chain, program=chain.load(Path(__file__).parents[1] / "shared_expenses.py"), size=size)
    expected = dict.fromkeys((person.address for person in trip.people), 0)
    for _ in range(12):
        payer, friends = rng.choice(trip.people), rng.sample(population=trip.people, k=rng.randint(a=1, b=size))
        amount = rng.randint(a=1, b=10**6)
        trip.spend(payer=payer, amount=amount, friends=friends)
        share, rest = divmod(amount, len(friends))
        for friend in friends:
            expected[friend.address] -= share
        expected[payer.address] += amount - rest
        balances = trip.program.Trip.at(trip.address).balances
        # The rest is on one of the friends; the payer gets it back.
        assert sum(balances.values()) == 0
        assert sum(abs(balances[person] - expected[person]) for person in expected) <= 2 * rest
        expected = dict(balances)
    keys = {person.address: person for person in trip.people}
    for _ in range(size - 1):
        payment = trip.program.next_payment(trip=trip.address).returned
        chain.advance(slots=1)
        if payment.amount == 0:
            break
        trip.settle(debtor=keys[payment.debtor], creditor=payment.creditor, amount=payment.amount)
    assert trip.balances() == [0] * size
