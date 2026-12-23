"""Tests for booking.py: dates against Python's calendar, and random guests."""

import random
from datetime import date, timedelta
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed

DAY = 24 * 3600
TODAY = date(2027, 6, 30)
EPOCH = date(1970, 1, 1)
PRICE, WEEKEND = 100_000_000, 150_000_001


def price_of(first: date, nights: int) -> int:
    return sum(WEEKEND if (first + timedelta(day)).weekday() in (4, 5) else PRICE for day in range(nights))


class Flat:
    def __init__(self, chain: LocalChain, program: Program) -> None:
        self.chain, self.program, self.owner = chain, program, chain.wallet()
        self.go_to(TODAY)
        program.offer(owner=self.owner, name="Sea view", price=PRICE, weekend_price=WEEKEND)
        self.address: Address = program.Flat.address(owner=self.owner, name="Sea view")
        self.empty = chain.balance(self.address)

    def go_to(self, day: date, hour: int = 0) -> None:
        self.chain.set_time((day - EPOCH).days * DAY + hour * 3600)
        self.chain.advance(slots=1)

    def book(self, guest: Keypair, first: date | str, nights: int, at_most: int = 2**63) -> str:
        receipt = self.program.book(guest=guest, flat=self.address, arrival=str(first), nights=nights, at_most=at_most)
        self.chain.advance(slots=1)
        return str(receipt.returned)

    def cancel(self, guest: Keypair, first: date) -> int:
        returned = self.program.cancel(guest=guest, flat=self.address, owner=self.owner.address, arrival=str(first)).returned
        self.chain.advance(slots=1)
        return int(returned)

    def collect(self) -> int:
        returned = self.program.collect(owner=self.owner, flat=self.address).returned
        self.chain.advance(slots=1)
        return int(returned)

    def held(self) -> int:
        return self.chain.balance(self.address) - self.empty


@pytest.fixture
def flat(chain: LocalChain) -> Flat:
    return Flat(chain, chain.load(Path(__file__).parents[1] / "booking.py"))


def test_a_holiday(flat: Flat) -> None:
    ann = flat.chain.wallet()
    assert flat.book(ann, "2027-07-29", 5) == "2027-08-03"
    assert flat.held() == price_of(date(2027, 7, 29), 5) == 3 * PRICE + 2 * WEEKEND
    assert flat.program.calendar(flat=flat.address, month="2027-07").returned == "." * 28 + "xxx"
    assert flat.program.calendar(flat=flat.address, month="2027-08").returned == "xx" + "." * 29
    assert flat.collect() == 0
    flat.go_to(date(2027, 7, 29), 15)
    with pytest.raises(TransactionFailed, match="too late"):
        flat.cancel(ann, date(2027, 7, 29))
    assert flat.collect() == 3 * PRICE + 2 * WEEKEND
    assert flat.collect() == 0
    assert len(flat.program.Flat.at(flat.address).bookings) == 1, "still there"
    flat.go_to(date(2027, 8, 3))
    flat.collect()
    assert flat.program.Flat.at(flat.address).bookings == []


@pytest.mark.parametrize("year", [1970, 1999, 2000, 2027, 2028, 2099, 2100, 2101, 2400, 9998])
def test_every_kind_of_year(flat: Flat, year: int) -> None:
    rng, ann = random.Random(year), flat.chain.wallet()
    for first in [date(year, 2, 27), date(year, 12, 30), date(year, 3, 1), date(year, 1, 1) + timedelta(rng.randrange(365))]:
        flat.go_to(first)
        nights = rng.randint(1, 28)
        assert flat.book(ann, first, nights) == str(first + timedelta(nights))
        flat.program.refuse(owner=flat.owner, flat=flat.address, guest=ann.address, arrival=str(first))


def test_wrong_dates(flat: Flat) -> None:
    ann = flat.chain.wallet()
    for wrong in ("2027-7-31", "27-07-31", "2027/07/31", "2027-07-3a", "", "2027-0731-", "-027-07-31", "20 7-07-31"):
        with pytest.raises(TransactionFailed, match="write dates like"):
            flat.book(ann, wrong, 1)
    for wrong in ("2027-02-29", "2027-13-01", "2027-00-10", "2027-07-00", "2027-09-31", "1969-12-31"):
        with pytest.raises(TransactionFailed, match="there is no such day"):
            flat.book(ann, wrong, 1)
    for wrong in ("2027-06-29", "2028-07-01"):
        with pytest.raises(TransactionFailed, match="in the past, or too far away"):
            flat.book(ann, wrong, 1)
    for nights in (0, 29):
        with pytest.raises(TransactionFailed, match="one night to four weeks"):
            flat.book(ann, "2027-07-31", nights)


def test_cancelling(flat: Flat) -> None:
    ann, mallory = flat.chain.wallet(), flat.chain.wallet()
    early, late = date(2027, 7, 7), date(2027, 7, 6)
    flat.book(ann, early, 1)
    flat.book(ann, late, 1)
    with pytest.raises(TransactionFailed, match="not your booking"):
        flat.cancel(mallory, early)
    with pytest.raises(TransactionFailed, match="there is no such booking"):
        flat.cancel(ann, date(2027, 7, 8))
    before = flat.chain.balance(flat.owner)
    assert flat.cancel(ann, early) == PRICE
    assert flat.cancel(ann, late) == PRICE // 2
    assert flat.chain.balance(flat.owner) == before + PRICE - PRICE // 2
    assert flat.held() == 0


def test_rights_and_prices(flat: Flat) -> None:
    ann, mallory, program = flat.chain.wallet(), flat.chain.wallet(), flat.program
    program.change_price(owner=flat.owner, flat=flat.address, price=2 * PRICE, weekend_price=WEEKEND)
    with pytest.raises(TransactionFailed, match="the price has changed"):
        flat.book(ann, "2027-07-01", 1, at_most=PRICE)
    flat.book(ann, "2027-07-01", 1)
    with pytest.raises(TransactionFailed, match="not your flat"):
        program.change_price(owner=mallory, flat=flat.address, price=1, weekend_price=1)
    with pytest.raises(TransactionFailed, match="not your flat"):
        program.collect(owner=mallory, flat=flat.address)
    with pytest.raises(TransactionFailed, match="not your flat"):
        program.refuse(owner=mallory, flat=flat.address, guest=ann.address, arrival="2027-07-01")
    with pytest.raises(TransactionFailed, match="another guest"):  # sends the money to a friend
        program.refuse(owner=flat.owner, flat=flat.address, guest=mallory.address, arrival="2027-07-01")
    with pytest.raises(TransactionFailed, match="not your booking"):
        program.cancel(guest=ann, flat=flat.address, owner=mallory.address, arrival="2027-07-01")


@pytest.mark.parametrize("seed", range(5))
def test_random_guests(flat: Flat, seed: int) -> None:
    """The nights and the money always agree with a simple list of nights."""
    rng = random.Random(seed)
    guests = [flat.chain.wallet() for _ in range(3)]
    nights_of: dict[date, tuple[Keypair, int, int]] = {}  # arrival: guest, nights, what is held
    day = TODAY
    for _ in range(60):
        action, first, guest = rng.random(), day + timedelta(rng.randrange(40)), rng.choice(guests)
        if action < 0.6:
            nights = rng.randint(1, 8)
            taken = {start + timedelta(i) for start, (_, count, _) in nights_of.items() for i in range(count)}
            is_free = not taken & {first + timedelta(i) for i in range(nights)}
            if is_free and len(nights_of) < 40:
                assert flat.book(guest, first, nights) == str(first + timedelta(nights))
                nights_of[first] = guest, nights, price_of(first, nights)
            else:
                with pytest.raises(TransactionFailed, match="not free"):
                    flat.book(guest, first, nights)
        elif action < 0.75 and nights_of:
            first = rng.choice(list(nights_of))
            guest, _, paid = nights_of[first]
            if first >= day:  # it is midnight
                assert flat.cancel(guest, first) == (paid if (first - day).days >= 7 else paid // 2)
                del nights_of[first]
            else:
                with pytest.raises(TransactionFailed, match="too late"):
                    flat.cancel(guest, first)
        elif action < 0.9:
            day += timedelta(rng.randint(1, 5))
            flat.go_to(day)
        else:
            assert flat.collect() == sum(paid for first, (_, _, paid) in nights_of.items() if first < day)
            nights_of = {first: (guest, nights, 0 if first < day else paid) for first, (guest, nights, paid) in nights_of.items()
                         if first + timedelta(nights) > day}
        assert flat.held() == sum(paid for _, _, paid in nights_of.values())


def test_the_owner_cannot_refuse_guests_who_have_arrived(flat: Flat) -> None:
    ann, arrival = flat.chain.wallet(), date(2027, 7, 1)
    flat.book(guest=ann, first=arrival, nights=2)
    refusal = {"owner": flat.owner, "flat": flat.address, "guest": ann.address, "arrival": str(arrival)}
    check_in = (arrival - EPOCH).days * DAY + 15 * 3600
    flat.chain.set_time(check_in - 1)
    flat.program.refuse.simulate(**refusal)
    flat.chain.set_time(check_in)
    with pytest.raises(TransactionFailed, match="too late"):
        flat.program.refuse(**refusal)
