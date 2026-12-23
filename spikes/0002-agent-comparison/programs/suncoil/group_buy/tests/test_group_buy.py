"""Tests for group_buy.py: both outcomes of a sale, its limits, and attacks."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from suncoil.addresses import SYSTEM_PROGRAM, TOKEN_2022_PROGRAM, TOKEN_PROGRAM
from suncoil.client import (
    AccountInfo, Address, Keypair, LocalChain, Program, TransactionFailed, sol, token_address,
)

START = 1_800_000_000
DEADLINE = START + 3600
PRICE = 7
FUNDS = 1_000
U64_MAX = 2**64 - 1


@dataclass
class Shop:
    """One mint, one seller, and short ways to call the program."""

    chain: LocalChain
    program: Program
    issuer: Keypair
    mint: Address
    seller: Keypair

    def open(self, **changes: Any) -> Address:
        """Open a sale of 5 to 10 units; `changes` replace arguments and accounts."""
        values: dict[str, Any] = {
            "seller": self.seller, "mint": self.mint, "id": 1, "unit_price": PRICE, "min_units": 5, "max_units": 10,
            "deadline": DEADLINE, **changes,
        }
        sale: Address = self.program.Sale.address(seller=values["seller"], id=values["id"])
        values.setdefault("vault", token_address(owner=sale, mint=values["mint"]))
        self.program.open_sale(sale=sale, **values)
        return sale

    def buyer(self, funds: int = FUNDS) -> Keypair:
        wallet = self.chain.wallet()
        self.chain.mint_tokens(mint=self.mint, owner=wallet, authority=self.issuer, amount=funds)
        return wallet

    def tokens(self, owner: Keypair | Address) -> Address:
        return token_address(owner=owner, mint=self.mint)

    def balance(self, owner: Keypair | Address) -> int:
        return self.chain.token_balance(mint=self.mint, owner=owner)

    def order(self, buyer: Keypair, sale: Address, units: int, **changes: Any) -> None:
        accounts = {"buyer_tokens": self.tokens(buyer), "vault": self.tokens(sale), **changes}
        self.program.order(buyer=buyer, sale=sale, units=units, **accounts)

    def claim(self, sale: Address, **changes: Any) -> None:
        accounts = {"seller": self.seller, "seller_tokens": self.tokens(self.seller), "vault": self.tokens(sale),
                    **changes}
        self.program.claim(sale=sale, **accounts)

    def refund(self, buyer: Keypair, sale: Address, **changes: Any) -> None:
        accounts = {"buyer_tokens": self.tokens(buyer), "vault": self.tokens(sale), **changes}
        self.program.refund(buyer=buyer, sale=sale, **accounts)


@pytest.fixture
def shop(chain: LocalChain) -> Shop:
    chain.set_time(START)
    program = chain.load(Path(__file__).parents[1] / "group_buy.py")
    issuer, seller = chain.wallet(), chain.wallet()
    mint = chain.create_mint(authority=issuer, decimals=0)
    chain.create_token_account(payer=seller, owner=seller, mint=mint)
    return Shop(chain=chain, program=program, issuer=issuer, mint=mint, seller=seller)


def test_open_stores_the_terms(shop: Shop) -> None:
    sale = shop.program.Sale.at(shop.open(id=U64_MAX))
    assert (sale.seller, sale.id, sale.mint) == (shop.seller.address, U64_MAX, shop.mint)
    assert (sale.unit_price, sale.min_units, sale.max_units, sale.units) == (PRICE, 5, 10, 0)
    assert (sale.deadline, sale.claimed) == (DEADLINE, False)


def test_enough_orders(shop: Shop) -> None:
    sale, alice, bob = shop.open(), shop.buyer(), shop.buyer()
    shop.order(buyer=alice, sale=sale, units=1)
    shop.order(buyer=bob, sale=sale, units=2)
    shop.order(buyer=alice, sale=sale, units=2)
    order = shop.program.Order.get(sale=sale, buyer=alice)
    assert (order.sale, order.buyer, order.units) == (sale, alice.address, 3)
    assert shop.program.Sale.at(sale).units == 5
    assert (shop.balance(alice), shop.balance(bob), shop.balance(sale)) == (FUNDS - 21, FUNDS - 14, 35)

    shop.chain.set_time(DEADLINE - 1)
    with pytest.raises(TransactionFailed, match="still running"):
        shop.claim(sale)
    shop.chain.set_time(DEADLINE)
    with pytest.raises(TransactionFailed, match="enough units were ordered"):
        shop.refund(buyer=alice, sale=sale)
    shop.claim(sale)
    assert (shop.balance(shop.seller), shop.balance(sale)) == (35, 0)
    assert shop.program.Sale.at(sale).claimed

    # Once only, even if there are tokens in the vault again.
    shop.chain.mint_tokens(mint=shop.mint, owner=sale, authority=shop.issuer, amount=100)
    with pytest.raises(TransactionFailed, match="already claimed"):
        shop.claim(sale)
    with pytest.raises(TransactionFailed, match="enough units were ordered"):
        shop.refund(buyer=alice, sale=sale)


def test_too_few_orders(shop: Shop) -> None:
    sale, alice, bob = shop.open(), shop.buyer(), shop.buyer()
    lamports = shop.chain.balance(alice)
    shop.order(buyer=alice, sale=sale, units=1)
    shop.order(buyer=alice, sale=sale, units=1)
    shop.order(buyer=bob, sale=sale, units=2)
    shop.chain.set_time(DEADLINE - 1)
    with pytest.raises(TransactionFailed, match="still running"):
        shop.refund(buyer=alice, sale=sale)

    shop.chain.set_time(DEADLINE)
    with pytest.raises(TransactionFailed, match="not enough units were ordered"):
        shop.claim(sale)
    shop.refund(buyer=alice, sale=sale)
    assert shop.balance(alice) == FUNDS
    assert shop.chain.balance(alice) == lamports
    assert not shop.program.Order.exists(sale=sale, buyer=alice)
    with pytest.raises(TransactionFailed):
        shop.refund(buyer=alice, sale=sale)
    with pytest.raises(TransactionFailed, match="the sale has ended"):
        shop.order(buyer=alice, sale=sale, units=5)
    with pytest.raises(TransactionFailed, match="not enough units were ordered"):
        shop.claim(sale)
    shop.refund(buyer=bob, sale=sale)
    assert (shop.balance(bob), shop.balance(sale)) == (FUNDS, 0)


@pytest.mark.parametrize(argnames=("changes", "message"), argvalues=[
    ({"unit_price": 0}, "the price must be positive"),
    ({"min_units": 0}, "the minimum must be positive"),
    ({"min_units": 0, "max_units": 0}, "the minimum must be positive"),
    ({"max_units": 4}, "the maximum is below the minimum"),
    ({"deadline": START}, "the deadline is not in the future"),
    ({"deadline": -1}, "the deadline is not in the future"),
])
def test_wrong_terms(shop: Shop, changes: dict[str, int], message: str) -> None:
    with pytest.raises(TransactionFailed, match=message):
        shop.open(**changes)


def test_tightest_terms(shop: Shop) -> None:
    sale, alice = shop.open(min_units=1, max_units=1, unit_price=1, deadline=START + 1), shop.buyer()
    shop.order(buyer=alice, sale=sale, units=1)
    shop.chain.set_time(START + 1)
    shop.claim(sale)
    assert shop.balance(shop.seller) == 1


def test_a_sale_cannot_be_opened_twice(shop: Shop) -> None:
    sale, alice = shop.open(), shop.buyer()
    shop.order(buyer=alice, sale=sale, units=5)
    with pytest.raises(TransactionFailed):
        shop.open(unit_price=1)
    shop.chain.set_time(DEADLINE)
    shop.claim(sale)
    with pytest.raises(TransactionFailed):
        shop.open(deadline=DEADLINE + 10)


def test_limits_of_orders(shop: Shop) -> None:
    sale, alice, bob = shop.open(), shop.buyer(), shop.buyer(PRICE)
    with pytest.raises(TransactionFailed, match="at least one unit"):
        shop.order(buyer=alice, sale=sale, units=0)
    for units in (11, U64_MAX):
        with pytest.raises(TransactionFailed, match="not enough units left"):
            shop.order(buyer=alice, sale=sale, units=units)
    with pytest.raises(TransactionFailed):  # cannot pay
        shop.order(buyer=bob, sale=sale, units=2)
    shop.order(buyer=alice, sale=sale, units=9)
    with pytest.raises(TransactionFailed, match="not enough units left"):
        shop.order(buyer=alice, sale=sale, units=2)
    shop.chain.set_time(DEADLINE - 1)
    shop.order(buyer=bob, sale=sale, units=1)
    with pytest.raises(TransactionFailed, match="not enough units left"):
        shop.order(buyer=alice, sale=sale, units=1)


def test_order_at_the_deadline(shop: Shop) -> None:
    sale, alice = shop.open(), shop.buyer()
    shop.chain.set_time(DEADLINE)
    with pytest.raises(TransactionFailed, match="the sale has ended"):
        shop.order(buyer=alice, sale=sale, units=1)


def test_huge_amounts(shop: Shop) -> None:
    """A price that overflows is refused; the largest one that fits is paid out."""
    half = 2**63
    sale, alice = shop.open(unit_price=half, min_units=1, max_units=U64_MAX), shop.buyer(U64_MAX)
    with pytest.raises(TransactionFailed):
        shop.order(buyer=alice, sale=sale, units=2)
    shop.order(buyer=alice, sale=sale, units=1)
    with pytest.raises(TransactionFailed):
        shop.order(buyer=alice, sale=sale, units=1)
    shop.chain.set_time(DEADLINE)
    shop.claim(sale)
    assert shop.balance(shop.seller) == half


def test_other_token_accounts(shop: Shop) -> None:
    """Token accounts do not have to be associated ones."""
    sale, alice = shop.open(min_units=1), shop.buyer()
    failed = shop.open(id=2)
    shop.order(buyer=alice, sale=sale, units=1)
    shop.order(buyer=alice, sale=failed, units=1)
    shop.chain.set_time(DEADLINE)
    for owner, close in ((shop.seller, "claim"), (alice, "refund")):
        plain = plain_token_account(shop=shop, owner=owner.address)
        if close == "claim":
            shop.claim(sale, seller_tokens=plain)
        else:
            shop.refund(buyer=alice, sale=failed, buyer_tokens=plain)
        assert shop.chain.token_account(plain).amount == PRICE


def plain_token_account(shop: Shop, owner: Address) -> Address:
    """An empty token account at a random address."""
    model = shop.chain.account(shop.tokens(shop.seller))
    assert model is not None
    data = model.data[:32] + bytes(owner) + bytes(8) + model.data[72:]
    address = Keypair().address
    shop.chain.set_account(address=address, account=AccountInfo(
        lamports=model.lamports, owner=TOKEN_PROGRAM, data=data, executable=False))
    return address


def test_strangers_get_nothing(shop: Shop) -> None:
    good, bad = shop.open(), shop.open(id=2)
    alice, mallory = shop.buyer(), shop.buyer()
    shop.order(buyer=alice, sale=good, units=5)
    shop.order(buyer=alice, sale=bad, units=1)
    shop.order(buyer=mallory, sale=bad, units=1)
    with pytest.raises(TransactionFailed):  # pays with the tokens of somebody else
        shop.order(buyer=mallory, sale=good, units=1, buyer_tokens=shop.tokens(alice))
    shop.chain.set_time(DEADLINE)
    with pytest.raises(TransactionFailed, match="not your sale"):
        shop.claim(good, seller=mallory, seller_tokens=shop.tokens(mallory))
    order = shop.program.Order.address(sale=bad, buyer=alice)
    with pytest.raises(TransactionFailed, match="not your order"):
        shop.refund(buyer=mallory, sale=bad, order=order)


def test_order_of_another_sale(shop: Shop) -> None:
    """A cheap order is not paid back at the price of an expensive sale."""
    cheap, expensive = shop.open(unit_price=1), shop.open(id=2, unit_price=100)
    alice, mallory = shop.buyer(), shop.buyer()
    shop.order(buyer=alice, sale=expensive, units=4)
    shop.order(buyer=mallory, sale=cheap, units=4)
    shop.chain.set_time(DEADLINE)
    order = shop.program.Order.address(sale=cheap, buyer=mallory)
    with pytest.raises(TransactionFailed, match="not your order"):
        shop.refund(buyer=mallory, sale=expensive, order=order)
    with pytest.raises(TransactionFailed, match="wrong vault"):
        shop.refund(buyer=mallory, sale=cheap, vault=shop.tokens(expensive))


def test_wrong_vaults(shop: Shop) -> None:
    sale, other, alice = shop.open(), shop.open(id=2), shop.buyer()
    owned_by_sale = plain_token_account(shop=shop, owner=sale)
    for vault in (shop.tokens(other), shop.tokens(shop.seller), owned_by_sale):
        with pytest.raises(TransactionFailed, match="wrong vault"):
            shop.order(buyer=alice, sale=sale, units=5, vault=vault)
    shop.order(buyer=alice, sale=sale, units=5)
    shop.order(buyer=alice, sale=other, units=1)
    shop.chain.set_time(DEADLINE)
    with pytest.raises(TransactionFailed, match="wrong vault"):
        shop.claim(sale, vault=shop.tokens(other))
    with pytest.raises(TransactionFailed):  # the payment would be lost
        shop.claim(sale, seller_tokens=shop.tokens(sale))
    with pytest.raises(TransactionFailed):
        shop.refund(buyer=alice, sale=other, buyer_tokens=shop.tokens(other))


def test_open_with_a_wrong_vault(shop: Shop) -> None:
    sale = shop.program.Sale.address(seller=shop.seller, id=1)
    for vault in (shop.tokens(shop.seller), plain_token_account(shop=shop, owner=sale), Keypair().address):
        with pytest.raises(TransactionFailed):
            shop.open(vault=vault)


def test_other_mints(shop: Shop) -> None:
    sale, alice = shop.open(), shop.buyer()
    worthless = shop.chain.create_mint(authority=alice)
    tokens = shop.chain.mint_tokens(mint=worthless, owner=alice, authority=alice, amount=1000)
    with pytest.raises(TransactionFailed):
        shop.order(buyer=alice, sale=sale, units=1, buyer_tokens=tokens)
    modern = shop.chain.create_mint(authority=alice, token_program=TOKEN_2022_PROGRAM)
    address = shop.program.Sale.address(seller=shop.seller, id=2)
    vault = token_address(owner=address, mint=modern, token_program=TOKEN_2022_PROGRAM)
    with pytest.raises(TransactionFailed, match="classic token program"):
        shop.open(id=2, mint=modern, vault=vault)


def test_nobody_blocks_a_sale(shop: Shop) -> None:
    """SOL, vaults and tokens that arrive uninvited change nothing."""
    chain, alice, mallory = shop.chain, shop.buyer(), shop.buyer()
    sale = shop.program.Sale.address(seller=shop.seller, id=1)
    order = shop.program.Order.address(sale=sale, buyer=alice)
    for address in (sale, order):
        chain.transfer(source=mallory, target=address, lamports=sol(1))
    chain.mint_tokens(mint=shop.mint, owner=sale, authority=shop.issuer, amount=3)
    shop.open()
    shop.order(buyer=alice, sale=sale, units=5)
    chain.set_time(DEADLINE)
    shop.claim(sale)
    assert (shop.balance(shop.seller), shop.balance(sale)) == (5 * PRICE, 3)


def test_forged_sale(shop: Shop) -> None:
    """A copy of a sale that the program did not create is refused."""
    sale, alice = shop.open(), shop.buyer()
    real = shop.chain.account(sale)
    assert real is not None
    forged = Keypair().address
    for owner in (SYSTEM_PROGRAM, real.owner):
        shop.chain.set_account(address=forged, account=AccountInfo(
            lamports=real.lamports, owner=owner, data=real.data, executable=False))
        with pytest.raises(TransactionFailed):
            shop.order(buyer=alice, sale=forged, units=1, vault=shop.tokens(sale))


def test_the_seller_can_order(shop: Shop) -> None:
    sale = shop.open()
    shop.chain.mint_tokens(mint=shop.mint, owner=shop.seller, authority=shop.issuer, amount=70)
    shop.order(buyer=shop.seller, sale=sale, units=10)
    shop.chain.set_time(DEADLINE)
    shop.claim(sale)
    assert shop.balance(shop.seller) == 70
