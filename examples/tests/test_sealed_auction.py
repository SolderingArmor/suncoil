"""Tests for sealed_auction.py: hidden bids, the second price, and cheating."""

from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol, token_address

NOW = 1_800_000_000
TOKEN_ACCOUNT = 2_039_280  # rent, which the bidders pay for their own


@dataclass
class Sale:
    """One thing for sale, for at least 2 SOL."""

    chain: LocalChain
    program: Program
    seller: Keypair
    mint: Address
    auction: Address
    safe: Address
    secrets: dict[Address, tuple[int, bytes]] = field(default_factory=dict)

    def bid(self, amount: int, deposit: int | None = None) -> Keypair:
        bidder = self.chain.wallet()
        salt = sha256(bytes(bidder.address)).digest()
        self.secrets[bidder.address] = (amount, salt)
        hidden = sha256(bytes(self.auction) + bytes(bidder.address) + amount.to_bytes(length=8, byteorder="little")
                        + salt).digest()
        self.program.place_bid(bidder=bidder, auction=self.auction, hash=hidden,
                               deposit=amount if deposit is None else deposit)
        return bidder

    def bid_of(self, bidder: Keypair) -> Address:
        address: Address = self.program.Bid.address(auction=self.auction, bidder=bidder)
        return address

    def show(self, bidder: Keypair, amount: int | None = None) -> None:
        real, salt = self.secrets[bidder.address]
        self.program.show_bid(auction=self.auction, bid=self.bid_of(bidder), amount=real if amount is None else amount,
                              salt=salt)
        self.chain.advance(slots=1)

    def settle(self, bidder: Keypair, target: Address | None = None) -> None:
        self.program.settle(bidder=bidder.address, auction=self.auction, bid=self.bid_of(bidder), safe=self.safe,
                            target=target
                            or self.chain.create_token_account(payer=bidder, owner=bidder, mint=self.mint))

    def refund(self, bidder: Keypair) -> None:
        self.program.refund(bidder=bidder.address, auction=self.auction, bid=self.bid_of(bidder))

    def close(self) -> None:
        self.program.close(seller=self.seller, auction=self.auction, safe=self.safe,
                           target=token_address(owner=self.seller, mint=self.mint))


@pytest.fixture
def sale(chain: LocalChain) -> Sale:
    chain.set_time(NOW)
    program, seller = chain.load(Path(__file__).parents[1] / "sealed_auction.py"), chain.wallet()
    mint = chain.create_mint(authority=seller, decimals=0)
    source = chain.mint_tokens(mint=mint, owner=seller, authority=seller, amount=1)
    auction = program.Auction.address(seller=seller, number=1)
    safe = token_address(owner=auction, mint=mint)
    program.create(seller=seller, mint=mint, safe=safe, source=source, number=1, amount=1, lowest_price=sol(2),
                   bids_until=NOW + 100, shown_until=NOW + 200)
    return Sale(chain=chain, program=program, seller=seller, mint=mint, auction=auction, safe=safe)


@pytest.mark.parametrize(argnames="order", argvalues=[(0, 1, 2), (2, 1, 0), (1, 2, 0), (2, 0, 1)])
def test_the_winner_pays_the_second_price(sale: Sale, order: tuple[int, ...]) -> None:
    bidders = [sale.bid(amount=sol(3), deposit=sol(20)), sale.bid(sol(5)), sale.bid(amount=sol(9), deposit=sol(10))]
    sale.chain.set_time(NOW + 100)
    for i in order:
        sale.show(bidders[i])
    sale.chain.set_time(NOW + 200)
    with pytest.raises(expected_exception=TransactionFailed, match="for all bids first"):
        sale.close()
    with pytest.raises(expected_exception=TransactionFailed, match="this bid has won"):
        sale.refund(bidders[2])
    with pytest.raises(expected_exception=TransactionFailed, match="not the winner"):
        sale.settle(bidders[1])
    sale.settle(bidders[2])
    sale.refund(bidders[0])
    sale.refund(bidders[1])
    assert sale.chain.token_balance(mint=sale.mint, owner=bidders[2]) == 1
    spent = [sol(100) - sale.chain.balance(b.address) for b in bidders]
    assert spent == [0, TOKEN_ACCOUNT, sol(5) + TOKEN_ACCOUNT]
    before = sale.chain.balance(sale.seller.address)
    sale.close()
    assert sol(5) < sale.chain.balance(sale.seller.address) - before < sol(5.01)  # with the rent


def test_one_bid_pays_the_lowest_price(sale: Sale) -> None:
    only, too_low = sale.bid(sol(50)), sale.bid(sol(1))
    sale.chain.set_time(NOW + 100)
    sale.show(too_low)
    sale.show(only)
    assert (sale.program.Auction.at(sale.auction).price, sale.program.Auction.at(sale.auction).winner) \
        == (sol(2), only.address)


def test_the_first_of_two_equal_bids_wins(sale: Sale) -> None:
    first, second = sale.bid(sol(4)), sale.bid(sol(4))
    sale.chain.set_time(NOW + 100)
    sale.show(second)
    sale.show(first)
    state = sale.program.Auction.at(sale.auction)
    assert (state.price, state.winner) == (sol(4), second.address)


def test_nobody_bids_enough(sale: Sale) -> None:
    low, silent = sale.bid(sol(1)), sale.bid(sol(10))
    sale.chain.set_time(NOW + 100)
    sale.show(low)
    sale.chain.set_time(NOW + 200)
    with pytest.raises(expected_exception=TransactionFailed, match="not the time"):
        sale.show(silent)
    sale.refund(low)
    sale.refund(silent)
    assert sol(1) <= sol(100) - sale.chain.balance(silent.address) < sol(1.01)  # 10 % of 10 SOL
    sale.close()
    assert sale.chain.token_balance(mint=sale.mint, owner=sale.seller) == 1


def test_cheating(sale: Sale) -> None:
    alice, poor = sale.bid(amount=sol(5), deposit=sol(6)), sale.bid(amount=sol(8), deposit=sol(1))
    with pytest.raises(expected_exception=TransactionFailed, match="not the time"):  # others could still react
        sale.show(alice)
    with pytest.raises(expected_exception=TransactionFailed, match="bids can still be shown"):
        sale.refund(alice)
    sale.chain.set_time(NOW + 100)
    with pytest.raises(expected_exception=TransactionFailed, match="too late for a bid"):
        sale.bid(sol(9))
    with pytest.raises(expected_exception=TransactionFailed, match="this is not what was bid"):
        sale.show(bidder=alice, amount=sol(6))
    with pytest.raises(expected_exception=TransactionFailed, match="the deposit does not cover"):
        sale.show(poor)
    sale.show(alice)
    with pytest.raises(expected_exception=TransactionFailed, match="shown already"):
        sale.show(alice)
    sale.chain.set_time(NOW + 200)
    mallory = sale.chain.wallet()
    theirs = sale.chain.create_token_account(payer=mallory, owner=mallory, mint=sale.mint)
    with pytest.raises(expected_exception=TransactionFailed, match="the tokens belong to the winner"):
        sale.settle(bidder=alice, target=theirs)
    with pytest.raises(expected_exception=TransactionFailed, match="not this bidder"):
        sale.program.refund(bidder=mallory.address, auction=sale.auction, bid=sale.bid_of(poor))


def test_a_copied_bid_is_worth_nothing(sale: Sale) -> None:
    alice, mallory = sale.bid(sol(5)), sale.chain.wallet()
    copied = sale.program.Bid.at(sale.bid_of(alice)).hash
    sale.program.place_bid(bidder=mallory, auction=sale.auction, hash=copied, deposit=sol(5))
    sale.chain.set_time(NOW + 100)
    sale.secrets[mallory.address] = sale.secrets[alice.address]
    with pytest.raises(expected_exception=TransactionFailed, match="this is not what was bid"):
        sale.show(mallory)


def test_nothing_ends_too_early(sale: Sale) -> None:
    low, high = sale.bid(sol(3)), sale.bid(sol(5))
    sale.chain.set_time(NOW + 100)
    sale.show(low)
    with pytest.raises(expected_exception=TransactionFailed, match="bids can still be shown"):
        sale.settle(low)  # the best until now
    sale.show(high)
    sale.chain.set_time(NOW + 200)
    sale.settle(high)


def test_wrong_auctions(sale: Sale) -> None:
    source = sale.chain.mint_tokens(mint=sale.mint, owner=sale.seller, authority=sale.seller, amount=1)
    auction: Address = sale.program.Auction.address(seller=sale.seller, number=2)

    def create(amount: int = 1, lowest_price: int = 1, bids_until: int = NOW + 1, shown_until: int = NOW + 2) -> None:
        sale.program.create(seller=sale.seller, mint=sale.mint, safe=token_address(owner=auction, mint=sale.mint),
                            source=source, number=2, amount=amount, lowest_price=lowest_price, bids_until=bids_until,
                            shown_until=shown_until)

    with pytest.raises(expected_exception=TransactionFailed, match="an amount and a price are needed"):
        create(amount=0)
    with pytest.raises(expected_exception=TransactionFailed, match="an amount and a price are needed"):
        create(lowest_price=0)
    for bids_until, shown_until in ((NOW, NOW + 2), (NOW + 1, NOW + 1)):
        with pytest.raises(expected_exception=TransactionFailed, match="first bids, then the time to show them"):
            create(bids_until=bids_until, shown_until=shown_until)
    create()


def test_the_seller_cannot_stop_the_auction(sale: Sale) -> None:
    """Without bids, only the time keeps the tokens in the safe."""
    sale.chain.set_time(NOW + 199)
    with pytest.raises(expected_exception=TransactionFailed, match="bids can still be shown"):
        sale.close()
    sale.chain.set_time(NOW + 200)
    sale.close()
