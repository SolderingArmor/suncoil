"""Tests for nft_market.py."""

from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol, token_address
from suncoil.client.tokens import set_mint_authority

HOUR = 3600


class Market:
    """The program with one NFT, which belongs to ``seller``."""

    def __init__(self, chain: LocalChain) -> None:
        self.chain = chain
        self.program: Program = chain.load(Path(__file__).parents[1] / "nft_market.py")
        self.seller, self.buyer = chain.wallet(), chain.wallet()
        self.artist, self.studio = chain.wallet().address, chain.wallet().address
        self.nft = chain.create_mint(authority=self.seller, decimals=0)
        self.listing = self.program.Listing.address(mint=self.nft)
        self.safe = token_address(owner=self.listing, mint=self.nft)

    def finish_nft(self, creators: list[tuple[Address, int]]) -> None:
        self.program.set_royalty(authority=self.seller, mint=self.nft,
                                 creators=[{"address": address, "share": share} for address, share in creators])
        self.chain.mint_tokens(mint=self.nft, owner=self.seller, authority=self.seller, amount=1)
        self.chain.send(set_mint_authority(mint=self.nft, authority=self.seller, new_authority=None))

    def sell(self, first: int, last: int, duration: int = 0) -> None:
        self.program.sell(seller=self.seller, mint=self.nft, source=token_address(owner=self.seller, mint=self.nft),
                          safe=self.safe,
                          first_price=first, last_price=last, duration=duration)

    def buy(self, creators: list[Address], at_most: int = sol(50), seller: Address | None = None) -> int:
        returned = self.program.buy(
            buyer=self.buyer, seller=seller or self.seller.address, listing=self.listing,
            royalty=self.program.Royalty.address(mint=self.nft), mint=self.nft, safe=self.safe,
            target=token_address(owner=self.buyer, mint=self.nft), creators=creators, at_most=at_most).returned
        assert isinstance(returned, int)
        return returned


@pytest.fixture
def market(chain: LocalChain) -> Market:
    return Market(chain)


def test_fixed_price_with_royalties(market: Market) -> None:
    chain = market.chain
    market.finish_nft([(market.artist, 500), (market.studio, 250)])
    before = [chain.balance(who) for who in (market.seller, market.artist, market.studio)]
    market.sell(first=sol(10), last=sol(10))
    assert market.buy([market.artist, market.studio]) == sol(10)
    after = [chain.balance(who) for who in (market.seller, market.artist, market.studio)]
    assert after[1] - before[1] == sol(10) * 5 // 100
    assert after[2] - before[2] == sol(10) * 25 // 1000
    assert after[0] - before[0] >= sol(10) * 925 // 1000 - 20_000  # all rent is back
    assert chain.token_balance(mint=market.nft, owner=market.buyer) == 1
    assert chain.account(market.listing) is None and chain.account(market.safe) is None


def test_the_creator_sells(market: Market) -> None:
    """The first sale: seller and creator are the same person."""
    market.finish_nft([(market.seller.address, 1000)])
    market.sell(first=sol(1), last=sol(1))
    assert market.buy([market.seller.address]) == sol(1)


def test_falling_price(market: Market) -> None:
    market.finish_nft([])
    market.sell(first=sol(10), last=sol(2), duration=8 * HOUR)
    market.chain.advance(seconds=2 * HOUR)
    with pytest.raises(TransactionFailed, match="too expensive"):
        market.buy(creators=[], at_most=sol(8) - 1)
    assert market.buy(creators=[], at_most=sol(8)) == sol(8)


def test_last_price(market: Market) -> None:
    market.finish_nft([])
    market.sell(first=sol(10), last=sol(2), duration=HOUR)
    market.chain.advance(seconds=HOUR * 100)
    assert market.buy([]) == sol(2)


def test_creators_cannot_be_left_out(market: Market) -> None:
    market.finish_nft([(market.artist, 500), (market.studio, 250)])
    market.sell(first=sol(1), last=sol(1))
    for creators in ([], [market.artist], [market.artist] * 2, [market.studio, market.artist], [market.buyer.address] * 2):
        with pytest.raises(TransactionFailed, match="creator|error 2040"):
            market.buy(creators)
    with pytest.raises(TransactionFailed, match="wrong listing"):
        market.buy(creators=[market.artist, market.studio], seller=market.artist)


def test_who_sets_royalties(market: Market) -> None:
    mallory = market.chain.wallet()
    with pytest.raises(TransactionFailed, match="only the mint authority"):
        market.program.set_royalty(authority=mallory, mint=market.nft, creators=[])
    with pytest.raises(TransactionFailed, match="can still ask"):
        market.program.set_no_royalty(payer=mallory, mint=market.nft)
    with pytest.raises(TransactionFailed, match="at most half"):
        market.program.set_royalty(authority=market.seller, mint=market.nft,
                                   creators=[{"address": mallory.address, "share": 5001}])


def test_cancel(market: Market) -> None:
    market.finish_nft([])
    market.sell(first=sol(1), last=sol(1))
    target = token_address(owner=market.seller, mint=market.nft)
    accounts = {"listing": market.listing, "mint": market.nft, "safe": market.safe}
    with pytest.raises(TransactionFailed, match="not your listing"):
        market.program.cancel(seller=market.buyer, target=target, **accounts)
    market.program.cancel(seller=market.seller, target=target, **accounts)
    assert market.chain.token_balance(mint=market.nft, owner=market.seller) == 1
    with pytest.raises(TransactionFailed):
        market.buy([])


def test_only_nfts(market: Market) -> None:
    market.chain.mint_tokens(mint=market.nft, owner=market.seller, authority=market.seller, amount=2)
    with pytest.raises(TransactionFailed, match="not an NFT"):
        market.sell(first=1, last=1)


def test_the_price_cannot_rise(market: Market) -> None:
    market.finish_nft([])
    for last, duration in ((sol(1) + 1, HOUR), (sol(1), -1)):
        with pytest.raises(TransactionFailed, match="the price cannot rise"):
            market.sell(first=sol(1), last=last, duration=duration)


def test_a_creator_cannot_block_sales(market: Market) -> None:
    """Even if the wallet of the creator is a program now."""
    market.finish_nft([(market.artist, 500), (market.studio, 250)])
    market.sell(first=sol(10), last=sol(10))
    market.chain.become_program(market.artist)
    before = market.chain.balance(market.artist)
    assert market.buy([market.artist, market.studio]) == sol(10)
    assert market.chain.balance(market.artist) == before + sol(10) * 5 // 100
