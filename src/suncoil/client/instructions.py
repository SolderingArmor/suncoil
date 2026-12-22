"""Instructions, and builders for the most used ones of built-in programs."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from ..address import Address
from ..addresses import COMPUTE_BUDGET_PROGRAM, MEMO_PROGRAM, SYSTEM_PROGRAM
from .keys import AddressLike, to_address


@dataclass(frozen=True)
class AccountMeta:
    """An account an instruction uses, and what it may do with it."""

    address: Address
    signer: bool = False
    writable: bool = False


@dataclass(frozen=True)
class Instruction:
    """One call of a program."""

    program: Address
    accounts: Sequence[AccountMeta] = field(default_factory=tuple)
    data: bytes = b""


def transfer(source: AddressLike, target: AddressLike, lamports: int) -> Instruction:
    """Send lamports from a wallet, which signs."""
    accounts = [AccountMeta(to_address(source), True, True), AccountMeta(to_address(target), False, True)]
    return Instruction(SYSTEM_PROGRAM, accounts, _u32(2) + _u64(lamports))


def create_account(payer: AddressLike, account: AddressLike, lamports: int, size: int,
                   owner: AddressLike) -> Instruction:
    """Create an account of ``size`` bytes for the program ``owner``. Both
    ``payer`` and ``account`` sign."""
    accounts = [AccountMeta(to_address(payer), True, True), AccountMeta(to_address(account), True, True)]
    return Instruction(SYSTEM_PROGRAM, accounts, _u32(0) + _u64(lamports) + _u64(size) + to_address(owner))


def memo(text: str, *signers: AddressLike) -> Instruction:
    """Put a note into the transaction."""
    return Instruction(MEMO_PROGRAM, [AccountMeta(to_address(s), True, False) for s in signers], text.encode())


def compute_unit_limit(units: int) -> Instruction:
    """Allow a transaction to use up to ``units`` compute units."""
    return Instruction(COMPUTE_BUDGET_PROGRAM, (), b"\x02" + _u32(units))


def compute_unit_price(micro_lamports: int) -> Instruction:
    """Pay a priority fee per compute unit, in millionths of a lamport."""
    return Instruction(COMPUTE_BUDGET_PROGRAM, (), b"\x03" + _u64(micro_lamports))


def _u32(value: int) -> bytes:
    return value.to_bytes(4, "little")


def _u64(value: int) -> bytes:
    return value.to_bytes(8, "little")
