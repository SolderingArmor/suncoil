"""Tests for subscriptions.py: a merchant gets what was agreed, and no more."""

from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed

MONTH = 30 * 24 * 3600


@dataclass
class Shop:
    chain: LocalChain
    program: Program
    merchant: Keypair
    alice: Keypair
    tokens: Address  # Alice's
    paid_to: Address
    plan: Address
    subscription: Address

    def allow(self, amount: int) -> None:
        self.program.allow(customer=self.alice, tokens=self.tokens, puller=self.puller, amount=amount)

    @property
    def puller(self) -> Address:
        return Address.derive(self.program.address, "puller", self.alice.address)

    def collect(self, **changes: Address) -> None:
        accounts = {"plan": self.plan, "subscription": self.subscription, "tokens": self.tokens,
                    "paid_to": self.paid_to, "puller": self.puller, **changes}
        self.program.collect(**accounts)

    def left(self) -> int:
        return self.chain.token_account(self.tokens).amount


@pytest.fixture
def shop(chain: LocalChain) -> Shop:
    chain.set_time(1_800_000_000)
    program = chain.load(Path(__file__).parents[1] / "subscriptions.py")
    merchant, alice = chain.wallet(), chain.wallet()
    mint = chain.create_mint(merchant)
    tokens = chain.mint_tokens(mint=mint, owner=alice, authority=merchant, amount=100)
    paid_to = chain.create_token_account(payer=merchant, owner=merchant, mint=mint)
    program.create_plan(merchant=merchant, paid_to=paid_to, name="Music", price=10, period=MONTH)
    plan = program.Plan.address(merchant=merchant, name="Music")
    program.subscribe(customer=alice, plan=plan, tokens=tokens)
    subscription = program.Subscription.address(plan=plan, customer=alice)
    return Shop(chain=chain, program=program, merchant=merchant, alice=alice, tokens=tokens, paid_to=paid_to, plan=plan,
                subscription=subscription)


def test_once_a_month(shop: Shop) -> None:
    with pytest.raises(TransactionFailed):  # nothing is allowed yet
        shop.collect()
    shop.allow(25)
    shop.collect()
    with pytest.raises(expected_exception=TransactionFailed, match="not due yet"):
        shop.collect()
    shop.chain.advance(seconds=3 * MONTH, slots=1)
    shop.collect()
    with pytest.raises(expected_exception=TransactionFailed, match="not due yet"):  # missed months are not paid later
        shop.collect()
    assert shop.left() == 80
    shop.chain.advance(seconds=MONTH, slots=1)
    with pytest.raises(TransactionFailed):  # more than Alice allowed
        shop.collect()


def test_cancel(shop: Shop) -> None:
    shop.allow(100)
    shop.collect()
    with pytest.raises(expected_exception=TransactionFailed, match="not your subscription"):
        shop.program.cancel(customer=shop.merchant, subscription=shop.subscription)
    shop.program.cancel(customer=shop.alice, subscription=shop.subscription)
    shop.chain.advance(seconds=MONTH, slots=1)
    with pytest.raises(TransactionFailed):
        shop.collect()
    assert shop.left() == 90


def test_closed_plan(shop: Shop) -> None:
    shop.allow(100)
    shop.program.close_plan(merchant=shop.merchant, plan=shop.plan)
    with pytest.raises(expected_exception=TransactionFailed, match="this plan is closed"):
        shop.collect()


def test_thieves(shop: Shop) -> None:
    shop.allow(100)
    mallory = shop.chain.wallet()
    mint = shop.chain.token_account(shop.tokens).mint
    theirs = shop.chain.create_token_account(payer=mallory, owner=mallory, mint=mint)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong token accounts"):
        shop.collect(paid_to=theirs)
    # A plan of their own, to which Alice did not subscribe.
    shop.program.create_plan(merchant=mallory, paid_to=theirs, name="Trap", price=100, period=3600)
    trap = shop.program.Plan.address(merchant=mallory, name="Trap")
    with pytest.raises(expected_exception=TransactionFailed, match="subscription to another plan"):
        shop.collect(plan=trap, paid_to=theirs)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong token account"):
        shop.program.subscribe(customer=mallory, plan=trap, tokens=shop.tokens)
    # Their own puller has no rights on Alice's tokens.
    other = Address.derive(shop.program.address, "puller", mallory.address)
    with pytest.raises(TransactionFailed):
        shop.collect(puller=other)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong puller"):
        shop.program.allow(customer=shop.alice, tokens=shop.tokens, puller=mallory.address, amount=1)
    assert shop.left() == 100


def test_nobody_allows_for_others(shop: Shop) -> None:
    """Also not with a right to use the tokens, which does not include this."""
    puller = Address.derive(shop.program.address, "puller", shop.merchant.address)
    with pytest.raises(expected_exception=TransactionFailed, match="not your tokens"):
        shop.program.allow(customer=shop.merchant, tokens=shop.tokens, puller=puller, amount=1)
    shop.program.close_plan(merchant=shop.merchant, plan=shop.plan)
    with pytest.raises(expected_exception=TransactionFailed, match="this plan is closed"):
        shop.program.subscribe(customer=shop.merchant, plan=shop.plan, tokens=shop.paid_to)


def test_wrong_plans(shop: Shop) -> None:
    for price, period in ((0, MONTH), (1, 3599)):
        with pytest.raises(expected_exception=TransactionFailed, match="a price, and at least an hour"):
            shop.program.create_plan(merchant=shop.merchant, paid_to=shop.paid_to, name="News", price=price,
                                     period=period)
    shop.program.create_plan(merchant=shop.merchant, paid_to=shop.paid_to, name="News", price=1, period=3600)
