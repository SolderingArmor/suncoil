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
    require(condition=pool.owner == owner.key and pool.mint == mint.key, message="wrong pool")
    create_token_account(payer=owner, account=tokens, owner=pool, mint=mint)


@instruction
def put(owner: Signer, source: Mut[TokenAccount], target: Mut[TokenAccount], amount: u64) -> None:
    before = target.amount
    transfer_tokens(source=source, target=target, authority=owner, amount=amount)
    require(condition=target.amount == before + amount, message="balance not updated")


@instruction
def take(owner: Signer, pool: Pool, mint: Mint, source: Mut[TokenAccount], target: Mut[TokenAccount],
         amount: u64) -> None:
    require(condition=pool.owner == owner.key, message="not your pool")
    require(condition=source.mint == pool.mint and target.owner == owner.key, message="wrong account")
    transfer_tokens(source=source, target=target, authority=pool, amount=amount, mint=mint)


@instruction
def finish(owner: Mut[Signer], pool: Pool, source: Mut[TokenAccount]) -> None:
    require(condition=pool.owner == owner.key, message="not your pool")
    close_token_account(account=source, target=owner, authority=pool)


@instruction
def new_coin(payer: Payer, coin: Mut[AnyAccount], minter: Wallet, decimals: u8) -> None:
    create_mint(payer=payer, mint=coin, authority=minter.key, decimals=decimals, seeds=("coin", payer.key))


@instruction
def new_coin_at_keypair(payer: Payer, coin: Mut[Signer], decimals: u8) -> None:
    create_mint(payer=payer, mint=coin, authority=payer.key, decimals=decimals)


@instruction
def issue(payer: Payer, coin: Mut[Mint], minter: Wallet, tokens: Mut[AnyAccount], amount: u64) -> None:
    """Creates the payer's token account and mints into it."""
    create_token_account(payer=payer, account=tokens, owner=payer, mint=coin)
    mint_tokens(mint=coin, target=tokens, authority=minter, amount=amount, seeds=("minter",))
    require(condition=coin.supply >= amount, message="supply not updated")


@instruction
def destroy(owner: Signer, coin: Mut[Mint], tokens: Mut[TokenAccount], amount: u64) -> u64:
    burn_tokens(source=tokens, mint=coin, authority=owner, amount=amount)
    return coin.supply


@instruction
def new_nft(payer: Payer, pool: Pool, nft: Mut[Signer], tokens: Mut[AnyAccount], number: u64,
            uri: Annotated[str, Max(60)]) -> None:
    """The pool is a PDA, so nobody can mint a second one once it gives up."""
    create_mint(payer=payer, mint=nft, authority=address_of(pool), decimals=0, freeze_authority=address_of(pool),
                name=f"Cat #{number}", symbol="CAT",
                uri=uri)
    create_token_account(payer=payer, account=tokens, owner=payer, mint=nft)


@instruction
def finish_nft(owner: Signer, pool: Pool, nft: Mut[Mint], tokens: Mut[TokenAccount]) -> None:
    require(condition=nft.mint_authority == address_of(pool) and nft.freeze_authority == address_of(pool),
            message="authorities")
    mint_tokens(mint=nft, target=tokens, authority=pool, amount=1)
    set_mint_authority(mint=nft, authority=pool, new_authority=None)
    require(condition=nft.mint_authority is None, message="nobody can mint")


@instruction
def lock(pool: Pool, nft: Mint, tokens: Mut[TokenAccount], locked: bool) -> None:
    if locked:
        freeze_tokens(account=tokens, mint=nft, authority=pool)
    else:
        thaw_tokens(account=tokens, mint=nft, authority=pool)
    require(condition=tokens.is_frozen == locked, message="state")


@instruction
def give_up_freezing(pool: Pool, nft: Mut[Mint]) -> None:
    set_freeze_authority(mint=nft, authority=pool, new_authority=None)
    require(condition=nft.freeze_authority is None, message="nobody can freeze")


@instruction
def allow(owner: Signer, tokens: Mut[TokenAccount], friend: Wallet, amount: u64) -> None:
    require(condition=tokens.delegate is None, message="one at a time")
    approve_tokens(source=tokens, delegate=friend, authority=owner, amount=amount)
    require(condition=tokens.delegate == friend.key and tokens.delegated_amount == amount, message="delegate")


@instruction
def forbid(owner: Signer, tokens: Mut[TokenAccount]) -> None:
    revoke_tokens(source=tokens, authority=owner)
    require(condition=tokens.delegate is None and tokens.delegated_amount == 0, message="delegate")


@instruction
def award_badge(payer: Payer, pool: Pool, badge: Mut[Signer], tokens: Mut[AnyAccount]) -> None:
    """Creates and freezes a token account in one instruction."""
    create_mint(payer=payer, mint=badge, authority=address_of(pool), decimals=0, freeze_authority=address_of(pool))
    create_token_account(payer=payer, account=tokens, owner=payer, mint=badge)
    mint_tokens(mint=badge, target=tokens, authority=pool, amount=1)
    freeze_tokens(account=tokens, mint=badge, authority=pool)


@instruction
def mint_any(pool: Pool, coin: Mut[AnyAccount], tokens: Mut[AnyAccount]) -> None:
    mint_tokens(mint=coin, target=tokens, authority=pool, amount=1)


@instruction
def freeze_any(pool: Pool, coin: AnyAccount, tokens: Mut[AnyAccount]) -> None:
    freeze_tokens(account=tokens, mint=coin, authority=pool)
