"""Tests for land.py: the tax, forced sales, and random owners against a model."""

import random
from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, Record, TransactionFailed, sol

YEAR = 365 * 24 * 3600


@dataclass
class Town:
    chain: LocalChain
    program: Program
    mayor: Keypair
    land: Address
    plot: Address

    @property
    def state(self) -> Record:
        state: Record = self.program.Plot.at(self.plot)
        return state

    @property
    def treasury(self) -> int:
        treasury: int = self.program.Land.at(self.land).treasury
        return treasury

    def buy(self, buyer: Keypair, new_price: int, deposit: int, seller: Address | None = None, max_price: int = sol(50)) -> int:
        returned = self.program.buy(buyer=buyer, land=self.land, plot=self.plot, seller=seller or self.state.owner or self.mayor.address,
                                    max_price=max_price, new_price=new_price, deposit=deposit).returned
        self.chain.advance(slots=1)
        return int(returned)

    def call(self, name: str, **arguments: object) -> object:
        returned = getattr(self.program, name)(land=self.land, plot=self.plot, **arguments).returned
        self.chain.advance(slots=1)
        return returned


@pytest.fixture
def town(chain: LocalChain) -> Town:
    chain.set_time(1_800_000_000)
    program = chain.load(Path(__file__).parents[1] / "land.py")
    mayor = chain.wallet()
    program.found(mayor=mayor, name="here", width=10, height=5, tax=50)
    land = program.Land.address(name="here")
    program.measure(payer=mayor, land=land, x=9, y=4)
    for x, y in ((10, 0), (0, 5)):
        with pytest.raises(expected_exception=TransactionFailed, match="outside"):
            program.measure(payer=mayor, land=land, x=x, y=y)
    return Town(chain=chain, program=program, mayor=mayor, land=land, plot=program.Plot.address(land=land, x=9, y=4))


def test_always_for_sale(town: Town) -> None:
    alice, bob = town.chain.wallet(), town.chain.wallet()
    assert town.buy(buyer=alice, new_price=sol(10), deposit=sol(5)) == 0  # pays for a year
    town.chain.advance(seconds=YEAR // 5)
    with pytest.raises(expected_exception=TransactionFailed, match="the price is higher"):
        town.buy(buyer=bob, new_price=1, deposit=1, max_price=sol(9))
    with pytest.raises(expected_exception=TransactionFailed, match="wrong seller"):
        town.buy(buyer=bob, new_price=1, deposit=1, seller=bob.address)
    with pytest.raises(expected_exception=TransactionFailed, match="yours already"):
        town.buy(buyer=alice, new_price=1, deposit=1)
    before = town.chain.balance(alice)
    assert town.buy(buyer=bob, new_price=sol(20), deposit=sol(1)) == sol(10)
    assert town.chain.balance(alice) == before + sol(10) + sol(4)
    assert town.treasury == sol(1) and town.state.owner == bob.address


def test_without_tax_the_land_is_free(town: Town) -> None:
    alice, bob = town.chain.wallet(), town.chain.wallet()
    town.buy(buyer=alice, new_price=sol(10), deposit=sol(1))
    town.call(name="change", owner=alice, price=sol(10), more_deposit=0, text="my shop")
    town.chain.advance(seconds=YEAR // 5 - 1)
    town.call("collect")
    assert town.state.owner == alice.address and town.state.text == "my shop"
    town.chain.advance(seconds=1)
    with pytest.raises(expected_exception=TransactionFailed, match="not any more"):
        town.call(name="change", owner=alice, price=sol(10), more_deposit=sol(1), text="")
    before = town.chain.balance(alice)
    assert town.buy(buyer=bob, new_price=sol(1), deposit=sol(1), seller=alice.address) == 0
    assert town.chain.balance(alice) == before and town.state.text == ""


def test_refused(town: Town) -> None:
    alice, mallory = town.chain.wallet(), town.chain.wallet()
    for price, deposit in ((0, 5), (5, 0)):
        with pytest.raises(expected_exception=TransactionFailed, match="a price, and a deposit"):
            town.buy(buyer=alice, new_price=price, deposit=deposit)
    town.buy(buyer=alice, new_price=sol(10), deposit=sol(1))
    with pytest.raises(expected_exception=TransactionFailed, match="not yours"):
        town.call(name="leave", owner=mallory)
    with pytest.raises(expected_exception=TransactionFailed, match="not yours"):
        town.call(name="change", owner=mallory, price=1, more_deposit=1, text="")
    town.chain.advance(seconds=YEAR // 10)
    town.program.found(mayor=mallory, name="empty", width=1, height=1, tax=1000)
    with pytest.raises(expected_exception=TransactionFailed, match="another land"):
        town.program.collect(land=town.program.Land.address(name="empty"), plot=town.plot)
    town.call("collect")
    with pytest.raises(expected_exception=TransactionFailed, match="not the mayor"):
        town.program.spend(mayor=mallory, land=town.land, target=mallory.address, amount=1)
    with pytest.raises(expected_exception=TransactionFailed, match="not so much"):
        town.program.spend(mayor=town.mayor, land=town.land, target=mallory.address, amount=town.treasury + 1)
    before = town.chain.balance(mallory)
    town.program.spend(mayor=town.mayor, land=town.land, target=mallory.address, amount=(amount := town.treasury))
    assert town.chain.balance(mallory) == before + amount


def test_random_owners(town: Town) -> None:
    rng = random.Random(9)
    people = [town.chain.wallet(sol(1000)) for _ in range(3)]
    owner: Keypair | None = None
    price = deposit = treasury = taxed_at = 0
    empty = town.chain.balance(town.plot)
    for _ in range(120):
        town.chain.advance(seconds=rng.randrange(YEAR // 4))
        action, person = rng.choice(["buy", "buy", "change", "leave", "collect"]), rng.choice(people)
        if (action == "buy") == (person is owner) and action != "collect":
            continue
        due = -(-price * 50 * (town.chain.time - taxed_at) // (100 * YEAR)) if owner else 0
        tax = min(due, deposit)
        is_free = owner is None or due >= deposit
        if action in ("change", "leave") and is_free:
            with pytest.raises(expected_exception=TransactionFailed, match="not any more"):
                town.call(name="leave", owner=person)
            continue
        treasury, deposit, taxed_at = treasury + tax, deposit - tax, town.chain.time
        before = town.chain.balance(person)
        change = 0
        match action:
            case "buy":
                new_price, new_deposit = rng.randrange(start=1, stop=sol(20)), rng.randrange(start=1, stop=sol(5))
                old = town.chain.balance(owner) if owner else 0
                paid = town.buy(buyer=person, new_price=new_price, deposit=new_deposit)
                assert paid == (0 if is_free else price)
                if owner is not None:
                    assert town.chain.balance(owner) == old + (0 if is_free else price + deposit)
                owner, price, deposit, change = person, new_price, new_deposit, -paid - new_deposit
            case "change":
                price, more = rng.randrange(start=1, stop=sol(20)), rng.randrange(sol(1))
                town.call(name="change", owner=person, price=price, more_deposit=more, text="x")
                deposit, change = deposit + more, -more
            case "leave":
                assert town.call(name="leave", owner=person) == deposit
                owner, change, deposit = None, deposit, 0
            case "collect":
                town.call("collect")
                owner = None if is_free else owner
                deposit = 0 if is_free else deposit
        assert 0 <= before + change - town.chain.balance(person) < 20_000
        assert town.chain.balance(town.plot) == empty + deposit
        assert town.treasury == treasury and town.state.owner == (owner.address if owner else None)


def test_a_plot_belongs_to_its_land(town: Town) -> None:
    """The tax must not go to a land of somebody else, or cost less there."""
    alice, mallory = town.chain.wallet(), town.chain.wallet()
    town.buy(buyer=alice, new_price=sol(10), deposit=sol(1))
    town.program.found(mayor=mallory, name="cheap", width=10, height=5, tax=1)
    other = Town(chain=town.chain, program=town.program, mayor=mallory, land=town.program.Land.address(name="cheap"),
                 plot=town.plot)
    with pytest.raises(expected_exception=TransactionFailed, match="another land"):
        other.buy(buyer=mallory, new_price=sol(1), deposit=sol(1))
    with pytest.raises(expected_exception=TransactionFailed, match="another land"):
        other.call(name="change", owner=alice, price=1, more_deposit=0, text="")
    with pytest.raises(expected_exception=TransactionFailed, match="another land"):
        other.call(name="leave", owner=alice)
    with pytest.raises(expected_exception=TransactionFailed, match="a price is missing"):
        town.call(name="change", owner=alice, price=0, more_deposit=0, text="")


def test_wrong_lands(town: Town) -> None:
    good = {"width": 1, "height": 1, "tax": 1}
    for name in ("width", "height"):
        with pytest.raises(expected_exception=TransactionFailed, match="no land"):
            town.program.found(mayor=town.mayor, name="new", **{**good, name: 0})
    for tax in (0, 1001):
        with pytest.raises(expected_exception=TransactionFailed, match="a tax from 1 % to 1000 %"):
            town.program.found(mayor=town.mayor, name="new", **{**good, "tax": tax})
    town.program.found(mayor=town.mayor, name="new", **good)
