"""Test program: one account passed as several parameters, and accounts that
other programs (here: this one, called by itself) change."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, At, Init, Max, Mut, Payer, Program, Signer, account, create_mint, discriminator, instruction, invoke,
    transfer_lamports, u8, u64,
)

FIXED: Address = Address("US517G5965aydkZ46HS38QLi7UQiSojurfbQfKCELFx")


@account
class Vault:
    balance: u64


@instruction
def make(payer: Payer, vault: Init[Vault], balance: u64) -> None:
    vault.balance = balance


@instruction
def take(vault: Mut[Vault], amount: u64) -> None:
    vault.balance -= amount


@instruction
def fixed(vault: Annotated[Vault, At(FIXED)]) -> u64:
    return vault.balance


@instruction
def fixed_change(vault: Mut[Annotated[Vault, At(FIXED)]]) -> None:
    vault.balance += 1


def call_take(me: Program, target: Mut[Vault], amount: u64) -> None:
    invoke(program=me, accounts=[target], data=(discriminator("global:take"), amount))


@instruction
def take_in_helper(vault: Mut[Vault], me: Program, amount: u64) -> u64:
    vault.balance += 1
    call_take(me=me, target=vault, amount=amount)
    return vault.balance


@instruction
def take_as_signer(vault: Mut[Vault], user: Mut[Signer], me: Program, amount: u64) -> None:
    invoke(program=me, accounts=[user], data=(discriminator("global:take"), amount))


@instruction
def take_as_any(vault: Vault, target: Mut[AnyAccount], me: Program, amount: u64) -> u64:
    invoke(program=me, accounts=[target], data=(discriminator("global:take"), amount))
    return vault.balance


@instruction
def take_from_list(vault: Vault, me: Program, amount: u64, others: list[Mut[AnyAccount]]) -> u64:
    target = others[0]
    invoke(program=me, accounts=[target], data=(discriminator("global:take"), amount))
    return vault.balance


@instruction
def take_with_list(vault: Vault, me: Program, amount: u64, others: list[Mut[AnyAccount]]) -> u64:
    invoke(program=me, accounts=[*others], data=(discriminator("global:take"), amount))
    return vault.balance


@instruction
def mint_with_list(payer: Payer, mint: Mut[Signer], others: list[AnyAccount]) -> None:
    for token_program in others:  # the name of an account that the compiler adds
        create_mint(payer=payer, mint=mint, authority=payer.key, decimals=6)


def pay(system_program: Program, source: Mut[Signer], target: Mut[AnyAccount]) -> None:
    transfer_lamports(source=source, target=target, amount=5)


@instruction
def pay_in_helper(source: Mut[Signer], target: Mut[AnyAccount], other: Program) -> None:
    pay(system_program=other, source=source, target=target)


@account
class Largest:
    data: Annotated[bytes, Max(10228)]


@instruction
def make_largest(payer: Payer, largest: Init[Largest], first: u8) -> None:
    largest.data += bytes([first])
