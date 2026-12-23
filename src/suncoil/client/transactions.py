"""Transactions: instructions that succeed or fail together."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from solders.address_lookup_table_account import AddressLookupTableAccount
from solders.hash import Hash
from solders.instruction import AccountMeta as _AccountMeta
from solders.instruction import Instruction as _Instruction
from solders.message import MessageV0, to_bytes_versioned
from solders.pubkey import Pubkey
from solders.signature import Signature as _Signature
from solders.transaction import VersionedTransaction

from ..address import Address
from .instructions import Instruction
from .keys import AddressLike, Keypair, Signature, to_address

MAX_SIZE = 1232
"""The most bytes a transaction can have."""


@dataclass(frozen=True)
class LookupTable:
    """An address lookup table: it lets a transaction name an account with
    one byte instead of 32."""

    address: Address
    addresses: Sequence[Address]


class Transaction:
    """Instructions, signed by the owners of the accounts that need it.

    ``chain.send(...)`` builds, signs and sends transactions for you. Use
    this class to sign with several people or to send later::

        transaction = Transaction([instruction], fee_payer=alice, blockhash=chain.latest_blockhash())
        transaction.sign(alice, bob)
        chain.send_transaction(transaction)
    """

    def __init__(self, instructions: Sequence[Instruction], fee_payer: AddressLike, blockhash: bytes,
                 lookup_tables: Sequence[LookupTable] = ()) -> None:
        self.message = MessageV0.try_compile(
            payer=_pubkey(to_address(fee_payer)),
            instructions=[_Instruction(program_id=_pubkey(i.program), data=i.data,
                                       accounts=[_AccountMeta(pubkey=_pubkey(a.address), is_signer=a.signer,
                                                              is_writable=a.writable) for a in i.accounts])
                          for i in instructions],
            address_lookup_table_accounts=[AddressLookupTableAccount(
                key=_pubkey(t.address), addresses=[_pubkey(a) for a in t.addresses]) for t in lookup_tables],
            recent_blockhash=Hash.from_bytes(blockhash),
        )
        self.signers = [Address(bytes(key)) for key in
                        self.message.account_keys[:self.message.header.num_required_signatures]]
        """The addresses that must sign; the first one pays the fee."""
        self.signatures: dict[Address, Signature] = {}

    def sign(self, *keypairs: Keypair) -> Transaction:
        """Add signatures. Keypairs that do not have to sign are an error."""
        for keypair in keypairs:
            if keypair.address not in self.signers:
                raise ValueError(f"{keypair.address} is not a signer of this transaction")
            self.signatures[keypair.address] = keypair.sign(self.message_bytes)
        return self

    def add_signature(self, address: Address, signature: Signature) -> None:
        """Add a signature made elsewhere, for example by a hardware wallet."""
        if address not in self.signers or not signature.verify(address=address, message=self.message_bytes):
            raise ValueError(f"not a valid signature of {address} for this transaction")
        self.signatures[address] = signature

    @property
    def missing_signers(self) -> list[Address]:
        """Who still has to sign."""
        return [address for address in self.signers if address not in self.signatures]

    @property
    def message_bytes(self) -> bytes:
        """What the signers sign."""
        return bytes(to_bytes_versioned(self.message))

    @property
    def signature(self) -> Signature:
        """The signature that names the transaction."""
        self._check_signed()
        return self.signatures[self.signers[0]]

    def __bytes__(self) -> bytes:
        """The transaction as it is sent."""
        return bytes(self.to_solders())

    def to_solders(self, allow_unsigned: bool = False) -> VersionedTransaction:
        """The same transaction for the ``solders`` package."""
        if not allow_unsigned:
            self._check_signed()
        empty = Signature(bytes(64))
        signatures = [_Signature.from_bytes(bytes(self.signatures.get(a, empty))) for a in self.signers]
        transaction = VersionedTransaction.populate(message=self.message, signatures=signatures)
        size = len(bytes(transaction))
        if size > MAX_SIZE:
            raise ValueError(f"the transaction has {size} bytes; at most {MAX_SIZE} are possible. "
                             "Use fewer instructions or accounts, or a LookupTable.")
        return transaction

    def _check_signed(self) -> None:
        if self.missing_signers:
            names = ", ".join(str(address) for address in self.missing_signers)
            raise ValueError(f"signatures missing: {names}. Pass their keypairs as accounts or in `signers=[...]`.")


def _pubkey(address: Address) -> Pubkey:
    return Pubkey(bytes(address))
