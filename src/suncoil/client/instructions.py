"""Instructions, and builders for the most used ones of built-in programs."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace

from ..address import Address
from ..addresses import COMPUTE_BUDGET_PROGRAM, ED25519_PROGRAM, MEMO_PROGRAM, SYSTEM_PROGRAM
from .keys import AddressLike, Keypair, Signature, to_address

# The layout of a signature check. The index of an instruction can also be
# "this one".
_SIGNER_AT, _SIGNATURE_AT, _MESSAGE_AT, _HERE = 16, 48, 112, 0xFFFF


@dataclass(frozen=True)
class AccountMeta:
    """An account an instruction uses, and what it may do with it."""

    address: Address
    signer: bool = False
    writable: bool = False


@dataclass(frozen=True)
class Instruction:
    """One call of a program. It remembers the ``keypairs`` it was made with,
    so ``chain.send`` can sign for them. They are not part of what is sent."""

    program: Address
    accounts: Sequence[AccountMeta] = field(default_factory=tuple)
    data: bytes = b""
    keypairs: Sequence[Keypair] = field(default_factory=tuple, repr=False, compare=False)

    def with_keypairs(self, values: Iterable[object]) -> Instruction:
        """The same call, with those of ``values`` that are keypairs which have to sign."""
        needed = {account.address for account in self.accounts if account.signer}
        found = [value for value in values if isinstance(value, Keypair) and value.address in needed]
        return replace(self, keypairs=[*self.keypairs, *found])


def transfer(source: AddressLike, target: AddressLike, lamports: int) -> Instruction:
    """Send lamports from a wallet, which signs."""
    accounts = [AccountMeta(address=to_address(source), signer=True, writable=True),
                AccountMeta(address=to_address(target), signer=False, writable=True)]
    return Instruction(program=SYSTEM_PROGRAM, accounts=accounts, data=_u32(2) + _u64(lamports)).with_keypairs([source])


def create_account(payer: AddressLike, account: AddressLike, lamports: int, size: int,
                   owner: AddressLike) -> Instruction:
    """Create an account of ``size`` bytes for the program ``owner``. Both
    ``payer`` and ``account`` sign."""
    accounts = [AccountMeta(address=to_address(payer), signer=True, writable=True),
                AccountMeta(address=to_address(account), signer=True, writable=True)]
    data = _u32(0) + _u64(lamports) + _u64(size) + to_address(owner)
    return Instruction(program=SYSTEM_PROGRAM, accounts=accounts, data=data).with_keypairs([payer, account])


def memo(text: str, *signers: AddressLike) -> Instruction:
    """Put a note into the transaction."""
    accounts = [AccountMeta(address=to_address(s), signer=True, writable=False) for s in signers]
    return Instruction(program=MEMO_PROGRAM, accounts=accounts, data=text.encode()).with_keypairs(signers)


def compute_unit_limit(units: int) -> Instruction:
    """Allow a transaction to use up to ``units`` compute units."""
    return Instruction(program=COMPUTE_BUDGET_PROGRAM, accounts=(), data=b"\x02" + _u32(units))


def compute_unit_price(micro_lamports: int) -> Instruction:
    """Pay a priority fee per compute unit, in millionths of a lamport."""
    return Instruction(program=COMPUTE_BUDGET_PROGRAM, accounts=(), data=b"\x03" + _u64(micro_lamports))


def signature_check(signer: AddressLike, message: bytes, signature: Signature) -> Instruction:
    """Let Solana's Ed25519 program check a signature made with
    ``keypair.sign(message)``. Put it right before the instruction that asks
    ``check.verifies(signer, ...)``."""
    offsets = (_SIGNATURE_AT, _HERE, _SIGNER_AT, _HERE, _MESSAGE_AT, len(message), _HERE)
    head = b"\x01\x00" + b"".join(value.to_bytes(length=2, byteorder="little") for value in offsets)
    return Instruction(program=ED25519_PROGRAM, accounts=(), data=head + to_address(signer) + signature + message)


def _u32(value: int) -> bytes:
    return value.to_bytes(length=4, byteorder="little")


def _u64(value: int) -> bytes:
    return value.to_bytes(length=8, byteorder="little")
