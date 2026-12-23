"""A market for NFTs. The price is fixed, or falls with time (a Dutch
auction). A part of each sale goes to the creators."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, Wallet, account, close_account,
    close_token_account, create_token_account, i64, instruction, mul_div, now, require, struct, transfer_lamports,
    transfer_tokens, u16, u64,
)


@struct
class Creator:
    address: Address
    share: u16  # of 10,000, of the price


@account
class Royalty:
    """What the creators of one NFT get. It never changes."""

    mint: Address
    creators: Annotated[list[Creator], Max(5)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("royalty", self.mint)


@account
class Listing:
    seller: Address
    mint: Address
    first_price: u64
    last_price: u64
    starts_at: i64
    ends_at: i64  # from now on: the last price

    def seeds(self) -> tuple[Seed, ...]:
        return ("listing", self.mint)

    def price(self) -> u64:
        if now() >= self.ends_at:
            return self.last_price
        passed = u64(now() - self.starts_at)
        return self.first_price - mul_div(a=self.first_price - self.last_price, b=passed,
                                          divisor=u64(self.ends_at - self.starts_at))


@instruction
def set_royalty(
    authority: Payer, royalty: Init[Royalty], mint: Mint, creators: Annotated[list[Creator], Max(5)],
) -> None:
    """For whoever can still mint, so before the NFT is finished."""
    require(condition=mint.mint_authority == authority.key, message="only the mint authority")
    total: u64 = 0
    for creator in creators:
        total += u64(creator.share)
    require(condition=total <= 5000, message="at most half of the price")
    royalty.mint = mint.key
    royalty.creators = creators


@instruction
def set_no_royalty(payer: Payer, royalty: Init[Royalty], mint: Mint) -> None:
    """For a finished NFT whose creators asked for nothing."""
    require(condition=mint.mint_authority is None, message="the creators can still ask for a part")
    royalty.mint = mint.key


@instruction
def sell(
    seller: Payer, listing: Init[Listing], mint: Mint, source: Mut[TokenAccount], safe: Mut[AnyAccount],
    first_price: u64, last_price: u64, duration: i64,
) -> None:
    require(condition=mint.decimals == 0 and mint.supply == 1 and mint.mint_authority is None, message="not an NFT")
    require(condition=first_price >= last_price and duration >= 0, message="the price cannot rise")
    listing.seller = seller.key
    listing.mint = mint.key
    listing.first_price = first_price
    listing.last_price = last_price
    listing.starts_at = now()
    listing.ends_at = now() + duration
    create_token_account(payer=seller, account=safe, owner=listing, mint=mint)
    transfer_tokens(source=source, target=safe, authority=seller, amount=1, mint=mint)


@instruction
def cancel(
    seller: Mut[Signer], listing: Mut[Listing], mint: Mint, safe: Mut[TokenAccount], target: Mut[TokenAccount],
) -> None:
    require(condition=listing.seller == seller.key and listing.mint == mint.key, message="not your listing")
    transfer_tokens(source=safe, target=target, authority=listing, amount=1, mint=mint)
    close_token_account(account=safe, target=seller, authority=listing)
    close_account(account=listing, target=seller)


@instruction
def buy(
    buyer: Payer, seller: Mut[Wallet], listing: Mut[Listing], royalty: Royalty, mint: Mint, safe: Mut[TokenAccount],
    target: Mut[AnyAccount], creators: list[Mut[AnyAccount]], at_most: u64,
) -> u64:
    """``creators`` are those of the royalty, in the same order."""
    require(condition=listing.seller == seller.key and listing.mint == mint.key, message="wrong listing")
    require(condition=royalty.mint == mint.key, message="wrong royalty")
    price = listing.price()
    require(condition=price <= at_most, message="too expensive")

    require(condition=len(creators) == len(royalty.creators), message="pass every creator")
    left = price
    for i, receiver in enumerate(creators):
        creator = royalty.creators[i]
        require(condition=receiver.key == creator.address, message="wrong creator")
        part = mul_div(a=price, b=u64(creator.share), divisor=10_000)
        transfer_lamports(source=buyer, target=receiver, amount=part)
        left -= part
    transfer_lamports(source=buyer, target=seller, amount=left)

    create_token_account(payer=buyer, account=target, owner=buyer, mint=mint)
    transfer_tokens(source=safe, target=target, authority=listing, amount=1, mint=mint)
    close_token_account(account=safe, target=seller, authority=listing)
    close_account(account=listing, target=seller)
    return price
