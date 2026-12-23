"""Tests for referral_shop.py: a purchase costs 1 SOL, a tenth is the reward."""

from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol


class Shop:
    def __init__(self, chain: LocalChain, program: Program, reward: int = 1000) -> None:
        self.chain, self.program, self.owner = chain, program, chain.wallet()
        program.open_shop(owner=self.owner, price=sol(1), reward=reward)
        self.address: Address = program.Shop.address(owner=self.owner)

    def customer(self, person: Keypair) -> Address:
        address: Address = self.program.Customer.address(shop=self.address, owner=person)
        return address

    def buy(self, person: Keypair, referrer: Keypair | None = None, count: int = 1, at_most: int = sol(100)) -> int:
        given = self.customer(referrer) if referrer is not None else None
        returned = self.program.buy(buyer=person, shop=self.address, referrer=given, count=count, at_most=at_most).returned
        self.chain.advance(slots=1)
        assert isinstance(returned, int)
        return returned

    def take(self, person: Keypair) -> int:
        returned = self.program.take_reward(owner=person, shop=self.address, customer=self.customer(person)).returned
        self.chain.advance(slots=1)
        assert isinstance(returned, int)
        return returned


@pytest.fixture
def shop(chain: LocalChain) -> Shop:
    return Shop(chain=chain, program=chain.load(Path(__file__).parents[1] / "referral_shop.py"))


def test_rewards(shop: Shop) -> None:
    ann, bob = shop.chain.wallet(), shop.chain.wallet()
    assert shop.buy(ann) == 0
    receipt = shop.program.buy(buyer=bob, shop=shop.address, referrer=shop.customer(ann), count=3, at_most=sol(3))
    assert receipt.returned == sol(0.3)
    assert receipt.events[0].referrer == shop.customer(ann)
    assert shop.program.Customer.at(shop.customer(bob)).referrer == shop.customer(ann)

    before = shop.chain.balance(ann)
    assert shop.take(ann) == sol(0.3)
    assert shop.chain.balance(ann) - before == sol(0.3)
    with pytest.raises(expected_exception=TransactionFailed, match="no reward yet"):
        shop.take(ann)
    assert shop.program.collect(owner=shop.owner, shop=shop.address).returned == sol(3.7)
    state = shop.program.Shop.at(shop.address)
    assert (state.income, state.owed) == (0, 0)


def test_the_first_referrer_stays(shop: Shop) -> None:
    ann, bob, carol = (shop.chain.wallet() for _ in range(3))
    shop.buy(ann)
    shop.buy(carol)
    shop.buy(person=bob, referrer=ann)
    for other in (None, carol):  # leaving the account out does not save the reward
        with pytest.raises(expected_exception=TransactionFailed, match="pass the referrer of the first purchase"):
            shop.buy(person=bob, referrer=other)
    assert shop.buy(person=bob, referrer=ann) == sol(0.1)
    with pytest.raises(expected_exception=TransactionFailed, match="pass the referrer of the first purchase"):
        shop.buy(person=ann, referrer=bob)  # she came without one


def test_nobody_refers_themselves(shop: Shop) -> None:
    ann, bob = shop.chain.wallet(), shop.chain.wallet()
    with pytest.raises(TransactionFailed):
        shop.buy(person=ann, referrer=ann)
    with pytest.raises(TransactionFailed):
        shop.buy(person=ann, referrer=bob)  # bob has no account


def test_customers_of_another_shop(shop: Shop) -> None:
    other = Shop(chain=shop.chain, program=shop.program)
    ann, bob = shop.chain.wallet(), shop.chain.wallet()
    other.buy(ann)
    with pytest.raises(expected_exception=TransactionFailed, match="not a customer of this shop"):
        shop.program.buy(buyer=bob, shop=shop.address, referrer=other.customer(ann), count=1, at_most=sol(1))
    other.buy(person=bob, referrer=ann)
    with pytest.raises(expected_exception=TransactionFailed, match="not your account"):
        shop.program.take_reward(owner=ann, shop=shop.address, customer=other.customer(ann))
    with pytest.raises(expected_exception=TransactionFailed, match="not your account"):
        shop.program.take_reward(owner=bob, shop=other.address, customer=other.customer(ann))


def test_money_of_the_owner(shop: Shop) -> None:
    ann, bob = shop.chain.wallet(), shop.chain.wallet()
    shop.buy(ann)
    shop.buy(person=bob, referrer=ann)
    with pytest.raises(expected_exception=TransactionFailed, match="not your shop"):
        shop.program.collect(owner=ann, shop=shop.address)
    shop.program.collect(owner=shop.owner, shop=shop.address)
    assert shop.take(ann) == sol(0.1), "the owner cannot take what is owed"
    with pytest.raises(expected_exception=TransactionFailed, match="the price has changed"):
        shop.buy(person=ann, count=2, at_most=sol(1))
    with pytest.raises(expected_exception=TransactionFailed, match="at most half"):
        Shop(chain=shop.chain, program=shop.program, reward=5001)
    with pytest.raises(TransactionFailed):  # overflow, not a cheap purchase
        shop.buy(person=ann, count=2**62)


def test_nothing_is_free(shop: Shop) -> None:
    owner, ann = shop.chain.wallet(), shop.chain.wallet()
    with pytest.raises(expected_exception=TransactionFailed, match="give a price"):
        shop.program.open_shop(owner=owner, price=0, reward=1000)
    shop.program.open_shop(owner=owner, price=1, reward=1000)
    with pytest.raises(expected_exception=TransactionFailed, match="buy something"):
        shop.buy(person=ann, count=0)
