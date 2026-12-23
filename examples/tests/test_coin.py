"""Tests for coin.py."""

from pathlib import Path

import pytest

from suncoil.client import Keypair, LocalChain, TransactionFailed, sol, token_address


def test_buy_and_sell(chain: LocalChain) -> None:
    shop = chain.load(Path(__file__).parents[1] / "coin.py")
    coin, buyer = Keypair(), chain.wallet(sol(10))
    shop.open_shop(creator=chain.wallet(), shop=shop.Shop.address(coin=coin), coin=coin, price=sol(1))
    tokens = token_address(owner=buyer, mint=coin)
    account = shop.Shop.address(coin=coin)
    rent = chain.balance(account)
    shop.buy(buyer=buyer, shop=account, coin=coin.address, tokens=tokens, amount=3)
    assert chain.token_balance(mint=coin, owner=buyer) == 3
    shop.sell(seller=buyer, shop=account, coin=coin.address, tokens=tokens, amount=2)
    assert chain.token_balance(mint=coin, owner=buyer) == 1
    assert chain.balance(account) == rent + sol(1)
    with pytest.raises(expected_exception=TransactionFailed, match="insufficient funds"):
        shop.sell(seller=buyer, shop=account, coin=coin.address, tokens=tokens, amount=2)


def test_a_coin_of_another_shop(chain: LocalChain) -> None:
    program = chain.load(Path(__file__).parents[1] / "coin.py")
    cheap, dear, buyer = Keypair(), Keypair(), chain.wallet(sol(10))
    for coin, price in ((cheap, 1), (dear, sol(1))):
        program.open_shop(creator=chain.wallet(), shop=program.Shop.address(coin=coin), coin=coin, price=price)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong coin"):
        program.buy(buyer=buyer, shop=program.Shop.address(coin=cheap), coin=dear.address,
                    tokens=token_address(owner=buyer, mint=dear), amount=1)


def test_a_coin_is_not_free(chain: LocalChain) -> None:
    program = chain.load(Path(__file__).parents[1] / "coin.py")
    creator, coin = chain.wallet(), Keypair()
    with pytest.raises(expected_exception=TransactionFailed, match="the price must be positive"):
        program.open_shop(creator=creator, shop=program.Shop.address(coin=coin), coin=coin, price=0)
    program.open_shop(creator=creator, shop=program.Shop.address(coin=coin), coin=coin, price=1)
