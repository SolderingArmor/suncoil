"""A pool that anybody can add to. Who adds gets shares, which are tokens
themselves, and with them a part of every fee (``x * y = k``)."""

from math import isqrt

from suncoil import (
    Address, AnyAccount, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of, burn_tokens,
    create_mint, create_token_account, instruction, mint_tokens, mul_div, mul_div_up, require, transfer_tokens, u16, u64,
    u128,
)

LOCKED: u64 = 1000  # shares that nobody owns, so that one share can never become too expensive


@account
class Pool:
    mint_a: Address
    mint_b: Address
    vault_a: Address
    vault_b: Address
    share_mint: Address
    fee: u16  # of 10,000
    shares: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("pool", self.mint_a, self.mint_b, self.fee)


@instruction
def create_pool(
    payer: Payer, pool: Init[Pool], mint_a: Mint, mint_b: Mint, share_mint: Mut[Signer], vault_a: Mut[AnyAccount],
    vault_b: Mut[AnyAccount], fee: u16,
) -> None:
    """``share_mint`` is a new keypair."""
    require(condition=mint_a.key < mint_b.key,
            message="pass the mint with the smaller address first")  # so each pair has one pool
    require(condition=fee < 1000, message="the fee is too high")
    pool.mint_a = mint_a.key
    pool.mint_b = mint_b.key
    pool.fee = fee
    pool.vault_a = vault_a.key
    pool.vault_b = vault_b.key
    pool.share_mint = share_mint.key
    create_mint(payer=payer, mint=share_mint, authority=address_of(pool), decimals=6)
    create_token_account(payer=payer, account=vault_a, owner=pool, mint=mint_a)
    create_token_account(payer=payer, account=vault_b, owner=pool, mint=mint_b)


@instruction
def add(
    user: Signer, pool: Mut[Pool], share_mint: Mut[Mint], vault_a: Mut[TokenAccount], vault_b: Mut[TokenAccount],
    user_a: Mut[TokenAccount], user_b: Mut[TokenAccount], user_shares: Mut[TokenAccount], most_a: u64, most_b: u64,
    at_least: u64,
) -> u64:
    """Adds both tokens in the ratio of the pool. Returns the new shares."""
    check_accounts(pool=pool, vault_a=vault_a.key, vault_b=vault_b.key, share_mint=share_mint.key)
    amount_a = most_a
    amount_b = most_b
    shares: u64 = 0
    if pool.shares == 0:
        total = u64(isqrt(u128(most_a) * u128(most_b)))
        require(condition=total > LOCKED, message="add more")
        shares = total - LOCKED
        pool.shares = total
    else:
        shares = min(mul_div(a=most_a, b=pool.shares, divisor=vault_a.amount),
                     mul_div(a=most_b, b=pool.shares, divisor=vault_b.amount))
        amount_a = mul_div_up(a=shares, b=vault_a.amount, divisor=pool.shares)
        amount_b = mul_div_up(a=shares, b=vault_b.amount, divisor=pool.shares)
        pool.shares += shares
    require(condition=shares > 0 and shares >= at_least, message="too few shares")
    transfer_tokens(source=user_a, target=vault_a, authority=user, amount=amount_a)
    transfer_tokens(source=user_b, target=vault_b, authority=user, amount=amount_b)
    mint_tokens(mint=share_mint, target=user_shares, authority=pool, amount=shares)
    return shares


@instruction
def remove(
    user: Signer, pool: Mut[Pool], share_mint: Mut[Mint], vault_a: Mut[TokenAccount], vault_b: Mut[TokenAccount],
    user_a: Mut[TokenAccount], user_b: Mut[TokenAccount], user_shares: Mut[TokenAccount], shares: u64, least_a: u64,
    least_b: u64,
) -> None:
    """Gives shares back for a part of the pool."""
    check_accounts(pool=pool, vault_a=vault_a.key, vault_b=vault_b.key, share_mint=share_mint.key)
    amount_a = mul_div(a=shares, b=vault_a.amount, divisor=pool.shares)
    amount_b = mul_div(a=shares, b=vault_b.amount, divisor=pool.shares)
    require(condition=amount_a >= least_a and amount_b >= least_b, message="the pool has changed")
    pool.shares -= shares
    burn_tokens(source=user_shares, mint=share_mint, authority=user, amount=shares)
    transfer_tokens(source=vault_a, target=user_a, authority=pool, amount=amount_a)
    transfer_tokens(source=vault_b, target=user_b, authority=pool, amount=amount_b)


@instruction
def swap(
    user: Signer, pool: Pool, vault_in: Mut[TokenAccount], vault_out: Mut[TokenAccount], source: Mut[TokenAccount],
    target: Mut[TokenAccount], amount: u64, at_least: u64,
) -> u64:
    """Sells ``amount`` of one token for the other. Returns what comes out."""
    if vault_in.key == pool.vault_a:
        require(condition=vault_out.key == pool.vault_b, message="wrong vaults")
    else:
        require(condition=vault_in.key == pool.vault_b and vault_out.key == pool.vault_a, message="wrong vaults")
    after_fee = u128(amount) * u128(10_000 - pool.fee)
    received = u64(mul_div(a=u128(vault_out.amount), b=after_fee, divisor=u128(vault_in.amount) * 10_000 + after_fee))
    require(condition=received > 0 and received >= at_least, message="the price has changed")
    transfer_tokens(source=source, target=vault_in, authority=user, amount=amount)
    transfer_tokens(source=vault_out, target=target, authority=pool, amount=received)
    return received


def check_accounts(pool: Pool, vault_a: Address, vault_b: Address, share_mint: Address) -> None:
    require(condition=vault_a == pool.vault_a and vault_b == pool.vault_b, message="wrong vaults")
    require(condition=share_mint == pool.share_mint, message="wrong shares")
