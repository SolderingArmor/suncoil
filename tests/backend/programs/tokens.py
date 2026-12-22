"""Test program: tokens, with every kind of authority."""

from suncoil import (
    Address, AnyAccount, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, Wallet, account, burn_tokens,
    close_token_account, create_mint, create_token_account, instruction, mint_tokens, require, transfer_tokens, u8,
    u64,
)


@account
class Pool:
    owner: Address
    mint: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("pool", self.owner)


@instruction
def open(owner: Payer, pool: Init[Pool], mint: Mint) -> None:
    pool.owner = owner.key
    pool.mint = mint.key


@instruction
def open_account(owner: Payer, pool: Pool, tokens: Mut[AnyAccount], mint: Mint) -> None:
    require(pool.owner == owner.key and pool.mint == mint.key, "wrong pool")
    create_token_account(owner, tokens, pool, mint)


@instruction
def put(owner: Signer, source: Mut[TokenAccount], target: Mut[TokenAccount], amount: u64) -> None:
    before = target.amount
    transfer_tokens(source, target, owner, amount)
    require(target.amount == before + amount, "balance not updated")


@instruction
def take(owner: Signer, pool: Pool, mint: Mint, source: Mut[TokenAccount], target: Mut[TokenAccount],
         amount: u64) -> None:
    require(pool.owner == owner.key, "not your pool")
    require(source.mint == pool.mint and target.owner == owner.key, "wrong account")
    transfer_tokens(source, target, pool, amount, mint=mint)


@instruction
def finish(owner: Mut[Signer], pool: Pool, source: Mut[TokenAccount]) -> None:
    require(pool.owner == owner.key, "not your pool")
    close_token_account(source, owner, pool)


@instruction
def new_coin(payer: Payer, coin: Mut[AnyAccount], minter: Wallet, decimals: u8) -> None:
    create_mint(payer, coin, minter.key, decimals, seeds=("coin", payer.key))


@instruction
def new_coin_at_keypair(payer: Payer, coin: Mut[Signer], decimals: u8) -> None:
    create_mint(payer, coin, payer.key, decimals)


@instruction
def issue(payer: Payer, coin: Mut[Mint], minter: Wallet, tokens: Mut[AnyAccount], amount: u64) -> None:
    """Creates the payer's token account and mints into it."""
    create_token_account(payer, tokens, payer, coin)
    mint_tokens(coin, tokens, minter, amount, seeds=("minter",))
    require(coin.supply >= amount, "supply not updated")


@instruction
def destroy(owner: Signer, coin: Mut[Mint], tokens: Mut[TokenAccount], amount: u64) -> u64:
    burn_tokens(tokens, coin, owner, amount)
    return coin.supply
