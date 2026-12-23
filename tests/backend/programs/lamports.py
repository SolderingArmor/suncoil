"""Test program: moving lamports, closing accounts, PDAs without data."""

from suncoil import (
    Address, AnyAccount, Init, Mut, Payer, Seed, Signer, Wallet, account, address_of, close_account, create_account,
    data_size, find_address, instruction, is_signer, is_writable, lamports_of, minimum_balance, owner_of, program_id, read,
    require, resize, transfer_lamports, u64, write,
)
from suncoil.addresses import ASSOCIATED_TOKEN_PROGRAM, TOKEN_PROGRAM


@account
class Vault:
    owner: Address
    deposited: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("vault", self.owner)

    def send(self, target: Mut[Wallet], amount: u64) -> None:
        """A method can also use the account that it belongs to."""
        print(f"from {address_of(self)}")
        self.deposited -= amount
        transfer_lamports(self, target, amount)


def pay(source: Mut[Vault], target: Mut[Wallet], amount: u64) -> None:
    source.deposited -= amount
    transfer_lamports(source, target, amount)


@instruction
def open(owner: Payer, vault: Init[Vault], amount: u64) -> None:
    vault.owner = owner.key
    vault.deposited = amount
    transfer_lamports(owner, vault, amount)


@instruction
def deposit(owner: Mut[Signer], vault: Mut[Vault], amount: u64) -> None:
    require(vault.owner == owner.key, "not your vault")
    transfer_lamports(owner, vault, amount)
    vault.deposited += amount


@instruction
def withdraw(owner: Mut[Signer], vault: Mut[Vault], amount: u64) -> None:
    require(vault.owner == owner.key, "not your vault")
    pay(vault, owner, amount)


@instruction
def drain(owner: Mut[Signer], vault: Mut[Vault]) -> None:
    """Takes too much: the vault would lose its rent."""
    require(vault.owner == owner.key, "not your vault")
    transfer_lamports(vault, owner, lamports_of(vault))


@instruction
def close(owner: Mut[Signer], vault: Mut[Vault], really: bool) -> None:
    require(vault.owner == owner.key, "not your vault")
    vault.deposited = 0
    if really:
        close_account(vault, owner)


@instruction
def pot_in(player: Mut[Signer], pot: Mut[Wallet], amount: u64) -> None:
    require(pot.key == find_address("pot", player.key), "wrong pot")
    transfer_lamports(player, pot, amount)


@instruction
def pot_out(player: Mut[Signer], pot: Mut[Wallet], amount: u64) -> None:
    transfer_lamports(pot, player, amount, seeds=("pot", player.key))


@instruction
def create_raw(payer: Payer, data: Mut[Signer], size: u64) -> None:
    """At the address of a new keypair."""
    create_account(payer, data, size)


@instruction
def create_raw_pda(payer: Payer, data: Mut[AnyAccount], size: u64, number: u64) -> None:
    create_account(payer, data, size, seeds=("raw", number))
    write(data, size - 8, number)
    require(read(data, size - 8, u64) == number and owner_of(data) == program_id(), "not written")


@instruction
def grow(data: Mut[AnyAccount], size: u64) -> None:
    resize(data, size)


@instruction
def facts(vault: Vault, other: AnyAccount, who: Signer) -> None:
    require(owner_of(vault) == program_id(), "owner")
    require(data_size(vault) == 49, "size")
    require(lamports_of(vault) >= minimum_balance(49), "balance")
    require(address_of(vault) == find_address("vault", vault.owner), "address")
    require(not is_signer(other) and not is_writable(other) and is_signer(who), "rights")


@instruction
def move(owner: Mut[Signer], payer: Payer, old: Mut[Vault], new: Init[Vault], amount: u64, others: list[Mut[AnyAccount]]) -> None:
    """Takes lamports out of an account, and creates another one."""
    require(old.owner == owner.key, "not your vault")
    new.owner = payer.key
    new.deposited = amount
    transfer_lamports(old, new, amount)
    for other in others:
        transfer_lamports(old, other, amount)
    close_account(old, owner)


@instruction
def share(source: Mut[Signer], amount: u64, targets: list[Mut[AnyAccount]]) -> None:
    each = amount // len(targets)
    for target in targets:
        transfer_lamports(source, target, each)
    first = targets[0]
    transfer_lamports(source, first, amount % len(targets))


@instruction
def send(owner: Mut[Signer], vault: Mut[Vault], amount: u64) -> None:
    require(vault.owner == owner.key, "not your vault")
    vault.send(owner, amount)


@instruction
def tokens_of(owner: Address, mint: Address) -> Address:
    """Where a wallet keeps its tokens: an address of another program."""
    return find_address(owner, TOKEN_PROGRAM, mint, program=ASSOCIATED_TOKEN_PROGRAM)
