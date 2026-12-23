"""A holiday flat that guests book by the night, with dates like
``2027-07-31``. Weekends cost more. The money stays here until the guests
arrive, and those who cancel early get it back."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Exactly, Init, Max, Mut, Payer, Seed, Signer, account, i64, instruction, now, require, struct,
    transfer_lamports, u8, u64,
)

DAY: i64 = 24 * 60 * 60
CHECK_IN: i64 = 15 * 60 * 60  # at 15:00 UTC
FREE_UNTIL: i64 = 7  # days before the arrival; later, half of the price is lost
MONTHS: Annotated[list[u8], Exactly(12)] = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]

Date = Annotated[str, Max(10)]


@struct
class Booking:
    guest: Address
    first: i64  # days since 1970
    nights: i64
    paid: u64

    @property
    def last(self) -> i64:
        """The day of leaving; the next guests may arrive."""
        return self.first + self.nights


@account
class Flat:
    owner: Address
    name: Annotated[str, Max(32)]
    price: u64
    weekend_price: u64  # for the nights after Friday and Saturday
    bookings: Annotated[list[Booking], Max(40)]  # sorted by the first night

    def seeds(self) -> tuple[Seed, ...]:
        return ("flat", self.owner, self.name)

    def price_of(self, first: i64, nights: i64) -> u64:
        total: u64 = 0
        for day in range(first, first + nights):
            weekday = (day + 3) % 7  # day 0 was a Thursday; 0 is a Monday
            total += self.weekend_price if weekday in (4, 5) else self.price
        return total


def is_leap(year: i64) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def days_in(year: i64, month: i64) -> i64:
    return 29 if month == 2 and is_leap(year) else i64(MONTHS[u64(month - 1)])


def days_before(year: i64) -> i64:
    """Days from 1970 to the first day of the year."""
    earlier = year - 1
    return (year - 1970) * 365 + (earlier // 4 - earlier // 100 + earlier // 400) - 477


def day_of(date: Date) -> i64:
    """``1970-01-02`` is 1."""
    parts = date.split("-")
    require(condition=len(date) == 10 and [len(part) for part in parts] == [4, 2, 2],
            message="write dates like 2027-07-31")
    require(condition=all(part.isdigit() for part in parts), message="write dates like 2027-07-31")
    year, month, day = i64(parts[0]), i64(parts[1]), i64(parts[2])
    require(condition=year >= 1970 and 1 <= month <= 12 and 1 <= day <= days_in(year=year, month=month),
            message="there is no such day")
    return days_before(year) + sum(days_in(year=year, month=earlier) for earlier in range(1, month)) + day - 1


def date_of(day: i64) -> Date:
    year = 1970 + day // 366
    while days_before(year + 1) <= day:
        year += 1
    left = day - days_before(year)
    month: i64 = 1
    while left >= days_in(year=year, month=month):
        left -= days_in(year=year, month=month)
        month += 1
    return f"{year}-{month:02}-{left + 1:02}"


@instruction
def offer(owner: Payer, flat: Init[Flat], name: Annotated[str, Max(32)], price: u64, weekend_price: u64) -> None:
    flat.owner = owner.key
    flat.name = name
    flat.price = price
    flat.weekend_price = weekend_price


@instruction
def change_price(owner: Signer, flat: Mut[Flat], price: u64, weekend_price: u64) -> None:
    require(condition=flat.owner == owner.key, message="not your flat")
    flat.price, flat.weekend_price = price, weekend_price


@instruction
def book(guest: Mut[Signer], flat: Mut[Flat], arrival: Date, nights: u8, at_most: u64) -> Date:
    """Returns the day of leaving."""
    first = day_of(arrival)
    require(condition=now() < first * DAY + CHECK_IN and first <= now() // DAY + 365,
            message="in the past, or too far away")
    require(condition=1 <= nights <= 28, message="one night to four weeks")
    new = Booking(guest=guest.key, first=first, nights=i64(nights), paid=flat.price_of(first=first, nights=i64(nights)))
    require(condition=new.paid <= at_most, message="the price has changed")
    require(condition=all(new.last <= other.first or other.last <= new.first for other in flat.bookings),
            message="not free")
    flat.bookings.append(new)
    flat.bookings.sort(key=lambda booking: booking.first)
    transfer_lamports(source=guest, target=flat, amount=new.paid)
    return date_of(new.last)


def take(flat: Mut[Flat], first: i64) -> Booking:
    """Removes a booking from the list."""
    for i, booking in enumerate(flat.bookings):
        if booking.first == first:
            return flat.bookings.pop(i)
    raise ValueError("there is no such booking")


@instruction
def cancel(guest: Mut[Signer], flat: Mut[Flat], owner: Mut[AnyAccount], arrival: Date) -> u64:
    """Returns what the guest gets back."""
    booking = take(flat=flat, first=day_of(arrival))
    require(condition=booking.guest == guest.key and flat.owner == owner.key, message="not your booking")
    today = now() // DAY
    require(condition=now() < booking.first * DAY + CHECK_IN, message="too late")
    back = booking.paid if booking.first - today >= FREE_UNTIL else booking.paid // 2
    transfer_lamports(source=flat, target=guest, amount=back)
    transfer_lamports(source=flat, target=owner, amount=booking.paid - back)
    return back


@instruction
def refuse(owner: Signer, flat: Mut[Flat], guest: Mut[AnyAccount], arrival: Date) -> None:
    """The owner cancels; the guest gets everything back."""
    booking = take(flat=flat, first=day_of(arrival))
    require(condition=flat.owner == owner.key and booking.guest == guest.key, message="not your flat, or another guest")
    require(condition=now() < booking.first * DAY + CHECK_IN, message="too late")
    transfer_lamports(source=flat, target=guest, amount=booking.paid)


@instruction
def collect(owner: Mut[Signer], flat: Mut[Flat]) -> u64:
    """Pays the owner for all guests who have arrived."""
    require(condition=flat.owner == owner.key, message="not your flat")
    total: u64 = 0
    for booking in flat.bookings:
        if booking.first * DAY + CHECK_IN <= now():
            total += booking.paid
            booking.paid = 0  # it is kept until the last night, so that the calendar is right
    while flat.bookings and flat.bookings[0].last * DAY <= now():
        flat.bookings.pop(0)
    transfer_lamports(source=flat, target=owner, amount=total)
    return total


@instruction
def calendar(flat: Flat, month: Annotated[str, Max(7)]) -> Annotated[str, Max(31)]:
    """One letter for each night of a month like ``2027-07``: ``x`` is taken."""
    first = day_of(month + "-01")
    year, number = i64(month[:4]), i64(month[5:])
    nights: Annotated[list[Annotated[str, Max(1)]], Max(31)] = [
        "x" if any(booking.first <= night < booking.last for booking in flat.bookings) else "."
        for night in range(first, first + days_in(year=year, month=number))
    ]
    return "".join(nights)
