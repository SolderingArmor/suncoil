"""Sells tokens for SOL, at a price that falls until somebody buys."""

from suncoil import (
    Address, AnyAccount, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of, close_account,
    close_token_account, create_token_account, find_address, i64, i128, instruction, mul_div, mul_div_up, now, owner_of,
    require, transfer_lamports, transfer_tokens, u64,
)
from suncoil.addresses import ASSOCIATED_TOKEN_PROGRAM, TOKEN_PROGRAM

PRICE_UNIT: u64 = 1_000_000  # prices are lamports for this many base units


@account
class Sale:
    seller: Address
    id: u64
    mint: Address
    start_price: u64
    end_price: u64
    start_time: i64
    end_time: i64
    remaining: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("sale", self.seller, self.id)

    def price_at(self, time: i64) -> u64:
        """The price at ``time``, which must not be before ``start_time``."""
        if time >= self.end_time:
            return self.end_price

        # The difference of two i64 may need 65 bits with a sign, but is never more than u64 can hold here.
        elapsed: u64 = u64(i128(time) - i128(self.start_time))
        duration: u64 = u64(i128(self.end_time) - i128(self.start_time))
        discount: u64 = mul_div(a=self.start_price - self.end_price, b=elapsed, divisor=duration)
        return self.start_price - discount


def vault_address(sale: Address, mint: Address) -> Address:
    """The associated token account of ``sale``."""
    return find_address(sale, TOKEN_PROGRAM, mint, program=ASSOCIATED_TOKEN_PROGRAM)


@instruction
def open(
    seller: Payer, mint: Mint, sale: Init[Sale], seller_tokens: Mut[TokenAccount], vault: Mut[AnyAccount], id: u64,
    amount: u64, start_price: u64, end_price: u64, start_time: i64, end_time: i64,
) -> None:
    """Offers ``amount`` tokens and moves them into the vault."""
    require(amount > 0, "sell at least one token")
    require(end_price > 0, "the end price must be more than 0")
    require(end_price <= start_price, "the price cannot rise")
    require(start_time < end_time, "the start must be before the end")
    # Token-2022 mints can take fees or tokens back, so the vault could hold less than `remaining`.
    require(owner_of(mint) == TOKEN_PROGRAM, "only SPL Token is supported")
    require(seller_tokens.owner == seller.key and seller_tokens.mint == mint.key, "wrong token account of the seller")

    sale.seller = seller.key
    sale.id = id
    sale.mint = mint.key
    sale.start_price = start_price
    sale.end_price = end_price
    sale.start_time = start_time
    sale.end_time = end_time
    sale.remaining = amount

    require(vault.key == vault_address(sale=address_of(sale), mint=mint.key), "wrong vault")
    create_token_account(payer=seller, account=vault, owner=sale, mint=mint)
    transfer_tokens(source=seller_tokens, target=vault, authority=seller, amount=amount)


@instruction
def buy(
    buyer: Mut[Signer], seller: Mut[AnyAccount], sale: Mut[Sale], buyer_tokens: Mut[TokenAccount],
    vault: Mut[TokenAccount], amount: u64, max_cost: u64,
) -> None:
    """Buys ``amount`` tokens at the price of this moment, for at most ``max_cost`` lamports."""
    require(sale.seller == seller.key, "wrong seller")
    require(vault.key == vault_address(sale=address_of(sale), mint=sale.mint), "wrong vault")
    require(buyer_tokens.owner == buyer.key and buyer_tokens.mint == sale.mint, "wrong token account of the buyer")
    require(amount > 0, "buy at least one token")
    require(amount <= sale.remaining, "not enough tokens are left")
    time: i64 = now()
    require(time >= sale.start_time, "the sale has not started")

    cost: u64 = mul_div_up(a=amount, b=sale.price_at(time), divisor=PRICE_UNIT)
    require(cost <= max_cost, "the cost is more than max_cost")

    sale.remaining -= amount
    transfer_lamports(source=buyer, target=seller, amount=cost)
    transfer_tokens(source=vault, target=buyer_tokens, authority=sale, amount=amount)


@instruction
def cancel(seller: Mut[Signer], sale: Mut[Sale], seller_tokens: Mut[TokenAccount], vault: Mut[TokenAccount]) -> None:
    """Returns all tokens that are left, and closes the vault and the sale."""
    require(sale.seller == seller.key, "not your sale")
    require(vault.key == vault_address(sale=address_of(sale), mint=sale.mint), "wrong vault")
    require(seller_tokens.owner == seller.key and seller_tokens.mint == sale.mint, "wrong token account of the seller")

    # Not `remaining`: anybody can send tokens to the vault, and only an empty one can be closed.
    transfer_tokens(source=vault, target=seller_tokens, authority=sale, amount=vault.amount)
    close_token_account(account=vault, target=seller, authority=sale)
    close_account(account=sale, target=seller)
