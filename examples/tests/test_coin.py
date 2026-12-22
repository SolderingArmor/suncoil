"""Tests for coin.py."""

from pathlib import Path

import pytest

from suncoil.client import Keypair, LocalChain, TransactionFailed, sol, token_address


def test_buy_and_sell(chain: LocalChain) -> None:
    shop = chain.load(Path(__file__).parents[1] / "coin.py")
    coin, buyer = Keypair(), chain.wallet(sol(10))
    shop.open_shop(creator=chain.wallet(), shop=shop.Shop.address(coin=coin), coin=coin, price=sol(1))
    tokens = token_address(buyer, coin)
    account = shop.Shop.address(coin=coin)
    rent = chain.balance(account)
    shop.buy(buyer=buyer, shop=account, coin=coin.address, tokens=tokens, amount=3)
    assert chain.token_balance(coin, buyer) == 3
    shop.sell(seller=buyer, shop=account, coin=coin.address, tokens=tokens, amount=2)
    assert chain.token_balance(coin, buyer) == 1
    assert chain.balance(account) == rent + sol(1)
    with pytest.raises(TransactionFailed, match="insufficient funds"):
        shop.sell(seller=buyer, shop=account, coin=coin.address, tokens=tokens, amount=2)
