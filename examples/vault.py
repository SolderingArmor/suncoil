"""A vault that keeps SOL for its owner."""

from suncoil import (
    Address, Init, Mut, Payer, Seed, Signer, account, close_account, instruction, require, transfer_lamports, u64,
)


@account
class Vault:
    owner: Address
    balance: u64

    def seeds(self) -> tuple[Seed, ...]:
        """One vault per owner."""
        return ("vault", self.owner)


@instruction
def open(owner: Payer, vault: Init[Vault]) -> None:
    vault.owner = owner.key


@instruction
def deposit(owner: Mut[Signer], vault: Mut[Vault], amount: u64) -> None:
    require(condition=vault.owner == owner.key, message="not your vault")
    transfer_lamports(source=owner, target=vault, amount=amount)
    vault.balance += amount


@instruction
def withdraw(owner: Mut[Signer], vault: Mut[Vault], amount: u64) -> None:
    require(condition=vault.owner == owner.key, message="not your vault")
    require(condition=amount <= vault.balance, message="not enough in the vault")
    vault.balance -= amount
    transfer_lamports(source=vault, target=owner, amount=amount)


@instruction
def close(owner: Mut[Signer], vault: Mut[Vault]) -> None:
    """Pays everything out and deletes the vault."""
    require(condition=vault.owner == owner.key, message="not your vault")
    close_account(account=vault, target=owner)
