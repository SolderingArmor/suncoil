"""An auction where nobody sees the bids of others. First everybody sends only
a hash of their bid, then all show what they bid. The highest bid wins, and
pays the second highest price, so the best strategy is to bid what the thing
is worth to you."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Exactly, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    close_account, close_token_account, create_token_account, i64, instruction, now, require, sha256, transfer_lamports,
    transfer_tokens, u64,
)

PENALTY: u64 = 10  # percent of the deposit, for bids that are never shown

Hash = Annotated[bytes, Exactly(32)]


@account
class Auction:
    seller: Address
    number: u64
    mint: Address
    safe: Address
    bids_until: i64
    shown_until: i64
    winner: Address | None
    highest: u64
    price: u64  # what the winner pays: the second highest bid
    open_bids: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("auction", self.seller, self.number)


@account
class Bid:
    auction: Address
    bidder: Address
    hash: Hash
    deposit: u64  # in this account; at least the bid, better more to hide it
    is_shown: bool

    def seeds(self) -> tuple[Seed, ...]:
        return ("bid", self.auction, self.bidder)


@instruction
def create(
    seller: Payer, auction: Init[Auction], mint: Mint, safe: Mut[AnyAccount], source: Mut[TokenAccount], number: u64,
    amount: u64, lowest_price: u64, bids_until: i64, shown_until: i64,
) -> None:
    """Sells ``amount`` tokens at once; for an NFT that is 1."""
    require(condition=amount > 0 and lowest_price > 0, message="an amount and a price are needed")
    require(condition=now() < bids_until < shown_until, message="first bids, then the time to show them")
    create_token_account(payer=seller, account=safe, owner=auction, mint=mint)
    auction.seller = seller.key
    auction.number = number
    auction.mint = mint.key
    auction.safe = safe.key
    auction.bids_until = bids_until
    auction.shown_until = shown_until
    auction.price = lowest_price
    transfer_tokens(source=source, target=safe, authority=seller, amount=amount)


@instruction
def place_bid(bidder: Payer, auction: Mut[Auction], bid: Init[Bid], hash: Hash, deposit: u64) -> None:
    """``hash`` is ``sha256(auction, bidder, amount, salt)`` with 32 random
    bytes as the salt. With the bidder in it, nobody can copy a bid."""
    require(condition=now() < auction.bids_until, message="too late for a bid")
    bid.auction = address_of(auction)
    bid.bidder = bidder.key
    bid.hash = hash
    bid.deposit = deposit
    auction.open_bids += 1
    transfer_lamports(source=bidder, target=bid, amount=deposit)


@instruction
def show_bid(auction: Mut[Auction], bid: Mut[Bid], amount: u64, salt: Hash) -> None:
    """Anybody who knows the salt can send this."""
    require(condition=bid.auction == address_of(auction), message="bid in another auction")
    require(condition=auction.bids_until <= now() < auction.shown_until, message="not the time to show bids")
    require(condition=not bid.is_shown, message="shown already")
    require(condition=sha256(bid.auction, bid.bidder, amount, salt) == bid.hash, message="this is not what was bid")
    require(condition=amount <= bid.deposit, message="the deposit does not cover this bid")
    bid.is_shown = True
    if amount > auction.highest and amount >= auction.price:
        # The lowest price counts like a bid of the seller.
        auction.price = max(auction.price, auction.highest)
        auction.highest = amount
        auction.winner = bid.bidder
    elif amount > auction.price:
        auction.price = amount


@instruction
def settle(
    bidder: Mut[AnyAccount], auction: Mut[Auction], bid: Mut[Bid], safe: Mut[TokenAccount], target: Mut[TokenAccount],
) -> None:
    """The winner gets the tokens, and what they paid too much."""
    require(condition=bid.auction == address_of(auction) and safe.key == auction.safe,
            message="accounts of another auction")
    require(condition=now() >= auction.shown_until, message="bids can still be shown")
    require(condition=auction.winner == bid.bidder and bidder.key == bid.bidder, message="not the winner")
    require(condition=target.owner == bid.bidder, message="the tokens belong to the winner")
    auction.open_bids -= 1
    transfer_tokens(source=safe, target=target, authority=auction, amount=safe.amount)
    # Not to the seller directly: a payment to somebody else can fail.
    transfer_lamports(source=bid, target=auction, amount=auction.price)
    close_account(account=bid, target=bidder)


@instruction
def refund(bidder: Mut[AnyAccount], auction: Mut[Auction], bid: Mut[Bid]) -> None:
    """The deposit goes back to everybody who did not win."""
    require(condition=bid.auction == address_of(auction) and bidder.key == bid.bidder, message="not this bidder")
    require(condition=now() >= auction.shown_until, message="bids can still be shown")
    require(condition=auction.winner != bid.bidder, message="this bid has won")
    if not bid.is_shown:
        transfer_lamports(source=bid, target=auction, amount=bid.deposit * PENALTY // 100)
    auction.open_bids -= 1
    close_account(account=bid, target=bidder)


@instruction
def close(seller: Mut[Signer], auction: Mut[Auction], safe: Mut[TokenAccount], target: Mut[TokenAccount]) -> None:
    """The seller gets the money, or the tokens if nobody bid enough."""
    require(condition=auction.seller == seller.key and safe.key == auction.safe, message="not your auction")
    require(condition=now() >= auction.shown_until, message="bids can still be shown")
    require(condition=auction.open_bids == 0, message="send `settle` and `refund` for all bids first")
    if safe.amount > 0:
        transfer_tokens(source=safe, target=target, authority=auction, amount=safe.amount)
    close_token_account(account=safe, target=seller, authority=auction)
    close_account(account=auction, target=seller)
