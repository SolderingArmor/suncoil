"""A token that only some people may receive, for example shares of a company.
Token-2022 calls ``execute`` of this program for each transfer of such a token,
and the transfer fails if this program does."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, At, Exactly, Init, Mint, Mut, Payer, Program, Seed, Signer, TokenAccount, account, close_account,
    instruction, invoke, lamports_of, minimum_balance, program_id, raw, require, transfer_lamports, u8, u32, u64, write,
)
from suncoil.addresses import SYSTEM_PROGRAM

# The first 8 bytes of SHA-256("spl-transfer-hook-interface:execute"), which
# all transfer hooks share.
EXECUTE: Annotated[bytes, Exactly(8)] = b"\x69\x25\x65\xc5\x4b\xfb\x66\x1a"
LIST_SIZE: u64 = 8 + 4 + 4 + 35


@account
class Allowed:
    """Exists for each person who may receive the token."""

    mint: Address
    person: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("allowed", self.mint, self.person)


@instruction
def create_account_list(
    authority: Payer, mint: Mint, account_list: Mut[AnyAccount], system: Annotated[Program, At(SYSTEM_PROGRAM)],
) -> None:
    """Tells wallets and Token-2022 which accounts ``execute`` needs besides
    the usual five: ``Allowed`` of the receiver, as a rule to find its address."""
    require(mint.mint_authority == authority.key, "only the authority of the token")
    # Not with the System Program's "create account": that fails if somebody
    # has sent a lamport to this address before.
    rent = minimum_balance(LIST_SIZE)
    transfer_lamports(authority, account_list, rent - min(rent, lamports_of(account_list)))
    allocate, assign = u32(8), u32(1)
    invoke(system, accounts=[account_list], data=(allocate, LIST_SIZE), authority=account_list,
           seeds=("extra-account-metas", mint.key))
    invoke(system, accounts=[account_list], data=(assign, program_id()), authority=account_list,
           seeds=("extra-account-metas", mint.key))
    write(account_list, 0, (
        EXECUTE,
        u32(4 + 35),  # bytes that follow
        u32(1),  # accounts in the list
        u8(1),  # it is a PDA of this program, with these seeds:
        raw(b"\x01\x07allowed"),  # a text of 7 letters
        raw(b"\x03\x01"),  # the address of account 1, the mint
        raw(b"\x04\x02\x20\x20"),  # of the data of account 2, from byte 32, 32 bytes: the receiver
    ))
    # The rest stays 0: no more seeds, does not sign, cannot be changed.


@instruction
def allow(authority: Payer, mint: Mint, allowed: Init[Allowed], person: Address) -> None:
    require(mint.mint_authority == authority.key, "only the authority of the token")
    allowed.mint = mint.key
    allowed.person = person


@instruction
def forbid(authority: Mut[Signer], mint: Mint, allowed: Mut[Allowed]) -> None:
    """They keep what they have, but cannot receive more."""
    require(mint.mint_authority == authority.key and allowed.mint == mint.key, "only the authority of the token")
    close_account(allowed, authority)


@instruction(discriminator=b"\x69\x25\x65\xc5\x4b\xfb\x66\x1a")
def execute(
    source: TokenAccount, mint: Mint, target: TokenAccount, owner: AnyAccount, account_list: AnyAccount, allowed: Allowed,
    amount: u64,
) -> None:
    """Token-2022 calls this after it has moved the tokens. It changes nothing,
    so it does no harm if somebody else calls it."""
    require(allowed.mint == mint.key and allowed.person == target.owner, "this person may not have the token")
