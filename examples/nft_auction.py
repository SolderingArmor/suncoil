"""An auction for an NFT, or for any other tokens. The highest bid wins.

The money of each bidder is in an account of its own, and who loses takes it
back. If a new bid paid the old one back, somebody could bid from an account
that cannot receive money, and nobody could bid higher."""

from suncoil import (
    Address, AnyAccount, Init, InitIfNeeded, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    close_account, close_token_account, create_token_account, i64, instruction, now, require, transfer_lamports,
    transfer_tokens, u64,
)

EXTENSION: i64 = 5 * 60  # after the last bid, so that others can answer


@account
class Auction:
    seller: Address
    mint: Address
    number: u64  # so that a seller can have more than one for a mint
    safe: Address  # anybody can create more token accounts for the auction; only this one counts
    ends_at: i64
    lowest: u64
    bidder: Address | None
    highest: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("auction", self.seller, self.mint, self.number)


@account
class Bid:
    auction: Address
    bidder: Address
    amount: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("bid", self.auction, self.bidder)


@instruction
def start(
    seller: Payer, auction: Init[Auction], mint: Mint, source: Mut[TokenAccount], safe: Mut[AnyAccount], number: u64,
    amount: u64, lowest: u64, duration: i64,
) -> None:
    require(lowest > 0 and duration > 0, "an auction needs a lowest price and time")
    auction.seller = seller.key
    auction.mint = mint.key
    auction.number = number
    auction.safe = safe.key
    auction.ends_at = now() + duration
    auction.lowest = lowest
    create_token_account(payer=seller, account=safe, owner=auction, mint=mint)
    transfer_tokens(source=source, target=safe, authority=seller, amount=amount, mint=mint)


@instruction
def place(bidder: Payer, auction: Mut[Auction], bid: InitIfNeeded[Bid], amount: u64) -> None:
    """``amount`` is the whole bid. An earlier one of the same person counts."""
    require(now() < auction.ends_at, "the auction is over")
    require(amount >= auction.lowest and amount > auction.highest, "bid more")
    bid.auction = address_of(auction)
    bid.bidder = bidder.key
    added = amount - bid.amount
    bid.amount = amount
    auction.bidder = bidder.key
    auction.highest = amount
    auction.ends_at = max(auction.ends_at, now() + EXTENSION)
    transfer_lamports(source=bidder, target=bid, amount=added)


@instruction
def take_back(bidder: Mut[Signer], auction: Auction, bid: Mut[Bid]) -> None:
    """For everybody but the highest bidder, at any time."""
    require(bid.bidder == bidder.key and bid.auction == address_of(auction), "not your bid")
    require(auction.bidder != bidder.key, "you have the highest bid")
    close_account(account=bid, target=bidder)


@instruction
def finish(
    payer: Payer, auction: Auction, bid: Mut[Bid], seller: Mut[AnyAccount], winner: Mut[AnyAccount], mint: Mint,
    safe: Mut[TokenAccount], target: Mut[AnyAccount],
) -> None:
    """Anybody can call this when the time is over."""
    require(now() >= auction.ends_at, "the auction is still running")
    require(auction.seller == seller.key and auction.mint == mint.key, "wrong seller")
    require(auction.bidder == winner.key, "wrong winner")
    require(bid.auction == address_of(auction) and bid.bidder == winner.key, "wrong bid")
    require(auction.safe == safe.key, "wrong safe")
    create_token_account(payer=payer, account=target, owner=winner, mint=mint)
    transfer_tokens(source=safe, target=target, authority=auction, amount=safe.amount, mint=mint)
    close_token_account(account=safe, target=seller, authority=auction)
    transfer_lamports(source=bid, target=seller, amount=bid.amount)
    close_account(account=bid, target=winner)


@instruction
def stop(
    seller: Mut[Signer], auction: Mut[Auction], mint: Mint, safe: Mut[TokenAccount], target: Mut[TokenAccount],
) -> None:
    """The seller takes the tokens back. Only without bids."""
    require(auction.seller == seller.key and auction.mint == mint.key, "not your auction")
    require(auction.bidder is None, "there is a bid already")
    require(auction.safe == safe.key, "wrong safe")
    auction.ends_at = 0
    transfer_tokens(source=safe, target=target, authority=auction, amount=safe.amount, mint=mint)
    close_token_account(account=safe, target=seller, authority=auction)
