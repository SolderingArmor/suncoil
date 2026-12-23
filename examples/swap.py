"""A pool that swaps two tokens. The price follows from what is in the pool:
the product of both amounts never gets smaller (``x * y = k``)."""

from suncoil import (
    Address, AnyAccount, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, create_token_account,
    instruction, require, transfer_tokens, u64, u128,
)

FEE: u128 = 3  # of 1000: 0.3 %, stays in the pool


@account
class Pool:
    owner: Address
    mint_a: Address
    mint_b: Address
    vault_a: Address
    vault_b: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("pool", self.owner, self.mint_a, self.mint_b)

    def is_pair(self, first: Address, second: Address) -> bool:
        """True for the two vaults, in any order."""
        return (first == self.vault_a and second == self.vault_b) or (first == self.vault_b and second == self.vault_a)


@instruction
def create_pool(owner: Payer, pool: Init[Pool], mint_a: Mint, mint_b: Mint, vault_a: Mut[AnyAccount],
                vault_b: Mut[AnyAccount]) -> None:
    """Fill the vaults afterwards, by sending tokens to them."""
    require(condition=mint_a.key != mint_b.key, message="a pool needs two different tokens")
    create_token_account(payer=owner, account=vault_a, owner=pool, mint=mint_a)
    create_token_account(payer=owner, account=vault_b, owner=pool, mint=mint_b)
    pool.owner = owner.key
    pool.mint_a = mint_a.key
    pool.mint_b = mint_b.key
    pool.vault_a = vault_a.key
    pool.vault_b = vault_b.key


@instruction
def swap(
    trader: Signer, pool: Pool, vault_in: Mut[TokenAccount], vault_out: Mut[TokenAccount],
    source: Mut[TokenAccount], target: Mut[TokenAccount], amount: u64, at_least: u64,
) -> u64:
    """Swaps ``amount`` tokens; returns how many the trader gets."""
    # Anyone can create more token accounts that belong to the pool. Only the
    # two vaults may set the price.
    require(condition=pool.is_pair(first=vault_in.key, second=vault_out.key), message="wrong vaults")
    after_fee = u128(amount) * (1000 - FEE)
    received = u64(u128(vault_out.amount) * after_fee // (u128(vault_in.amount) * 1000 + after_fee))
    require(condition=received > 0 and received >= at_least, message="the price has changed")
    transfer_tokens(source=source, target=vault_in, authority=trader, amount=amount)
    transfer_tokens(source=vault_out, target=target, authority=pool, amount=received)
    return received


@instruction
def withdraw(owner: Signer, pool: Pool, vault: Mut[TokenAccount], target: Mut[TokenAccount], amount: u64) -> None:
    require(condition=pool.owner == owner.key, message="not your pool")
    transfer_tokens(source=vault, target=target, authority=pool, amount=amount)
