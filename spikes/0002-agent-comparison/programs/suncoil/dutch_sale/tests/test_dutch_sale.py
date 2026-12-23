"""Tests for dutch_sale.py: Alice sells tokens, Bob buys, Mallory cheats."""

from pathlib import Path
from random import Random
from typing import Any

import pytest

from suncoil.addresses import TOKEN_2022_PROGRAM
from suncoil.client import Address, Keypair, LocalChain, Program, Receipt, TransactionFailed, sol, token_address

START: int = 1_800_000_000
END: int = START + 1000
AMOUNT: int = 10_000_000
U64_MAX: int = 2**64 - 1
I64_MAX: int = 2**63 - 1
I64_MIN: int = -(2**63)


class Market:
    """Two mints, and a sale with id 1 when ``open`` was called."""

    def __init__(self, chain: LocalChain) -> None:
        self.chain: LocalChain = chain
        self.program: Program = chain.load(Path(__file__).parents[1] / "dutch_sale.py")
        self.alice: Keypair = chain.wallet()
        self.bob: Keypair = chain.wallet()
        self.mallory: Keypair = chain.wallet()
        self.minter: Keypair = chain.wallet()
        self.gold: Address = chain.create_mint(authority=self.minter)
        self.junk: Address = chain.create_mint(authority=self.minter)
        self.alice_gold: Address = self.give(owner=self.alice, amount=AMOUNT)
        self.bob_gold: Address = self.give(owner=self.bob, amount=0)
        self.mallory_gold: Address = self.give(owner=self.mallory, amount=0)
        self.sale: Address = self.program.Sale.address(seller=self.alice, id=1)
        self.vault: Address = token_address(owner=self.sale, mint=self.gold)
        chain.set_time(START)

    def give(self, owner: Keypair, amount: int, mint: Address | None = None) -> Address:
        """Creates tokens, gold by default."""
        chosen: Address = mint or self.gold
        if amount == 0:
            return self.chain.create_token_account(payer=self.minter, owner=owner, mint=chosen)
        return self.chain.mint_tokens(mint=chosen, owner=owner, authority=self.minter, amount=amount)

    def open(self, **changes: Any) -> Receipt:
        values: dict[str, Any] = {
            "seller": self.alice, "mint": self.gold, "sale": self.sale, "seller_tokens": self.alice_gold,
            "vault": self.vault, "id": 1, "amount": AMOUNT, "start_price": 2_000_000, "end_price": 1_000_000,
            "start_time": START, "end_time": END}
        return self.program.open(**{**values, **changes})

    def buy(self, **changes: Any) -> Receipt:
        values: dict[str, Any] = {
            "buyer": self.bob, "seller": self.alice.address, "sale": self.sale, "buyer_tokens": self.bob_gold,
            "vault": self.vault, "amount": 1_000_000, "max_cost": U64_MAX}
        return self.program.buy(**{**values, **changes})

    def cancel(self, **changes: Any) -> Receipt:
        values: dict[str, Any] = {
            "seller": self.alice, "sale": self.sale, "seller_tokens": self.alice_gold, "vault": self.vault}
        return self.program.cancel(**{**values, **changes})

    def gold_of(self, owner: Keypair | Address) -> int:
        return self.chain.token_balance(mint=self.gold, owner=owner)


@pytest.fixture
def market(chain: LocalChain) -> Market:
    return Market(chain)


def test_open(market: Market) -> None:
    market.open()
    sale: Any = market.program.Sale.get(seller=market.alice, id=1)
    assert (sale.seller, sale.id, sale.mint) == (market.alice.address, 1, market.gold)
    assert (sale.start_price, sale.end_price) == (2_000_000, 1_000_000)
    assert (sale.start_time, sale.end_time, sale.remaining) == (START, END, AMOUNT)
    assert market.gold_of(market.sale) == AMOUNT
    assert market.gold_of(market.alice) == 0


@pytest.mark.parametrize(("changes", "message"), [
    ({"amount": 0}, "at least one"),
    ({"amount": AMOUNT + 1}, "insufficient funds"),
    ({"end_price": 0}, "more than 0"),
    ({"start_price": 0, "end_price": 0}, "more than 0"),
    ({"end_price": 2_000_001}, "cannot rise"),
    ({"end_time": START}, "before the end"),
    ({"end_time": START - 1}, "before the end"),
])
def test_open_with_wrong_values(market: Market, changes: dict[str, int], message: str) -> None:
    with pytest.raises(TransactionFailed, match=message):
        market.open(**changes)


def test_open_with_wrong_accounts(market: Market) -> None:
    alice_junk: Address = market.give(owner=market.alice, amount=AMOUNT, mint=market.junk)
    market.give(owner=market.mallory, amount=AMOUNT)
    with pytest.raises(TransactionFailed, match="wrong token account"):
        market.open(seller_tokens=alice_junk)
    with pytest.raises(TransactionFailed, match="wrong token account"):
        market.open(seller_tokens=market.mallory_gold)
    with pytest.raises(TransactionFailed, match="wrong vault"):
        market.open(vault=market.mallory_gold)
    with pytest.raises(TransactionFailed, match="seeds"):
        market.open(seller=market.mallory, seller_tokens=market.mallory_gold)
    market.open(amount=5)
    with pytest.raises(TransactionFailed):  # it exists already
        market.open(amount=5)


def test_token_2022_is_refused(market: Market) -> None:
    mint: Address = market.chain.create_mint(authority=market.minter, token_program=TOKEN_2022_PROGRAM)
    tokens: Address = market.give(owner=market.alice, amount=AMOUNT, mint=mint)
    with pytest.raises(TransactionFailed, match="only SPL Token"):
        market.open(mint=mint, seller_tokens=tokens)


def test_nobody_can_block_open(market: Market) -> None:
    """Strangers may create the vault and send SOL and tokens to the addresses before."""
    market.chain.transfer(source=market.mallory, target=market.sale, lamports=1_000_000)
    market.chain.create_token_account(payer=market.mallory, owner=market.sale, mint=market.gold)
    market.chain.mint_tokens(mint=market.gold, owner=market.sale, authority=market.minter, amount=3)
    market.open()
    assert market.program.Sale.get(seller=market.alice, id=1).remaining == AMOUNT
    market.buy(amount=AMOUNT)
    with pytest.raises(TransactionFailed, match="not enough"):  # the gift is not for sale
        market.buy(amount=1)
    market.cancel()
    assert market.gold_of(market.alice) == 3


@pytest.mark.parametrize(("time", "price"), [
    (START, 2_000_000), (START + 1, 1_999_000), (START + 500, 1_500_000), (END - 1, 1_001_000), (END, 1_000_000),
    (END + 10**9, 1_000_000)])
def test_price_falls(market: Market, time: int, price: int) -> None:
    market.open()
    market.chain.set_time(time)
    alice_before: int = market.chain.balance(market.alice)
    bob_before: int = market.chain.balance(market.bob)
    with pytest.raises(TransactionFailed, match="max_cost"):
        market.buy(max_cost=price - 1)
    market.buy(max_cost=price)
    assert market.chain.balance(market.alice) == alice_before + price
    assert market.chain.balance(market.bob) == bob_before - price
    assert market.gold_of(market.bob) == 1_000_000
    assert market.gold_of(market.sale) == AMOUNT - 1_000_000
    assert market.program.Sale.get(seller=market.alice, id=1).remaining == AMOUNT - 1_000_000


def test_not_before_the_start(market: Market) -> None:
    market.open()
    market.chain.set_time(START - 1)
    with pytest.raises(TransactionFailed, match="not started"):
        market.buy()


def test_amounts(market: Market) -> None:
    market.open()
    with pytest.raises(TransactionFailed, match="at least one"):
        market.buy(amount=0)
    with pytest.raises(TransactionFailed, match="not enough"):
        market.buy(amount=AMOUNT + 1)
    market.buy(amount=AMOUNT)
    with pytest.raises(TransactionFailed, match="not enough"):
        market.buy(amount=1)
    assert market.gold_of(market.bob) == AMOUNT


def test_random_prices(market: Market) -> None:
    """The same as exact calculations in Python, also with the rounding."""
    random: Random = Random(1)
    for number in range(2, 42):
        start_price: int = random.randint(1, 10 ** random.randint(1, 9))
        end_price: int = random.randint(1, start_price)
        duration: int = random.randint(1, 10 ** random.randint(1, 6))
        elapsed: int = random.randint(0, duration + 5)
        amount: int = random.randint(1, 100_000)
        sale: Address = market.program.Sale.address(seller=market.alice, id=number)
        vault: Address = token_address(owner=sale, mint=market.gold)
        market.open(id=number, sale=sale, vault=vault, amount=amount, start_price=start_price, end_price=end_price,
                    end_time=START + duration)
        market.chain.set_time(START + elapsed)

        price: int = start_price - (start_price - end_price) * min(elapsed, duration) // duration
        cost: int = -(-amount * price // 1_000_000)
        before: int = market.chain.balance(market.alice)
        market.buy(sale=sale, vault=vault, amount=amount, max_cost=cost)
        assert market.chain.balance(market.alice) == before + cost
        market.chain.set_time(START)
        market.give(owner=market.alice, amount=amount)


def test_largest_values(market: Market) -> None:
    """Neither the times nor the prices overflow in between."""
    market.open(start_price=U64_MAX, end_price=1, start_time=I64_MIN, end_time=I64_MAX)
    elapsed: int = START - I64_MIN
    price: int = U64_MAX - (U64_MAX - 1) * elapsed // U64_MAX
    before: int = market.chain.balance(market.alice)
    cost: int = -(-price // 1_000_000)
    market.chain.airdrop(address=market.bob, lamports=cost)
    market.buy(amount=1, max_cost=cost)
    assert market.chain.balance(market.alice) == before + cost
    with pytest.raises(TransactionFailed):  # the cost does not fit into u64
        market.buy(amount=9_999_999)


def test_largest_amount(market: Market) -> None:
    huge: int = U64_MAX - AMOUNT
    market.give(owner=market.alice, amount=huge)
    market.open(amount=U64_MAX, start_price=1, end_price=1)
    market.chain.airdrop(address=market.bob, lamports=sol(20_000))
    before: int = market.chain.balance(market.alice)
    market.buy(amount=U64_MAX)
    assert market.chain.balance(market.alice) == before + U64_MAX // 1_000_000 + 1
    assert market.gold_of(market.bob) == U64_MAX


def test_buy_with_wrong_accounts(market: Market) -> None:
    market.open()
    bob_junk: Address = market.give(owner=market.bob, amount=0, mint=market.junk)
    junk_vault: Address = market.chain.create_token_account(payer=market.bob, owner=market.sale, mint=market.junk)
    with pytest.raises(TransactionFailed, match="wrong seller"):
        market.buy(seller=market.mallory.address)
    with pytest.raises(TransactionFailed, match="wrong token account"):
        market.buy(buyer_tokens=bob_junk)
    with pytest.raises(TransactionFailed, match="wrong token account"):
        market.buy(buyer_tokens=market.mallory_gold)
    for vault in (junk_vault, market.alice_gold, market.mallory_gold):
        with pytest.raises(TransactionFailed, match="wrong vault"):
            market.buy(vault=vault)


def test_vault_of_another_sale(market: Market) -> None:
    market.open(amount=5_000_000)
    other: Address = market.program.Sale.address(seller=market.alice, id=2)
    other_vault: Address = token_address(owner=other, mint=market.gold)
    market.open(id=2, sale=other, vault=other_vault, amount=5_000_000)
    with pytest.raises(TransactionFailed, match="wrong vault"):
        market.buy(vault=other_vault)
    with pytest.raises(TransactionFailed, match="wrong vault"):
        market.cancel(vault=other_vault)


def test_seller_can_buy(market: Market) -> None:
    market.open()
    before: int = market.chain.balance(market.alice)
    market.buy(buyer=market.alice, buyer_tokens=market.alice_gold)
    assert market.chain.balance(market.alice) == before
    assert market.gold_of(market.alice) == 1_000_000


def test_cancel(market: Market) -> None:
    before: int = market.chain.balance(market.alice)
    market.open()
    market.buy()
    market.chain.mint_tokens(mint=market.gold, owner=market.sale, authority=market.minter, amount=7)  # a gift
    market.cancel()
    assert market.gold_of(market.alice) == AMOUNT - 1_000_000 + 7
    assert market.chain.account(market.sale) is None
    assert market.chain.account(market.vault) is None
    assert market.chain.balance(market.alice) == before + 2_000_000  # all rent is back
    with pytest.raises(TransactionFailed):
        market.buy()
    market.open(amount=5)  # the id is free again
    assert market.program.Sale.get(seller=market.alice, id=1).remaining == 5


@pytest.mark.parametrize("time", [START - 5, END + 5])
def test_cancel_at_any_time(market: Market, time: int) -> None:
    market.open()
    market.chain.set_time(time)
    market.cancel()
    assert market.gold_of(market.alice) == AMOUNT


def test_cancel_when_all_is_sold(market: Market) -> None:
    market.open()
    market.buy(amount=AMOUNT)
    market.cancel()
    assert market.chain.account(market.sale) is None
    assert market.chain.account(market.vault) is None


def test_cancel_with_wrong_accounts(market: Market) -> None:
    market.open()
    alice_junk: Address = market.give(owner=market.alice, amount=0, mint=market.junk)
    junk_vault: Address = market.chain.create_token_account(payer=market.bob, owner=market.sale, mint=market.junk)
    with pytest.raises(TransactionFailed, match="not your sale"):
        market.cancel(seller=market.mallory, seller_tokens=market.mallory_gold)
    with pytest.raises(TransactionFailed, match="wrong vault"):
        market.cancel(vault=junk_vault, seller_tokens=alice_junk)
    with pytest.raises(TransactionFailed, match="wrong token account"):
        market.cancel(seller_tokens=market.mallory_gold)
    with pytest.raises(TransactionFailed, match="wrong token account"):
        market.cancel(seller_tokens=alice_junk)
