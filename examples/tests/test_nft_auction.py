"""Tests for nft_auction.py."""

from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol, token_address

HOUR = 3600


class Auction:
    """A running auction for one token; the lowest bid is 1 SOL."""

    def __init__(self, chain: LocalChain) -> None:
        self.chain = chain
        self.program: Program = chain.load(Path(__file__).parents[1] / "nft_auction.py")
        self.seller = chain.wallet()
        self.mint = chain.create_mint(authority=self.seller, decimals=0)
        source = chain.mint_tokens(mint=self.mint, owner=self.seller, authority=self.seller, amount=1)
        self.address = self.program.Auction.address(seller=self.seller, mint=self.mint, number=1)
        self.safe = token_address(owner=self.address, mint=self.mint)
        self.program.start(seller=self.seller, mint=self.mint, source=source, safe=self.safe, number=1, amount=1,
                           lowest=sol(1), duration=HOUR)

    def bid_of(self, bidder: Keypair) -> Address:
        address: Address = self.program.Bid.address(auction=self.address, bidder=bidder)
        return address

    def place(self, bidder: Keypair, amount: int) -> None:
        self.program.place(bidder=bidder, auction=self.address, bid=self.bid_of(bidder), amount=amount)

    def take_back(self, bidder: Keypair, bid: Address | None = None) -> None:
        self.program.take_back(bidder=bidder, auction=self.address, bid=bid or self.bid_of(bidder))

    def finish(self, winner: Keypair, **changes: Address) -> None:
        accounts = {"auction": self.address, "bid": self.bid_of(winner), "seller": self.seller.address,
                    "winner": winner.address, "mint": self.mint, "safe": self.safe,
                    "target": token_address(owner=winner, mint=self.mint), **changes}
        self.program.finish(payer=self.chain.wallet(), **accounts)


@pytest.fixture
def auction(chain: LocalChain) -> Auction:
    return Auction(chain)


def test_auction(auction: Auction) -> None:
    chain = auction.chain
    alice, bob = chain.wallet(), chain.wallet()
    with pytest.raises(TransactionFailed, match="bid more"):
        auction.place(bidder=alice, amount=sol(1) - 1)
    auction.place(bidder=alice, amount=sol(1))
    with pytest.raises(TransactionFailed, match="bid more"):
        auction.place(bidder=bob, amount=sol(1))
    auction.place(bidder=bob, amount=sol(2))
    auction.place(bidder=alice, amount=sol(3))  # pays only 2 more
    assert chain.balance(alice) > sol(100) - sol(3) - sol(1) // 100
    with pytest.raises(TransactionFailed, match="you have the highest bid"):
        auction.take_back(alice)
    auction.take_back(bob)
    assert chain.balance(bob) > sol(100) - sol(1) // 100
    with pytest.raises(TransactionFailed, match="still running"):
        auction.finish(alice)
    chain.advance(seconds=HOUR + 1)
    with pytest.raises(TransactionFailed, match="the auction is over"):
        auction.place(bidder=bob, amount=sol(4))
    before = chain.balance(auction.seller)
    auction.finish(alice)
    assert chain.token_balance(mint=auction.mint, owner=alice) == 1
    assert chain.balance(auction.seller) > before + sol(3)
    for again in (auction.finish, auction.take_back):
        with pytest.raises(TransactionFailed):
            again(alice)


def test_late_bids_give_more_time(auction: Auction) -> None:
    alice, bob = auction.chain.wallet(), auction.chain.wallet()
    auction.chain.advance(seconds=HOUR - 1)
    auction.place(bidder=alice, amount=sol(1))
    auction.chain.advance(seconds=200)
    auction.place(bidder=bob, amount=sol(2))
    auction.chain.advance(seconds=299)
    with pytest.raises(TransactionFailed, match="still running"):
        auction.finish(bob)
    auction.chain.advance(seconds=1)
    auction.finish(bob)


def test_attacks(auction: Auction) -> None:
    chain = auction.chain
    alice, mallory = chain.wallet(), chain.wallet()
    auction.place(bidder=mallory, amount=sol(1))
    auction.place(bidder=alice, amount=sol(2))
    with pytest.raises(TransactionFailed, match="not your bid"):
        auction.take_back(bidder=mallory, bid=auction.bid_of(alice))
    chain.advance(seconds=HOUR)
    with pytest.raises(TransactionFailed, match="wrong winner"):
        auction.finish(mallory)
    with pytest.raises(TransactionFailed, match="wrong bid"):  # pays the seller with a lower bid
        auction.finish(winner=alice, bid=auction.bid_of(mallory))
    with pytest.raises(TransactionFailed, match="wrong seller"):
        auction.finish(winner=alice, seller=mallory.address)
    with pytest.raises(TransactionFailed, match="wrong safe"):  # an empty one, to keep the NFT locked
        auction.finish(winner=alice, safe=chain.create_token_account(payer=mallory, owner=mallory, mint=auction.mint))
    with pytest.raises(TransactionFailed):  # the NFT to somebody else
        auction.finish(winner=alice, target=token_address(owner=mallory, mint=auction.mint))
    auction.finish(alice)
    auction.take_back(mallory)


def test_stop(auction: Auction) -> None:
    alice, target = auction.chain.wallet(), token_address(owner=auction.seller, mint=auction.mint)
    accounts = {"auction": auction.address, "mint": auction.mint, "safe": auction.safe, "target": target}
    with pytest.raises(TransactionFailed, match="not your auction"):
        auction.program.stop(seller=alice, **accounts)
    auction.program.stop(seller=auction.seller, **accounts)
    assert auction.chain.token_balance(mint=auction.mint, owner=auction.seller) == 1
    with pytest.raises(TransactionFailed, match="the auction is over"):
        auction.place(bidder=alice, amount=sol(5))


def test_stop_with_a_bid(auction: Auction) -> None:
    auction.place(bidder=auction.chain.wallet(), amount=sol(1))
    with pytest.raises(TransactionFailed, match="there is a bid already"):
        auction.program.stop(seller=auction.seller, auction=auction.address, mint=auction.mint, safe=auction.safe,
                             target=token_address(owner=auction.seller, mint=auction.mint))


def test_an_auction_needs_a_price_and_time(auction: Auction) -> None:
    chain, seller = auction.chain, auction.seller
    source = chain.mint_tokens(mint=auction.mint, owner=seller, authority=seller, amount=1)
    address = auction.program.Auction.address(seller=seller, mint=auction.mint, number=2)

    def start(lowest: int, duration: int) -> None:
        auction.program.start(seller=seller, mint=auction.mint, source=source, number=2, amount=1, lowest=lowest,
                              safe=token_address(owner=address, mint=auction.mint), duration=duration)

    for lowest, duration in ((0, HOUR), (1, 0), (1, -1)):
        with pytest.raises(TransactionFailed, match="an auction needs a lowest price and time"):
            start(lowest=lowest, duration=duration)
    start(lowest=1, duration=1)


def test_the_seller_cannot_block_the_winner(auction: Auction) -> None:
    """Even if the wallet of the seller is a program now."""
    chain, alice = auction.chain, auction.chain.wallet()
    auction.place(bidder=alice, amount=sol(3))
    chain.advance(seconds=HOUR + 1)
    chain.become_program(auction.seller)
    before = chain.balance(auction.seller)
    auction.finish(alice)
    assert chain.token_balance(mint=auction.mint, owner=alice) == 1
    assert chain.balance(auction.seller) > before + sol(3)
