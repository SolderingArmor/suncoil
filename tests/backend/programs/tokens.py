"""Test program: tokens, with every kind of authority."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, Wallet, account, address_of, burn_tokens,
    approve_tokens, close_token_account, create_mint, create_token_account, freeze_tokens, instruction, mint_tokens, require,
    revoke_tokens, set_freeze_authority, set_mint_authority, thaw_tokens, transfer_tokens, u8, u64,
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


@instruction
def new_nft(payer: Payer, pool: Pool, nft: Mut[Signer], tokens: Mut[AnyAccount], number: u64,
            uri: Annotated[str, Max(60)]) -> None:
    """The pool is a PDA, so nobody can mint a second one once it gives up."""
    create_mint(payer, nft, address_of(pool), 0, freeze_authority=address_of(pool), name=f"Cat #{number}", symbol="CAT",
                uri=uri)
    create_token_account(payer, tokens, payer, nft)


@instruction
def finish_nft(owner: Signer, pool: Pool, nft: Mut[Mint], tokens: Mut[TokenAccount]) -> None:
    require(nft.mint_authority == address_of(pool) and nft.freeze_authority == address_of(pool), "authorities")
    mint_tokens(nft, tokens, pool, 1)
    set_mint_authority(nft, pool, None)
    require(nft.mint_authority is None, "nobody can mint")


@instruction
def lock(pool: Pool, nft: Mint, tokens: Mut[TokenAccount], locked: bool) -> None:
    if locked:
        freeze_tokens(tokens, nft, pool)
    else:
        thaw_tokens(tokens, nft, pool)
    require(tokens.is_frozen == locked, "state")


@instruction
def give_up_freezing(pool: Pool, nft: Mut[Mint]) -> None:
    set_freeze_authority(nft, pool, None)
    require(nft.freeze_authority is None, "nobody can freeze")


@instruction
def allow(owner: Signer, tokens: Mut[TokenAccount], friend: Wallet, amount: u64) -> None:
    require(tokens.delegate is None, "one at a time")
    approve_tokens(tokens, friend, owner, amount)
    require(tokens.delegate == friend.key and tokens.delegated_amount == amount, "delegate")


@instruction
def forbid(owner: Signer, tokens: Mut[TokenAccount]) -> None:
    revoke_tokens(tokens, owner)
    require(tokens.delegate is None and tokens.delegated_amount == 0, "delegate")


@instruction
def award_badge(payer: Payer, pool: Pool, badge: Mut[Signer], tokens: Mut[AnyAccount]) -> None:
    """Creates and freezes a token account in one instruction."""
    create_mint(payer, badge, address_of(pool), 0, freeze_authority=address_of(pool))
    create_token_account(payer, tokens, payer, badge)
    mint_tokens(badge, tokens, pool, 1)
    freeze_tokens(tokens, badge, pool)


@instruction
def mint_any(pool: Pool, coin: Mut[AnyAccount], tokens: Mut[AnyAccount]) -> None:
    mint_tokens(coin, tokens, pool, 1)


@instruction
def freeze_any(pool: Pool, coin: AnyAccount, tokens: Mut[AnyAccount]) -> None:
    freeze_tokens(tokens, coin, pool)
