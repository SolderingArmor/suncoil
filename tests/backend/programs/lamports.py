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
        transfer_lamports(source=self, target=target, amount=amount)


def pay(source: Mut[Vault], target: Mut[Wallet], amount: u64) -> None:
    source.deposited -= amount
    transfer_lamports(source=source, target=target, amount=amount)


@instruction
def open(owner: Payer, vault: Init[Vault], amount: u64) -> None:
    vault.owner = owner.key
    vault.deposited = amount
    transfer_lamports(source=owner, target=vault, amount=amount)


@instruction
def deposit(owner: Mut[Signer], vault: Mut[Vault], amount: u64) -> None:
    require(vault.owner == owner.key, "not your vault")
    transfer_lamports(source=owner, target=vault, amount=amount)
    vault.deposited += amount


@instruction
def withdraw(owner: Mut[Signer], vault: Mut[Vault], amount: u64) -> None:
    require(vault.owner == owner.key, "not your vault")
    pay(source=vault, target=owner, amount=amount)


@instruction
def drain(owner: Mut[Signer], vault: Mut[Vault]) -> None:
    """Takes too much: the vault would lose its rent."""
    require(vault.owner == owner.key, "not your vault")
    transfer_lamports(source=vault, target=owner, amount=lamports_of(vault))


@instruction
def close(owner: Mut[Signer], vault: Mut[Vault], really: bool) -> None:
    require(vault.owner == owner.key, "not your vault")
    vault.deposited = 0
    if really:
        close_account(account=vault, target=owner)


@instruction
def pot_in(player: Mut[Signer], pot: Mut[Wallet], amount: u64) -> None:
    require(pot.key == find_address("pot", player.key), "wrong pot")
    transfer_lamports(source=player, target=pot, amount=amount)


@instruction
def pot_out(player: Mut[Signer], pot: Mut[Wallet], amount: u64) -> None:
    transfer_lamports(source=pot, target=player, amount=amount, seeds=("pot", player.key))


@instruction
def create_raw(payer: Payer, data: Mut[Signer], size: u64) -> None:
    """At the address of a new keypair."""
    create_account(payer=payer, account=data, size=size)


@instruction
def create_raw_pda(payer: Payer, data: Mut[AnyAccount], size: u64, number: u64) -> None:
    create_account(payer=payer, account=data, size=size, seeds=("raw", number))
    write(account=data, offset=size - 8, value=number)
    require(read(account=data, offset=size - 8, type=u64) == number and owner_of(data) == program_id(),
            "not written")


@instruction
def grow(data: Mut[AnyAccount], size: u64) -> None:
    resize(account=data, size=size)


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
    transfer_lamports(source=old, target=new, amount=amount)
    for other in others:
        transfer_lamports(source=old, target=other, amount=amount)
    close_account(account=old, target=owner)


@instruction
def share(source: Mut[Signer], amount: u64, targets: list[Mut[AnyAccount]]) -> None:
    each = amount // len(targets)
    for target in targets:
        transfer_lamports(source=source, target=target, amount=each)
    first = targets[0]
    transfer_lamports(source=source, target=first, amount=amount % len(targets))


@instruction
def send(owner: Mut[Signer], vault: Mut[Vault], amount: u64) -> None:
    require(vault.owner == owner.key, "not your vault")
    vault.send(target=owner, amount=amount)


@instruction
def tokens_of(owner: Address, mint: Address) -> Address:
    """Where a wallet keeps its tokens: an address of another program."""
    return find_address(owner, TOKEN_PROGRAM, mint, program=ASSOCIATED_TOKEN_PROGRAM)


@instruction
def pay_from_both(payer: Payer, vault: Mut[Vault], target: Mut[AnyAccount], amount: u64) -> u64:
    """Pays twice through the System Program, then directly."""
    before = lamports_of(target)
    transfer_lamports(source=payer, target=target, amount=amount)
    transfer_lamports(source=payer, target=target, amount=amount)
    transfer_lamports(source=vault, target=target, amount=amount)
    return lamports_of(target) - before
