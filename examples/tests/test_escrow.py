"""Tests for escrow.py: a swap of 100 gold for 7 silver."""

from pathlib import Path
from typing import Any

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, token_address


class Swap:
    """Alice offers 100 gold and wants 7 silver, which Bob has."""

    def __init__(self, chain: LocalChain) -> None:
        self.chain = chain
        self.escrow: Program = chain.load(Path(__file__).parents[1] / "escrow.py")
        self.alice, self.bob, self.mint_owner = chain.wallet(), chain.wallet(), chain.wallet()
        self.gold = chain.create_mint(self.mint_owner)
        self.silver = chain.create_mint(self.mint_owner)
        self.alice_gold = chain.mint_tokens(self.gold, self.alice, self.mint_owner, 100)
        self.bob_silver = chain.mint_tokens(self.silver, self.bob, self.mint_owner, 10)
        self.alice_silver = chain.create_token_account(self.alice, self.alice, self.silver)
        self.bob_gold = chain.create_token_account(self.bob, self.bob, self.gold)
        self.offer: Address = self.escrow.Offer.address(maker=self.alice, id=1)
        self.safe = token_address(self.offer, self.gold)
        self.escrow.make_offer(maker=self.alice, offered_mint=self.gold, wanted_mint=self.silver, id=1, wanted_amount=7)
        self.escrow.fund(maker=self.alice, id=1, offered_mint=self.gold, source=self.alice_gold, safe=self.safe,
                         amount=100)

    def accept(self, taker: Keypair, **changes: Any) -> None:
        accounts: dict[str, Any] = {
            "taker": taker, "maker": self.alice.address, "offer": self.offer, "id": 1, "wanted_mint": self.silver,
            "safe": self.safe, "payment": self.bob_silver, "maker_receives": self.alice_silver,
            "taker_receives": self.bob_gold, "expected_amount": 100}
        self.escrow.accept(**{**accounts, **changes})


@pytest.fixture
def swap(chain: LocalChain) -> Swap:
    return Swap(chain)


def test_swap(swap: Swap) -> None:
    swap.accept(swap.bob)
    assert swap.chain.token_balance(swap.gold, swap.bob) == 100
    assert swap.chain.token_balance(swap.silver, swap.alice) == 7
    assert not swap.escrow.Offer.exists(maker=swap.alice, id=1)
    assert swap.chain.account(swap.safe) is None


def test_payment_must_reach_the_maker(swap: Swap) -> None:
    own_account = swap.chain.create_token_account(swap.bob, swap.bob, swap.gold)
    with pytest.raises(TransactionFailed, match="wrong account"):
        swap.accept(swap.bob, maker_receives=own_account)
    with pytest.raises(TransactionFailed, match="wrong safe"):
        swap.accept(swap.bob, safe=own_account)
    with pytest.raises(TransactionFailed, match="the offer has changed"):
        swap.accept(swap.bob, expected_amount=101)


def test_cancel(swap: Swap) -> None:
    with pytest.raises(TransactionFailed, match="not your offer"):
        swap.escrow.cancel(maker=swap.bob, offer=swap.offer, id=1, safe=swap.safe, refund=swap.bob_gold)
    swap.escrow.cancel(maker=swap.alice, offer=swap.offer, id=1, safe=swap.safe, refund=swap.alice_gold)
    assert swap.chain.token_balance(swap.gold, swap.alice) == 100


def test_an_offer_asks_for_something(swap: Swap) -> None:
    with pytest.raises(TransactionFailed, match="ask for something in return"):
        swap.escrow.make_offer(maker=swap.alice, offered_mint=swap.gold, wanted_mint=swap.silver, id=2, wanted_amount=0)


def test_funding_the_wrong_offer(swap: Swap) -> None:
    swap.escrow.make_offer(maker=swap.alice, offered_mint=swap.gold, wanted_mint=swap.silver, id=2, wanted_amount=7)
    offer: Address = swap.escrow.Offer.address(maker=swap.alice, id=2)
    gold_safe = token_address(owner=offer, mint=swap.gold)
    for mint, owner in ((swap.gold, swap.alice), (swap.gold, swap.bob), (swap.silver, swap.alice)):
        swap.chain.mint_tokens(mint=mint, owner=owner, authority=swap.mint_owner, amount=5)
    with pytest.raises(TransactionFailed, match="not your offer"):
        swap.escrow.fund(maker=swap.bob, offer=offer, id=2, offered_mint=swap.gold, source=swap.bob_gold,
                         safe=gold_safe, amount=5)
    with pytest.raises(TransactionFailed, match="not your offer"):
        swap.escrow.fund(maker=swap.alice, offer=offer, id=3, offered_mint=swap.gold, source=swap.alice_gold,
                         safe=gold_safe, amount=5)
    with pytest.raises(TransactionFailed, match="wrong mint"):
        swap.escrow.fund(maker=swap.alice, offer=offer, id=2, offered_mint=swap.silver, source=swap.alice_silver,
                         safe=token_address(owner=offer, mint=swap.silver), amount=5)
    swap.escrow.fund(maker=swap.alice, offer=offer, id=2, offered_mint=swap.gold, source=swap.alice_gold,
                     safe=gold_safe, amount=5)


def test_accepting_with_the_wrong_mint(swap: Swap) -> None:
    with pytest.raises(TransactionFailed, match="wrong mint"):
        swap.accept(taker=swap.bob, wanted_mint=swap.gold)


def test_cancelling_with_the_wrong_safe(swap: Swap) -> None:
    """Else the offer would be gone, and the gold locked forever."""
    # Anybody can create this second token account of the offer.
    silver_safe = swap.chain.create_token_account(payer=swap.bob, owner=swap.offer, mint=swap.silver)
    for safe, refund in ((silver_safe, swap.alice_silver), (swap.alice_gold, swap.alice_gold)):
        with pytest.raises(TransactionFailed, match="wrong safe"):
            swap.escrow.cancel(maker=swap.alice, offer=swap.offer, id=1, safe=safe, refund=refund)
