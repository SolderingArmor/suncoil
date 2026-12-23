"""Tests for options.py: the right to trade 10 gold for 500 dollars."""

from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, token_address

NOW = 1_800_000_000
DAY = 24 * 3600


@dataclass
class Desk:
    """Everybody starts with 100 gold and 1000 dollars."""

    chain: LocalChain
    program: Program
    writer: Keypair
    alice: Keypair
    mallory: Keypair
    gold: Address
    dollar: Address

    def write(self, kind: str, number: int = 1, writer: Keypair | None = None, **changes: int) -> Address:
        writer = writer or self.writer
        option: Address = self.program.Option.address(writer=writer, number=number)
        values = {"size": 10, "strike": 500, "premium": 20, "expires_at": NOW + DAY, **changes}
        self.program.write_option(
            writer=writer, token_mint=self.gold, money_mint=self.dollar,
            token_safe=token_address(owner=option, mint=self.gold),
            money_safe=token_address(owner=option, mint=self.dollar), number=number, kind=kind,
            source=token_address(owner=writer, mint=self.gold if kind == "CALL" else self.dollar), **values)
        return option

    def buy(self, option: Address, buyer: Keypair, target: Keypair | None = None) -> None:
        self.program.buy(buyer=buyer, option=option, source=token_address(owner=buyer, mint=self.dollar),
                         target=token_address(owner=target or self.writer, mint=self.dollar))
        self.chain.advance(slots=1)

    def exercise(self, option: Address, holder: Keypair, **changes: Address) -> None:
        accounts = {"token_safe": token_address(owner=option, mint=self.gold),
                    "money_safe": token_address(owner=option, mint=self.dollar),
                    "holder_tokens": token_address(owner=holder, mint=self.gold),
                    "holder_money": token_address(owner=holder, mint=self.dollar),
                    **changes}
        self.program.exercise(holder=holder, option=option, **accounts)
        self.chain.advance(slots=1)

    def finish(self, option: Address, writer: Keypair | None = None) -> None:
        writer = writer or self.writer
        self.program.finish(
            writer=writer, option=option, token_safe=token_address(owner=option, mint=self.gold),
            money_safe=token_address(owner=option, mint=self.dollar),
            writer_tokens=token_address(owner=writer, mint=self.gold),
            writer_money=token_address(owner=writer, mint=self.dollar))
        self.chain.advance(slots=1)

    def has(self, person: Keypair) -> tuple[int, int]:
        return (self.chain.token_balance(mint=self.gold, owner=person),
                self.chain.token_balance(mint=self.dollar, owner=person))


@pytest.fixture
def desk(chain: LocalChain) -> Desk:
    chain.set_time(NOW)
    program = chain.load(Path(__file__).parents[1] / "options.py")
    writer, alice, mallory = chain.wallet(), chain.wallet(), chain.wallet()
    gold, dollar = chain.create_mint(writer), chain.create_mint(writer)
    for person in (writer, alice, mallory):
        chain.mint_tokens(mint=gold, owner=person, authority=writer, amount=100)
        chain.mint_tokens(mint=dollar, owner=person, authority=writer, amount=1000)
    return Desk(chain=chain, program=program, writer=writer, alice=alice, mallory=mallory, gold=gold, dollar=dollar)


@pytest.mark.parametrize(argnames="kind, holder, writer",
                         argvalues=[("CALL", (110, 480), (90, 1520)), ("PUT", (90, 1480), (110, 520))])
def test_exercise(desk: Desk, kind: str, holder: tuple[int, int], writer: tuple[int, int]) -> None:
    option = desk.write(kind)
    desk.buy(option=option, buyer=desk.alice)
    with pytest.raises(expected_exception=TransactionFailed, match="the holder can still use this option"):
        desk.finish(option)
    desk.exercise(option=option, holder=desk.alice)
    with pytest.raises(expected_exception=TransactionFailed, match="exercised already"):
        desk.exercise(option=option, holder=desk.alice)
    desk.finish(option)
    assert (desk.has(desk.alice), desk.has(desk.writer)) == (holder, writer)
    assert desk.chain.account(option) is None


@pytest.mark.parametrize(argnames="kind", argvalues=["CALL", "PUT"])
def test_expired(desk: Desk, kind: str) -> None:
    option = desk.write(kind)
    desk.buy(option=option, buyer=desk.alice)
    desk.chain.advance(seconds=DAY, slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="this option has expired"):
        desk.exercise(option=option, holder=desk.alice)
    desk.finish(option)
    assert (desk.has(desk.alice), desk.has(desk.writer)) == ((100, 980), (100, 1020))


def test_not_sold(desk: Desk) -> None:
    option = desk.write("CALL")
    with pytest.raises(expected_exception=TransactionFailed, match="not your option"):
        desk.finish(option=option, writer=desk.mallory)
    desk.finish(option)
    assert desk.has(desk.writer) == (100, 1000)
    late = desk.write(kind="PUT", number=2)
    desk.chain.advance(seconds=DAY, slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="this option has expired"):
        desk.buy(option=late, buyer=desk.alice)


def test_give(desk: Desk) -> None:
    option = desk.write("CALL")
    desk.buy(option=option, buyer=desk.alice)
    with pytest.raises(expected_exception=TransactionFailed, match="sold already"):
        desk.buy(option=option, buyer=desk.mallory)
    with pytest.raises(expected_exception=TransactionFailed, match="not your option"):
        desk.program.give(holder=desk.mallory, option=option, new_holder=desk.mallory.address)
    desk.program.give(holder=desk.alice, option=option, new_holder=desk.mallory.address)
    with pytest.raises(expected_exception=TransactionFailed, match="not your option"):
        desk.exercise(option=option, holder=desk.alice)
    desk.exercise(option=option, holder=desk.mallory)


def test_attacks(desk: Desk) -> None:
    option = desk.write("CALL")
    with pytest.raises(expected_exception=TransactionFailed, match="the premium belongs to the writer"):
        desk.buy(option=option, buyer=desk.mallory, target=desk.mallory)
    with pytest.raises(expected_exception=TransactionFailed, match="not your option"):  # nobody has it yet
        desk.exercise(option=option, holder=desk.mallory)
    desk.buy(option=option, buyer=desk.alice)
    # Pays into an account of their own instead of the safe.
    desk.program.give(holder=desk.alice, option=option, new_holder=desk.mallory.address)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong safes"):
        desk.exercise(option=option, holder=desk.mallory,
                      money_safe=token_address(owner=desk.mallory, mint=desk.dollar))
    # Takes the tokens of a larger option for the price of their own.
    larger, own = desk.write(kind="CALL", number=2, size=50), desk.write(kind="CALL", writer=desk.mallory, strike=1)
    desk.buy(option=own, buyer=desk.alice, target=desk.mallory)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong safes"):
        desk.exercise(option=own, holder=desk.alice, token_safe=token_address(owner=larger, mint=desk.gold))


@pytest.mark.parametrize(argnames="change",
                         argvalues=[{"size": 0}, {"strike": 0}, {"premium": 0}, {"expires_at": NOW}, {"size": 101}])
def test_wrong_numbers(desk: Desk, change: dict[str, int]) -> None:
    with pytest.raises(TransactionFailed):
        desk.write(kind="CALL", number=1, writer=None, **change)


def test_gold_for_gold(desk: Desk) -> None:
    option: Address = desk.program.Option.address(writer=desk.writer, number=1)
    with pytest.raises(expected_exception=TransactionFailed, match="two different tokens are needed"):
        desk.program.write_option(
            writer=desk.writer, token_mint=desk.gold, money_mint=desk.gold, number=1, kind="CALL", size=10, strike=500,
            premium=20, expires_at=NOW + DAY, source=token_address(owner=desk.writer, mint=desk.gold),
            token_safe=token_address(owner=option, mint=desk.gold),
            money_safe=token_address(owner=option, mint=desk.dollar))  # the same safe twice is refused before
