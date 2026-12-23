"""Tickets for a concert, with numbered seats like ``B12``. Several seats can
be bought at once, as ``"B12, B13"``. Members of a club pay less: they pass
their membership, everybody else leaves it out."""

from typing import Annotated

from suncoil import (
    Address, Init, Max, Mut, Payer, Seed, Signer, account, close_account, i64, instruction,
    mul_div, now, require, transfer_lamports, u8, u64,
)

MAX_SEATS: u8 = 60  # sold for one concert
ROWS: Annotated[str, Max(26)] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"

SeatName = Annotated[str, Max(3)]
Order = Annotated[str, Max(40)]


@account
class Concert:
    host: Address
    title: Annotated[str, Max(32)]
    starts_at: i64
    price: u64
    rows: u8
    row_length: u8
    owners: Annotated[dict[SeatName, Address], Max(MAX_SEATS)]
    inside: Annotated[set[SeatName], Max(MAX_SEATS)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("concert", self.host, self.title)

    def check_seat(self, seat: SeatName) -> None:
        """Every seat has only one name: not ``b1`` or ``B01``."""
        require(2 <= len(seat) <= 3, "write seats like B12")
        row, digits = ROWS.find(seat[0]), seat[1:]
        require(0 <= row < i64(self.rows), "there is no such row")
        require(all("0" <= digit <= "9" for digit in digits) and digits[0] != "0", "write seats like B12")
        number: u64 = 0
        for digit in digits.encode():
            number = number * 10 + u64(digit - 48)
        require(number <= u64(self.row_length), "there is no such seat in the row")


@account
class Membership:
    host: Address
    member: Address
    discount: u8  # percent
    ends_at: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("membership", self.host, self.member)


@instruction
def create_concert(
    host: Payer, concert: Init[Concert], title: Annotated[str, Max(32)], starts_at: i64, price: u64, rows: u8,
    row_length: u8,
) -> None:
    require(1 <= rows <= 26 and 1 <= row_length <= 99, "at most 26 rows of 99 seats")
    require(starts_at > now(), "a concert in the past")
    concert.host = host.key
    concert.title = title
    concert.starts_at = starts_at
    concert.price = price
    concert.rows = rows
    concert.row_length = row_length


@instruction
def add_member(host: Payer, membership: Init[Membership], member: Address, discount: u8, ends_at: i64) -> None:
    require(discount <= 100, "at most 100 %")
    membership.host = host.key
    membership.member = member
    membership.discount = discount
    membership.ends_at = ends_at


@instruction
def buy(
    buyer: Mut[Signer], concert: Mut[Concert], membership: Membership | None, seats: Order, at_most: u64,
) -> u64:
    """Returns the price of all seats together."""
    require(now() < concert.starts_at, "the concert has begun")
    price = concert.price
    if membership is not None:
        require(membership.member == buyer.key and membership.host == concert.host, "not your membership")
        require(now() < membership.ends_at, "your membership has ended")
        price = mul_div(a=price, b=100 - u64(membership.discount), divisor=100)

    names: Annotated[list[Annotated[str, Max(8)]], Max(8)] = seats.split(",")
    total: u64 = 0
    for name in names:
        seat: SeatName = name.strip()  # fails if it is longer
        concert.check_seat(seat)
        require(seat not in concert.owners, "this seat is taken")
        concert.owners[seat] = buyer.key
        total += price
    require(total <= at_most, "too expensive")
    transfer_lamports(source=buyer, target=concert, amount=total)
    return total


@instruction
def give(owner: Signer, concert: Mut[Concert], seat: SeatName, to: Address) -> None:
    require(concert.owners.get(seat) == owner.key, "not your seat")
    require(seat not in concert.inside, "this ticket has been used")
    concert.owners[seat] = to


@instruction
def enter(host: Signer, visitor: Signer, concert: Mut[Concert], seat: SeatName) -> u64:
    """At the door, both sign. Returns how many visitors are inside."""
    require(concert.host == host.key, "not your concert")
    require(concert.owners.get(seat) == visitor.key, "not the visitor's seat")
    require(seat not in concert.inside, "this ticket has been used")
    concert.inside.add(seat)
    return len(concert.inside)


@instruction
def seats_of(concert: Concert, owner: Address) -> Annotated[str, Max(240)]:
    """Like ``A1, B12``, sorted."""
    mine = [seat for seat, other in concert.owners.items() if other == owner]
    mine.sort()
    return ", ".join(mine)


@instruction
def finish(host: Mut[Signer], concert: Mut[Concert]) -> None:
    """The host gets the money when the concert has begun, not before."""
    require(concert.host == host.key, "not your concert")
    require(now() >= concert.starts_at, "wait for the concert")
    close_account(account=concert, target=host)
