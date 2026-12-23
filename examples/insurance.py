"""Insurance that pays by itself. Everybody can put SOL into the pool and earn
the premiums. There are two kinds of policies, for late flights and for too
little rain; what they share comes from one class. The pool never promises
more than it has, which a `with` block makes sure of."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, ClassVar

from suncoil import (
    Address, AnyAccount, Init, InitIfNeeded, Max, Mut, Payer, Seed, Signer, account, address_of, close_account, i64,
    instruction, mul_div, now, require, transfer_lamports, u16, u64,
)

DAY: i64 = 24 * 60 * 60


@account
class Pool:
    reporter: Address  # tells what happened
    money: u64
    promised: u64
    shares: u64  # of everybody who put money in

    def seeds(self) -> tuple[Seed, ...]:
        return ("pool", self.reporter)

    @property
    def free(self) -> u64:
        return self.money - self.promised


@account
class Deposit:
    pool: Address
    owner: Address
    shares: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("deposit", self.pool, self.owner)


@account
class Policy:
    """What every kind of policy has. No account has just this type."""

    RATE: ClassVar[u64] = 0  # of the premium, in percent of the payout

    pool: Address
    owner: Address
    id: u64
    payout: u64
    starts_at: i64
    ends_at: i64

    @classmethod
    def premium(cls, payout: u64) -> u64:
        return mul_div(a=payout, b=cls.RATE, divisor=100) + 1

    def sign(self, pool: Address, payout: u64, starts_at: i64, ends_at: i64) -> None:
        require(condition=payout > 0, message="insure something")
        # Nobody insures what they can already see coming.
        require(condition=now() + DAY <= starts_at < ends_at <= now() + 365 * DAY, message="too soon, or too late")
        self.pool = pool
        self.payout = payout
        self.starts_at = starts_at
        self.ends_at = ends_at


@account
class FlightPolicy(Policy):
    RATE: ClassVar[u64] = 10
    LATE: ClassVar[u16] = 180  # minutes

    flight: Annotated[str, Max(8)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("flight", self.owner, self.id)

    def is_bad(self, minutes_late: u16) -> bool:
        return minutes_late >= FlightPolicy.LATE


@account
class RainPolicy(Policy):
    RATE: ClassVar[u64] = 25

    place: Annotated[str, Max(32)]
    needed: u16  # millimeters

    def seeds(self) -> tuple[Seed, ...]:
        return ("rain", self.owner, self.id)

    def is_bad(self, millimeters: u16) -> bool:
        return millimeters < self.needed


@contextmanager
def covered(pool: Mut[Pool]) -> Iterator[None]:
    """After the block, the pool can still keep all of its promises."""
    yield
    require(condition=pool.promised <= pool.money, message="the pool has not enough money")


@instruction
def create_pool(reporter: Payer, pool: Init[Pool]) -> None:
    pool.reporter = reporter.key


@instruction
def put_in(owner: Payer, pool: Mut[Pool], deposit: InitIfNeeded[Deposit], amount: u64) -> u64:
    """Returns the new shares."""
    deposit.pool = address_of(pool)
    deposit.owner = owner.key
    # The extra one keeps the first depositor from cheating the second.
    shares = mul_div(a=amount, b=pool.shares + 1, divisor=pool.money + 1)
    require(condition=shares > 0, message="too little")
    pool.money += amount
    pool.shares += shares
    deposit.shares += shares
    transfer_lamports(source=owner, target=pool, amount=amount)
    return shares


@instruction
def take_out(owner: Mut[Signer], pool: Mut[Pool], deposit: Mut[Deposit], shares: u64) -> u64:
    require(condition=deposit.owner == owner.key and deposit.pool == address_of(pool), message="not your deposit")
    amount = mul_div(a=shares, b=pool.money + 1, divisor=pool.shares + 1)
    with covered(pool):
        deposit.shares -= shares
        pool.shares -= shares
        pool.money -= amount
    transfer_lamports(source=pool, target=owner, amount=amount)
    return amount


def pay_premium(owner: Mut[Signer], pool: Mut[Pool], payout: u64, premium: u64) -> None:
    with covered(pool):
        pool.promised += payout
        pool.money += premium
    transfer_lamports(source=owner, target=pool, amount=premium)


@instruction
def insure_flight(
    owner: Payer, pool: Mut[Pool], policy: Init[FlightPolicy], id: u64, payout: u64, flight: Annotated[str, Max(8)],
    starts_at: i64,
) -> None:
    require(condition=flight == flight.strip().upper() and len(flight) >= 3, message="write the flight like LH123")
    policy.owner = owner.key
    policy.id = id
    policy.sign(pool=address_of(pool), payout=payout, starts_at=starts_at, ends_at=starts_at + 2 * DAY)
    policy.flight = flight
    pay_premium(owner=owner, pool=pool, payout=payout, premium=FlightPolicy.premium(payout))


@instruction
def insure_rain(
    owner: Payer, pool: Mut[Pool], policy: Init[RainPolicy], id: u64, payout: u64, place: Annotated[str, Max(32)],
    needed: u16, starts_at: i64, ends_at: i64,
) -> None:
    require(condition=needed <= 100, message="nowhere rains that much")
    policy.owner = owner.key
    policy.id = id
    policy.sign(pool=address_of(pool), payout=payout, starts_at=starts_at, ends_at=ends_at)
    policy.place = place
    policy.needed = needed
    pay_premium(owner=owner, pool=pool, payout=payout, premium=RainPolicy.premium(payout))


def finish(pool: Mut[Pool], owner: Mut[AnyAccount], payout: u64, is_bad: bool) -> None:
    with covered(pool):
        pool.promised -= payout
        if is_bad:
            pool.money -= payout
    if is_bad:
        transfer_lamports(source=pool, target=owner, amount=payout)


@instruction
def report_flight(
    reporter: Signer, pool: Mut[Pool], policy: Mut[FlightPolicy], owner: Mut[AnyAccount], minutes_late: u16,
) -> bool:
    require(condition=pool.reporter == reporter.key and policy.pool == address_of(pool), message="not the reporter")
    require(condition=policy.owner == owner.key, message="wrong owner")
    require(condition=now() >= policy.starts_at, message="the flight has not left")
    is_bad = policy.is_bad(minutes_late)
    finish(pool=pool, owner=owner, payout=policy.payout, is_bad=is_bad)
    close_account(account=policy, target=owner)
    return is_bad


@instruction
def report_rain(
    reporter: Signer, pool: Mut[Pool], policy: Mut[RainPolicy], owner: Mut[AnyAccount], millimeters: u16,
) -> bool:
    require(condition=pool.reporter == reporter.key and policy.pool == address_of(pool), message="not the reporter")
    require(condition=policy.owner == owner.key, message="wrong owner")
    require(condition=now() >= policy.ends_at, message="it can still rain")
    is_bad = policy.is_bad(millimeters)
    finish(pool=pool, owner=owner, payout=policy.payout, is_bad=is_bad)
    close_account(account=policy, target=owner)
    return is_bad
