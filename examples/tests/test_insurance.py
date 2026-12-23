"""Tests for insurance.py, also with random policies, deposits and reports."""

import random
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol

NOW = 1_800_000_000
DAY = 24 * 3600


class Pool:
    def __init__(self, chain: LocalChain, program: Program) -> None:
        self.chain, self.program, self.reporter = chain, program, chain.wallet()
        program.create_pool(reporter=self.reporter)
        self.address: Address = program.Pool.address(reporter=self.reporter)

    def put_in(self, person: Keypair, amount: int) -> int:
        shares = self.program.put_in(owner=person, pool=self.address, amount=amount).returned
        self.chain.advance(slots=1)
        assert isinstance(shares, int)
        return shares

    def take_out(self, person: Keypair, shares: int) -> int:
        deposit = self.program.Deposit.address(pool=self.address, owner=person)
        amount = self.program.take_out(owner=person, pool=self.address, deposit=deposit, shares=shares).returned
        self.chain.advance(slots=1)
        assert isinstance(amount, int)
        return amount

    def flight(self, person: Keypair, id: int, payout: int, starts_at: int | None = None, flight: str = "LH123") -> Address:
        starts_at = starts_at if starts_at is not None else self.chain.time + DAY
        self.program.insure_flight(owner=person, pool=self.address, id=id, payout=payout, flight=flight, starts_at=starts_at)
        self.chain.advance(slots=1)
        address: Address = self.program.FlightPolicy.address(owner=person, id=id)
        return address

    def rain(self, person: Keypair, id: int, payout: int, needed: int = 20) -> Address:
        start = self.chain.time + DAY
        self.program.insure_rain(owner=person, pool=self.address, id=id, payout=payout, place="Farm", needed=needed,
                                 starts_at=start, ends_at=start + 30 * DAY)
        self.chain.advance(slots=1)
        address: Address = self.program.RainPolicy.address(owner=person, id=id)
        return address

    def report_flight(self, policy: Address, owner: Keypair, minutes: int, reporter: Keypair | None = None) -> bool:
        is_bad = self.program.report_flight(reporter=reporter or self.reporter, pool=self.address, policy=policy,
                                            owner=owner.address, minutes_late=minutes).returned
        self.chain.advance(slots=1)
        assert isinstance(is_bad, bool)
        return is_bad

    def report_rain(self, policy: Address, owner: Keypair, millimeters: int) -> bool:
        is_bad = self.program.report_rain(reporter=self.reporter, pool=self.address, policy=policy, owner=owner.address,
                                          millimeters=millimeters).returned
        self.chain.advance(slots=1)
        assert isinstance(is_bad, bool)
        return is_bad


@pytest.fixture
def pool(chain: LocalChain) -> Pool:
    chain.set_time(NOW)
    return Pool(chain=chain, program=chain.load(Path(__file__).parents[1] / "insurance.py"))


def test_a_late_flight(pool: Pool) -> None:
    ann, bob = pool.chain.wallet(), pool.chain.wallet()
    pool.put_in(person=ann, amount=sol(10))
    policy = pool.flight(person=bob, id=1, payout=sol(5))
    state = pool.program.Pool.at(pool.address)
    assert (state.money, state.promised) == (sol(10.5) + 1, sol(5))
    with pytest.raises(expected_exception=TransactionFailed, match="the flight has not left"):
        pool.report_flight(policy=policy, owner=bob, minutes=200)
    pool.chain.advance(seconds=DAY)
    before = pool.chain.balance(bob)
    assert pool.report_flight(policy=policy, owner=bob, minutes=180)
    assert pool.chain.balance(bob) - before > sol(5), "with the rent of the policy"
    with pytest.raises(TransactionFailed):  # paid only once
        pool.report_flight(policy=policy, owner=bob, minutes=180)


def test_enough_rain(pool: Pool) -> None:
    ann, bob = pool.chain.wallet(), pool.chain.wallet()
    shares = pool.put_in(person=ann, amount=sol(10))
    policies = [pool.rain(person=bob, id=id, payout=sol(4)) for id in (1, 2)]
    pool.chain.advance(seconds=30 * DAY)
    with pytest.raises(expected_exception=TransactionFailed, match="it can still rain"):
        pool.report_rain(policy=policies[0], owner=bob, millimeters=0)
    pool.chain.advance(seconds=2 * DAY)
    assert not pool.report_rain(policy=policies[0], owner=bob, millimeters=20)
    assert pool.report_rain(policy=policies[1], owner=bob, millimeters=19)
    assert abs(pool.take_out(person=ann, shares=shares) - sol(10 + 2 - 4)) < 10


def test_promises_are_covered(pool: Pool) -> None:
    ann, bob = pool.chain.wallet(), pool.chain.wallet()
    shares = pool.put_in(person=ann, amount=sol(10))
    with pytest.raises(expected_exception=TransactionFailed, match="the pool has not enough money"):
        pool.flight(person=bob, id=1, payout=sol(12))
    pool.flight(person=bob, id=1, payout=sol(11))  # with its premium, the pool has 11.1
    with pytest.raises(expected_exception=TransactionFailed, match="the pool has not enough money"):
        pool.take_out(person=ann, shares=shares)
    with pytest.raises(expected_exception=TransactionFailed, match="the pool has not enough money"):
        pool.flight(person=bob, id=2, payout=sol(1))


def test_kinds_do_not_mix(pool: Pool) -> None:
    """Both kinds have the same first fields. A flight that is 19 minutes
    late must not count as 19 millimeters of rain."""
    ann, bob = pool.chain.wallet(), pool.chain.wallet()
    pool.put_in(person=ann, amount=sol(10))
    flight, rain = pool.flight(person=bob, id=1, payout=sol(1)), pool.rain(person=bob, id=1, payout=sol(1))
    pool.chain.advance(seconds=40 * DAY)
    with pytest.raises(TransactionFailed):
        pool.report_rain(policy=flight, owner=bob, millimeters=19)
    with pytest.raises(TransactionFailed):
        pool.report_flight(policy=rain, owner=bob, minutes=999)


def test_who_reports(pool: Pool) -> None:
    ann, mallory = pool.chain.wallet(), pool.chain.wallet()
    pool.put_in(person=ann, amount=sol(10))
    policy = pool.flight(person=mallory, id=1, payout=sol(5))
    other = Pool(chain=pool.chain, program=pool.program)
    pool.chain.advance(seconds=DAY)
    with pytest.raises(expected_exception=TransactionFailed, match="not the reporter"):
        pool.report_flight(policy=policy, owner=mallory, minutes=999, reporter=mallory)
    with pytest.raises(expected_exception=TransactionFailed, match="not the reporter"):
        other.report_flight(policy=policy, owner=mallory, minutes=999)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong owner"):
        pool.report_flight(policy=policy, owner=ann, minutes=999)


def test_wrong_policies(pool: Pool) -> None:
    ann = pool.chain.wallet()
    pool.put_in(person=ann, amount=sol(10))
    now = pool.chain.time
    for starts_at in (now + DAY - 60, now - DAY, now + 364 * DAY):
        with pytest.raises(expected_exception=TransactionFailed, match="too soon, or too late"):
            pool.flight(person=ann, id=1, payout=sol(1), starts_at=starts_at)
    for flight in ("lh123", " LH1", "LH"):
        with pytest.raises(expected_exception=TransactionFailed, match="write the flight like LH123"):
            pool.flight(person=ann, id=1, payout=sol(1), flight=flight)
    with pytest.raises(expected_exception=TransactionFailed, match="insure something"):
        pool.flight(person=ann, id=1, payout=0)


def test_wrong_rain_policies(pool: Pool) -> None:
    ann = pool.chain.wallet()
    pool.put_in(person=ann, amount=sol(10))
    first, last = pool.chain.time + DAY, pool.chain.time + 365 * DAY

    def insure(id: int = 1, payout: int = sol(1), needed: int = 100, starts_at: int = first,
               ends_at: int = last) -> None:
        pool.program.insure_rain(owner=ann, pool=pool.address, id=id, payout=payout, place="Farm", needed=needed,
                                 starts_at=starts_at, ends_at=ends_at)

    with pytest.raises(expected_exception=TransactionFailed, match="insure something"):
        insure(payout=0)
    with pytest.raises(expected_exception=TransactionFailed, match="nowhere rains that much"):
        insure(needed=101)
    for starts_at, ends_at in ((first - 1, last), (first, last + 1), (first, first), (last, first)):
        with pytest.raises(expected_exception=TransactionFailed, match="too soon, or too late"):
            insure(starts_at=starts_at, ends_at=ends_at)
    insure(id=1)
    insure(id=2, ends_at=first + 1)


def test_a_deposit_without_a_share(pool: Pool) -> None:
    """The money would belong to the others."""
    ann, bob = pool.chain.wallet(), pool.chain.wallet()
    with pytest.raises(expected_exception=TransactionFailed, match="too little"):
        pool.put_in(person=ann, amount=0)
    pool.put_in(person=ann, amount=sol(10))
    pool.flight(person=bob, id=1, payout=sol(5))  # the premium makes a share worth more than one lamport
    with pytest.raises(expected_exception=TransactionFailed, match="too little"):
        pool.put_in(person=bob, amount=1)
    assert pool.put_in(person=bob, amount=2) == 1


def test_the_first_deposit_cannot_cheat(pool: Pool) -> None:
    """Money that is sent directly does not change the value of a share."""
    mallory, ann = pool.chain.wallet(), pool.chain.wallet()
    pool.put_in(person=mallory, amount=1)
    pool.chain.transfer(source=mallory, target=pool.address, lamports=sol(10))
    shares = pool.put_in(person=ann, amount=sol(5))
    assert pool.take_out(person=ann, shares=shares) >= sol(5) - 2


@pytest.mark.parametrize(argnames="seed", argvalues=range(3))
def test_random_business(pool: Pool, seed: int) -> None:
    rng = random.Random(seed)
    chain, people = pool.chain, [pool.chain.wallet() for _ in range(3)]
    rent = chain.balance(pool.address)
    shares = dict.fromkeys(range(3), 0)
    policies: list[tuple[str, Address, Keypair]] = []
    for step in range(40):
        i = rng.randrange(3)
        action = rng.choice(["put", "put", "take", "flight", "rain", "report", "report"])
        try:
            if action == "put":
                shares[i] += pool.put_in(person=people[i], amount=rng.randint(a=1, b=sol(5)))
            elif action == "take" and shares[i] > 0:
                amount = rng.randint(a=1, b=shares[i])
                pool.take_out(person=people[i], shares=amount)
                shares[i] -= amount
            elif action == "flight":
                policies.append(("flight", pool.flight(person=people[i], id=step, payout=rng.randint(a=1, b=sol(3))),
                                 people[i]))
            elif action == "rain":
                policies.append(("rain", pool.rain(person=people[i], id=step, payout=rng.randint(a=1, b=sol(3))),
                                 people[i]))
            elif action == "report" and policies:
                chain.advance(seconds=32 * DAY)
                kind, policy, owner = policies.pop(rng.randrange(len(policies)))
                if kind == "flight":
                    pool.report_flight(policy=policy, owner=owner, minutes=rng.choice([0, 179, 180, 500]))
                else:
                    pool.report_rain(policy=policy, owner=owner, millimeters=rng.choice([0, 19, 20, 90]))
        except TransactionFailed as failure:
            assert "the pool has not enough money" in str(failure), failure
            chain.advance(slots=1)
        state = pool.program.Pool.at(pool.address)
        assert chain.balance(pool.address) - rent == state.money >= state.promised
        assert state.shares == sum(shares.values())
        waiting = sum(chain.account(policy) is not None for _, policy, _ in policies)
        assert waiting == len(policies) and (waiting > 0) == (state.promised > 0)
