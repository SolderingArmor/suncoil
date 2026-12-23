"""Swap tokens without trust: one side offers, anyone can accept."""

from suncoil import (
    Address, AnyAccount, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, Wallet, account, address_of, close_account,
    close_token_account, create_token_account, instruction, require, transfer_tokens, u64,
)


@account
class Offer:
    maker: Address
    id: u64
    offered_mint: Address
    wanted_mint: Address
    wanted_amount: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("offer", self.maker, self.id)


@instruction
def make_offer(maker: Payer, offer: Init[Offer], offered_mint: Mint, wanted_mint: Mint, id: u64,
               wanted_amount: u64) -> None:
    require(wanted_amount > 0, "ask for something in return")
    offer.maker = maker.key
    offer.id = id
    offer.offered_mint = offered_mint.key
    offer.wanted_mint = wanted_mint.key
    offer.wanted_amount = wanted_amount


@instruction
def fund(maker: Payer, offer: Offer, id: u64, offered_mint: Mint, source: Mut[TokenAccount],
         safe: Mut[AnyAccount], amount: u64) -> None:
    """Moves the offered tokens into a token account of the offer itself."""
    require(offer.maker == maker.key and offer.id == id, "not your offer")
    require(offer.offered_mint == offered_mint.key, "wrong mint")
    create_token_account(payer=maker, account=safe, owner=offer, mint=offered_mint)
    transfer_tokens(source=source, target=safe, authority=maker, amount=amount)


@instruction
def accept(
    taker: Payer, maker: Mut[Wallet], offer: Mut[Offer], id: u64, wanted_mint: Mint, safe: Mut[TokenAccount],
    payment: Mut[TokenAccount], maker_receives: Mut[TokenAccount], taker_receives: Mut[TokenAccount],
    expected_amount: u64,
) -> None:
    require(offer.maker == maker.key and offer.id == id, "wrong maker")
    require(offer.wanted_mint == wanted_mint.key, "wrong mint")
    require(safe.owner == address_of(offer) and safe.mint == offer.offered_mint, "wrong safe")
    require(maker_receives.owner == offer.maker and maker_receives.mint == offer.wanted_mint, "wrong account")
    # The maker must not be able to empty the safe right before the swap.
    require(safe.amount >= expected_amount, "the offer has changed")

    transfer_tokens(source=payment, target=maker_receives, authority=taker, amount=offer.wanted_amount)
    transfer_tokens(source=safe, target=taker_receives, authority=offer, amount=safe.amount)
    close_token_account(account=safe, target=maker, authority=offer)
    close_account(account=offer, target=maker)


@instruction
def cancel(maker: Mut[Signer], offer: Mut[Offer], id: u64, safe: Mut[TokenAccount],
           refund: Mut[TokenAccount]) -> None:
    require(offer.maker == maker.key and offer.id == id, "not your offer")
    require(safe.owner == address_of(offer) and safe.mint == offer.offered_mint, "wrong safe")
    transfer_tokens(source=safe, target=refund, authority=offer, amount=safe.amount)
    close_token_account(account=safe, target=maker, authority=offer)
    close_account(account=offer, target=maker)
