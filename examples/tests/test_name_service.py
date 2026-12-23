"""Tests for name_service.py: who can have a name, and for how long."""

from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol

YEAR = 365 * 24 * 3600
DAY = 24 * 3600


@dataclass
class Names:
    chain: LocalChain
    program: Program
    admin: Keypair
    registry: Address

    def register(self, buyer: Keypair, text: str, years: int = 1, at_most: int = sol(100)) -> Address:
        self.program.register(buyer=buyer, registry=self.registry, text=text, years=years, at_most=at_most)
        self.chain.advance(slots=1)
        return self.address(text)

    def renew(self, payer: Keypair, name: Address, years: int = 1) -> None:
        self.program.renew(payer=payer, registry=self.registry, name=name, years=years, at_most=sol(100))
        self.chain.advance(slots=1)

    def address(self, text: str) -> Address:
        address: Address = self.program.Name.address(registry=self.registry, text=text)
        return address

    def resolve(self, name: Address) -> object:
        return self.program.resolve(name=name).returned

    def wait(self, seconds: int) -> None:
        self.chain.advance(seconds=seconds, slots=1)


@pytest.fixture
def names(chain: LocalChain) -> Names:
    chain.set_time(1_800_000_000)
    program, admin = chain.load(Path(__file__).parents[1] / "name_service.py"), chain.wallet()
    program.create_registry(admin=admin, price=sol(1))
    return Names(chain=chain, program=program, admin=admin, registry=program.Registry.address(admin=admin))


def test_a_name(names: Names) -> None:
    alice, bob = names.chain.wallet(), names.chain.wallet()
    anna = names.register(buyer=alice, text="anna-maria")
    assert names.resolve(anna) == alice.address
    names.program.set_target(owner=alice, name=anna, target=bob.address)
    assert names.resolve(anna) == bob.address
    for key, value in [("url", "a.example"), ("mail", "a@a.example"), ("url", "b.example"), ("mail", "")]:
        names.program.set_record(owner=alice, name=anna, key=key, value=value)
        names.chain.advance(slots=1)
    assert [(r.key, r.value) for r in names.program.Name.at(anna).records] == [("url", "b.example")]
    names.program.give(owner=alice, name=anna, new_owner=bob.address)
    assert names.resolve(anna) == bob.address
    assert names.program.Name.at(anna).records == []
    with pytest.raises(expected_exception=TransactionFailed, match="not your name"):
        names.program.set_target(owner=alice, name=anna, target=None)


@pytest.mark.parametrize(argnames="text, price",
                         argvalues=[("a", 20), ("abc", 20), ("abcd", 5), ("abcde", 1), ("a" * 32, 1)])
def test_prices(names: Names, text: str, price: int) -> None:
    before = names.chain.balance(names.registry)
    names.register(buyer=names.chain.wallet(), text=text, years=2)
    assert names.chain.balance(names.registry) - before == sol(2 * price)


@pytest.mark.parametrize(argnames="text", argvalues=["", "Anna", "an na", "-anna", "anna-", "änna", "anna.", "анна"])
def test_names_that_look_wrong(names: Names, text: str) -> None:
    """Capital letters and other alphabets could imitate a name."""
    with pytest.raises(expected_exception=TransactionFailed, match="use a-z|start or end"):
        names.register(buyer=names.chain.wallet(), text=text)


def test_names_end(names: Names) -> None:
    alice, bob, mallory = names.chain.wallet(), names.chain.wallet(), names.chain.wallet()
    anna = names.register(buyer=alice, text="anna1")
    names.program.set_target(owner=alice, name=anna, target=alice.address)
    with pytest.raises(expected_exception=TransactionFailed, match="this name is taken"):
        names.register(buyer=mallory, text="anna1")
    names.wait(YEAR + DAY)
    with pytest.raises(expected_exception=TransactionFailed, match="this name has ended"):
        names.resolve(anna)
    with pytest.raises(expected_exception=TransactionFailed, match="this name has ended"):
        names.program.set_target(owner=alice, name=anna, target=None)
    with pytest.raises(expected_exception=TransactionFailed, match="this name is taken"):  # Alice still has some days
        names.register(buyer=mallory, text="anna1")
    names.renew(payer=bob, name=anna)  # a friend pays; it stays hers
    assert names.resolve(anna) == alice.address
    names.wait(YEAR + 30 * DAY)
    with pytest.raises(expected_exception=TransactionFailed, match="too late"):
        names.renew(payer=alice, name=anna)
    names.register(buyer=bob, text="anna1")
    assert names.resolve(anna) == bob.address  # and not Alice's old target


def test_years(names: Names) -> None:
    alice = names.chain.wallet()
    for years in (0, 11, 2**64 - 1):
        with pytest.raises(expected_exception=TransactionFailed, match="between 1 and 10 years"):
            names.register(buyer=alice, text="anna1", years=years)
    anna = names.register(buyer=alice, text="anna1", years=9)
    names.renew(payer=alice, name=anna)
    with pytest.raises(expected_exception=TransactionFailed, match="at most 10 years ahead"):
        names.renew(payer=alice, name=anna)
    with pytest.raises(TransactionFailed):  # overflow, not a year in the past
        names.renew(payer=alice, name=anna, years=2**63)


def test_money(names: Names) -> None:
    alice = names.chain.wallet()
    names.program.set_price(admin=names.admin, registry=names.registry, price=sol(2))
    with pytest.raises(expected_exception=TransactionFailed, match="the price has changed"):
        names.register(buyer=alice, text="anna1", at_most=sol(1))
    names.register(buyer=alice, text="anna1", at_most=sol(2))
    with pytest.raises(expected_exception=TransactionFailed, match="only the admin"):
        names.program.collect(admin=alice, registry=names.registry, amount=1)
    with pytest.raises(expected_exception=TransactionFailed, match="only the admin"):
        names.program.set_price(admin=alice, registry=names.registry, price=0)
    names.program.collect(admin=names.admin, registry=names.registry, amount=sol(2))
    with pytest.raises(TransactionFailed):  # the rent stays
        names.program.collect(admin=names.admin, registry=names.registry, amount=1)


def test_a_registry_of_mallory(names: Names) -> None:
    """Cheap names of another registry have other addresses."""
    alice, mallory = names.chain.wallet(), names.chain.wallet()
    anna = names.register(buyer=alice, text="anna1")
    names.program.create_registry(admin=mallory, price=0)
    theirs = names.program.Registry.address(admin=mallory)
    names.program.register(buyer=mallory, registry=theirs, text="anna1", years=1, at_most=0)
    assert names.resolve(anna) == alice.address
    with pytest.raises(expected_exception=TransactionFailed, match="name of another registry"):
        names.program.renew(payer=mallory, registry=theirs, name=anna, years=1, at_most=0)


def test_a_limit_for_the_price(names: Names) -> None:
    alice = names.chain.wallet()
    anna = names.register(buyer=alice, text="anna-maria")
    with pytest.raises(expected_exception=TransactionFailed, match="the price has changed"):
        names.program.renew(payer=alice, registry=names.registry, name=anna, years=1, at_most=sol(1) - 1)


def test_a_record_needs_a_key(names: Names) -> None:
    alice = names.chain.wallet()
    anna = names.register(buyer=alice, text="anna-maria")
    with pytest.raises(expected_exception=TransactionFailed, match="a record needs a key"):
        names.program.set_record(owner=alice, name=anna, key="", value="a.example")
