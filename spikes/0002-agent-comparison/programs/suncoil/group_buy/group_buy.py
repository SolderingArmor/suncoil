"""A group buy: a sale that happens only if enough units are ordered by the
deadline. Otherwise every buyer takes their payment back."""

from suncoil import (
    Address, AnyAccount, Init, InitIfNeeded, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    close_account, create_token_account, i64, instruction, now, owner_of, require, transfer_tokens, u64,
)
from suncoil.addresses import TOKEN_PROGRAM


@account
class Sale:
    seller: Address
    id: u64
    mint: Address
    unit_price: u64
    min_units: u64
    max_units: u64
    units: u64  # ordered so far; refunds do not change it
    deadline: i64
    claimed: bool
    vault: Address  # the associated token account of the sale

    def seeds(self) -> tuple[Seed, ...]:
        return ("sale", self.seller, self.id)


@account
class Order:
    """What one buyer has ordered, and paid for, in one sale."""

    sale: Address
    buyer: Address
    units: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("order", self.sale, self.buyer)


@instruction
def open_sale(
    seller: Payer, mint: Mint, sale: Init[Sale], vault: Mut[AnyAccount], id: u64, unit_price: u64, min_units: u64,
    max_units: u64, deadline: i64,
) -> None:
    """Announces a sale and creates its vault."""
    # Token-2022 mints can take fees or move tokens out of the vault.
    require(owner_of(mint) == TOKEN_PROGRAM, "only mints of the classic token program")
    require(unit_price > 0, "the price must be positive")
    require(min_units > 0, "the minimum must be positive")
    require(max_units >= min_units, "the maximum is below the minimum")
    require(deadline > now(), "the deadline is not in the future")

    sale.seller = seller.key
    sale.id = id
    sale.mint = mint.key
    sale.unit_price = unit_price
    sale.min_units = min_units
    sale.max_units = max_units
    sale.units = 0
    sale.deadline = deadline
    sale.claimed = False
    sale.vault = vault.key
    # Fails for any other address than the associated one. Somebody may have
    # created the account before; that must not block the sale.
    create_token_account(payer=seller, account=vault, owner=sale, mint=mint)


@instruction
def order(
    buyer: Payer, sale: Mut[Sale], order: InitIfNeeded[Order], buyer_tokens: Mut[TokenAccount],
    vault: Mut[TokenAccount], units: u64,
) -> None:
    """Orders and pays for units. Ordering again adds to the order."""
    require(vault.key == sale.vault, "wrong vault")
    require(now() < sale.deadline, "the sale has ended")
    require(units > 0, "order at least one unit")
    require(units <= sale.max_units - sale.units, "not enough units left")

    order.sale = address_of(sale)
    order.buyer = buyer.key
    order.units += units
    sale.units += units
    transfer_tokens(source=buyer_tokens, target=vault, authority=buyer, amount=units * sale.unit_price)


@instruction
def claim(seller: Signer, sale: Mut[Sale], seller_tokens: Mut[TokenAccount], vault: Mut[TokenAccount]) -> None:
    """Pays the seller after a sale that reached its minimum."""
    require(sale.seller == seller.key, "not your sale")
    require(vault.key == sale.vault, "wrong vault")
    require(seller_tokens.key != vault.key, "the vault cannot receive the payment")
    require(now() >= sale.deadline, "the sale is still running")
    require(sale.units >= sale.min_units, "not enough units were ordered")
    require(not sale.claimed, "already claimed")

    sale.claimed = True
    # Not the vault's balance: anybody can send tokens there. The product fits
    # into u64, because this many tokens were paid in.
    transfer_tokens(source=vault, target=seller_tokens, authority=sale, amount=sale.units * sale.unit_price)


@instruction
def refund(
    buyer: Mut[Signer], sale: Sale, order: Mut[Order], buyer_tokens: Mut[TokenAccount], vault: Mut[TokenAccount],
) -> None:
    """Pays a buyer back after a sale that missed its minimum."""
    require(order.sale == address_of(sale) and order.buyer == buyer.key, "not your order")
    require(vault.key == sale.vault, "wrong vault")
    require(buyer_tokens.key != vault.key, "the vault cannot receive the payment")
    require(now() >= sale.deadline, "the sale is still running")
    require(sale.units < sale.min_units, "enough units were ordered")

    transfer_tokens(source=vault, target=buyer_tokens, authority=sale, amount=order.units * sale.unit_price)
    close_account(account=order, target=buyer)
