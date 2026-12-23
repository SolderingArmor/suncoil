"""A coin that anyone can buy for SOL at a fixed price, and sell back."""

from suncoil import (
    Address, AnyAccount, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of, burn_tokens,
    create_mint, create_token_account, instruction, mint_tokens, require, transfer_lamports, u64,
)


@account
class Shop:
    coin: Address
    price: u64  # lamports for one coin

    def seeds(self) -> tuple[Seed, ...]:
        return ("shop", self.coin)


@instruction
def open_shop(creator: Payer, shop: Init[Shop], coin: Mut[Signer], price: u64) -> None:
    """``coin`` is a new keypair; the shop becomes its mint authority."""
    require(condition=price > 0, message="the price must be positive")
    create_mint(payer=creator, mint=coin, authority=address_of(shop), decimals=0)
    shop.coin = coin.key
    shop.price = price


@instruction
def buy(buyer: Payer, shop: Mut[Shop], coin: Mut[Mint], tokens: Mut[AnyAccount], amount: u64) -> None:
    require(condition=shop.coin == coin.key, message="wrong coin")
    create_token_account(payer=buyer, account=tokens, owner=buyer, mint=coin)
    transfer_lamports(source=buyer, target=shop, amount=amount * shop.price)
    mint_tokens(mint=coin, target=tokens, authority=shop, amount=amount)


@instruction
def sell(seller: Mut[Signer], shop: Mut[Shop], coin: Mut[Mint], tokens: Mut[TokenAccount], amount: u64) -> None:
    require(condition=shop.coin == coin.key, message="wrong coin")
    burn_tokens(source=tokens, mint=coin, authority=seller, amount=amount)
    transfer_lamports(source=shop, target=seller, amount=amount * shop.price)
