"""Tests for tickets.py: 26 rows of 12 seats, a ticket costs 1 SOL."""

from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol

NOW = 1_800_000_000
DAY = 24 * 3600


class Concert:
    def __init__(self, chain: LocalChain, program: Program) -> None:
        self.chain, self.program, self.host = chain, program, chain.wallet()
        program.create_concert(host=self.host, title="Mozart", starts_at=NOW + DAY, price=sol(1), rows=20, row_length=12)
        self.address: Address = program.Concert.address(host=self.host, title="Mozart")

    def buy(self, buyer: Keypair, seats: str, membership: Address | None = None, at_most: int = sol(50)) -> int:
        price = self.program.buy(buyer=buyer, concert=self.address, membership=membership, seats=seats, at_most=at_most).returned
        self.chain.advance(slots=1)
        assert isinstance(price, int)
        return price

    def member(self, member: Keypair, discount: int, host: Keypair | None = None, days: int = 30) -> Address:
        host = host or self.host
        self.program.add_member(host=host, member=member.address, discount=discount, ends_at=NOW + days * DAY)
        address: Address = self.program.Membership.address(host=host, member=member)
        return address

    def enter(self, visitor: Keypair, seat: str) -> int:
        inside = self.program.enter(host=self.host, visitor=visitor, concert=self.address, seat=seat).returned
        self.chain.advance(slots=1)
        assert isinstance(inside, int)
        return inside

    def seats(self, owner: Keypair) -> str:
        return str(self.program.seats_of(concert=self.address, owner=owner.address).returned)


@pytest.fixture
def concert(chain: LocalChain) -> Concert:
    chain.set_time(NOW)
    return Concert(chain=chain, program=chain.load(Path(__file__).parents[1] / "tickets.py"))


def test_buying_seats(concert: Concert) -> None:
    ann, bob = concert.chain.wallet(), concert.chain.wallet()
    assert concert.buy(buyer=ann, seats="B12, A1,C3 ") == sol(3)
    assert concert.buy(buyer=bob, seats="B11") == sol(1)
    assert (concert.seats(ann), concert.seats(bob)) == ("A1, B12, C3", "B11")
    for seats in ("B12", "D1, B11", "D1, D1"):
        with pytest.raises(expected_exception=TransactionFailed, match="this seat is taken"):
            concert.buy(buyer=bob, seats=seats)
    assert concert.seats(bob) == "B11", "all seats of an order, or none"
    with pytest.raises(expected_exception=TransactionFailed, match="too expensive"):
        concert.buy(buyer=bob, seats="D1, D2", at_most=sol(1.5))


@pytest.mark.parametrize(
    argnames="seat",
    argvalues=["", "A", "12", "a1", "A0", "A01", "A13", "U1", "A1x", "A-1", "é1", "A1,", "B123", "A 1"])
def test_seats_that_do_not_exist(concert: Concert, seat: str) -> None:
    with pytest.raises(TransactionFailed) as failure:
        concert.buy(buyer=concert.chain.wallet(), seats=seat)
    assert "crashed" not in str(failure.value)


def test_members_pay_less(concert: Concert) -> None:
    ann, bob = concert.chain.wallet(), concert.chain.wallet()
    membership = concert.member(member=ann, discount=25)
    assert concert.buy(buyer=ann, seats="A1, A2", membership=membership) == sol(1.5)
    assert concert.buy(buyer=ann, seats="A3") == sol(1), "without it, the full price"
    with pytest.raises(expected_exception=TransactionFailed, match="not your membership"):
        concert.buy(buyer=bob, seats="A4", membership=membership)
    # Bob is a member of his own club, with a large discount.
    with pytest.raises(expected_exception=TransactionFailed, match="not your membership"):
        concert.buy(buyer=bob, seats="A4", membership=concert.member(member=bob, discount=100, host=bob))
    with pytest.raises(expected_exception=TransactionFailed, match="your membership has ended"):
        concert.buy(buyer=bob, seats="A4", membership=concert.member(member=bob, discount=50, days=0))
    with pytest.raises(expected_exception=TransactionFailed, match="at most 100 %"):
        concert.member(member=concert.chain.wallet(), discount=101)


def test_at_the_door(concert: Concert) -> None:
    ann, bob = concert.chain.wallet(), concert.chain.wallet()
    concert.buy(buyer=ann, seats="A1, A2")
    concert.program.give(owner=ann, concert=concert.address, seat="A2", to=bob.address)
    assert (concert.seats(ann), concert.seats(bob)) == ("A1", "A2")
    assert (concert.enter(visitor=ann, seat="A1"), concert.enter(visitor=bob, seat="A2")) == (1, 2)
    with pytest.raises(expected_exception=TransactionFailed, match="this ticket has been used"):
        concert.enter(visitor=ann, seat="A1")
    with pytest.raises(expected_exception=TransactionFailed, match="this ticket has been used"):
        concert.program.give(owner=ann, concert=concert.address, seat="A1", to=bob.address)
    for seat in ("A2", "A3"):
        with pytest.raises(expected_exception=TransactionFailed, match="not the visitor's seat"):
            concert.enter(visitor=ann, seat=seat)
    with pytest.raises(expected_exception=TransactionFailed, match="not your seat"):
        concert.program.give(owner=ann, concert=concert.address, seat="A2", to=ann.address)


def test_a_full_house(concert: Concert) -> None:
    """60 seats are sold, and every action still works."""
    buyers = [concert.chain.wallet() for _ in range(10)]
    for row, buyer in enumerate(buyers):
        concert.buy(buyer=buyer, seats=", ".join(f"{'ABCDEFGHIJ'[row]}{number}" for number in range(1, 7)))
    with pytest.raises(TransactionFailed):
        concert.buy(buyer=buyers[0], seats="T12")
    assert concert.seats(buyers[9]) == "J1, J2, J3, J4, J5, J6"
    for i, buyer in enumerate(buyers):
        assert concert.enter(visitor=buyer, seat=f"{'ABCDEFGHIJ'[i]}6") == i + 1


def test_the_money(concert: Concert) -> None:
    ann = concert.chain.wallet()
    concert.buy(buyer=ann, seats="A1, A2")
    with pytest.raises(expected_exception=TransactionFailed, match="wait for the concert"):
        concert.program.finish(host=concert.host, concert=concert.address)
    concert.chain.advance(seconds=DAY)
    with pytest.raises(expected_exception=TransactionFailed, match="the concert has begun"):
        concert.buy(buyer=ann, seats="A3")
    with pytest.raises(expected_exception=TransactionFailed, match="not your concert"):
        concert.program.finish(host=ann, concert=concert.address)
    before = concert.chain.balance(concert.host)
    concert.program.finish(host=concert.host, concert=concert.address)
    assert concert.chain.balance(concert.host) - before > sol(2)


@pytest.mark.parametrize(argnames="seat", argvalues=["", "A"])
def test_short_seat_names_are_explained(concert: Concert, seat: str) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="write seats like B12"):
        concert.buy(buyer=concert.chain.wallet(), seats=seat)


def test_rules_for_a_concert(concert: Concert) -> None:
    host, program = concert.host, concert.program

    def create(rows: int = 26, row_length: int = 99, starts_at: int = NOW + 1) -> None:
        program.create_concert(host=host, title="Bach", starts_at=starts_at, price=1, rows=rows, row_length=row_length)

    for wrong in ({"rows": 0}, {"rows": 27}, {"row_length": 0}, {"row_length": 100}):
        with pytest.raises(expected_exception=TransactionFailed, match="at most 26 rows of 99 seats"):
            create(**wrong)
    with pytest.raises(expected_exception=TransactionFailed, match="a concert in the past"):
        create(starts_at=NOW)
    create()
    largest: Address = program.Concert.address(host=host, title="Bach")
    program.buy(buyer=concert.chain.wallet(), concert=largest, seats="Z99", at_most=1)
