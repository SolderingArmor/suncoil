"""A price feed. Several reporters send prices, and the median counts, so one
wrong or dishonest reporter cannot move it. Old prices do not count."""

from typing import Annotated

from suncoil import (
    Address, Init, Max, Mut, Payer, Seed, Signer, account, address_of, emit, event, i64, instruction, now, require, struct,
    u8, u32, u64,
)

MAX_REPORTERS: u32 = 15


@struct
class Report:
    reporter: Address
    price: u64
    reported_at: i64


@account
class Feed:
    admin: Address
    name: Annotated[str, Max(32)]
    max_age: i64  # seconds
    needed: u8  # so many reporters must have sent a price lately
    reports: Annotated[list[Report], Max(MAX_REPORTERS)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("feed", self.admin, self.name)

    def position_of(self, reporter: Address) -> u64:
        for i, report in enumerate(self.reports):
            if report.reporter == reporter:
                return i
        raise LookupError("not a reporter of this feed")

    def fresh_prices(self) -> Annotated[list[u64], Max(MAX_REPORTERS)]:
        """In order, the lowest first."""
        prices: Annotated[list[u64], Max(MAX_REPORTERS)] = []
        for report in self.reports:
            if report.price == 0 or now() - report.reported_at > self.max_age:
                continue
            position: u64 = 0
            while position < len(prices) and prices[position] < report.price:
                position += 1
            prices.insert(position, report.price)
        return prices


@event
class Reported:
    feed: Address
    reporter: Address
    price: u64


@instruction
def create_feed(admin: Payer, feed: Init[Feed], name: Annotated[str, Max(32)], max_age: i64, needed: u8) -> None:
    require(condition=max_age > 0 and needed > 0, message="both limits must be more than 0")
    feed.admin = admin.key
    feed.name = name
    feed.max_age = max_age
    feed.needed = needed


@instruction
def add_reporter(admin: Signer, feed: Mut[Feed], reporter: Address) -> None:
    require(condition=feed.admin == admin.key, message="only the admin")
    for report in feed.reports:
        require(condition=report.reporter != reporter, message="is a reporter already")
    feed.reports.append(Report(reporter=reporter, price=0, reported_at=0))


@instruction
def remove_reporter(admin: Signer, feed: Mut[Feed], reporter: Address) -> None:
    require(condition=feed.admin == admin.key, message="only the admin")
    del feed.reports[feed.position_of(reporter)]


@instruction
def report(reporter: Signer, feed: Mut[Feed], price: u64) -> None:
    require(condition=price > 0, message="a price cannot be 0")
    position = feed.position_of(reporter.key)
    feed.reports[position].price = price
    feed.reports[position].reported_at = now()
    emit(Reported(feed=address_of(feed), reporter=reporter.key, price=price))


@instruction
def price(feed: Feed) -> u64:
    """The median. Other programs call this, and get an error instead of an
    old price."""
    prices = feed.fresh_prices()
    require(condition=len(prices) >= u64(feed.needed), message="not enough fresh prices")
    # With an even number, the lower one of the two in the middle.
    return prices[(len(prices) - 1) // 2]
