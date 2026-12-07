"""Helpers for running compiled programs in LiteSVM (via solders).

Instruction data is encoded from the program's IR, so the tests also check
that the IR, the generated Rust and this client agree on the layout.
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from solders.account import Account
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.litesvm import LiteSVM
from solders.message import Message
from solders.pubkey import Pubkey
from solders.system_program import ID as SYSTEM_PROGRAM_ID
from solders.transaction import Transaction
from solders.transaction_metadata import FailedTransactionMetadata, TransactionMetadata

from suncoil.compiler import ir
from suncoil.compiler.rust import discriminator
from suncoil.compiler.types import AddressType, BoolType, IntType, ValueType


def encode(t: ValueType, v: Any) -> bytes:
    match t:
        case IntType():
            return int(v).to_bytes(t.size, "little", signed=t.signed)
        case BoolType():
            return bytes([1 if v else 0])
        case AddressType():
            return bytes(v)


def decode(t: ValueType, b: bytes) -> Any:
    match t:
        case IntType():
            return int.from_bytes(b, "little", signed=t.signed)
        case BoolType():
            assert b in (b"\x00", b"\x01")
            return b == b"\x01"
        case AddressType():
            return Pubkey(b)


@dataclass
class Program:
    ir: ir.Program
    so: Path
    program_id: Pubkey

    def instruction(self, name: str) -> ir.Instruction:
        return next(i for i in self.ir.instructions if i.name == name)

    def account_def(self, name: str) -> ir.AccountDef:
        return next(a for a in self.ir.accounts if a.name == name)

    def ix(self, name: str, accounts: dict[str, Pubkey], **args: Any) -> Instruction:
        """Build an instruction; account flags come from the IR."""
        i = self.instruction(name)
        data = discriminator("global", name) + b"".join(encode(a.type, args[a.name]) for a in i.args)
        metas = [
            AccountMeta(accounts.get(a.name, SYSTEM_PROGRAM_ID if a.implicit else Pubkey.default()),
                        a.signer, a.writable)
            for a in i.accounts
        ]
        return Instruction(self.program_id, data, metas)

    def state(self, account: str, data: bytes) -> dict[str, Any]:
        a = self.account_def(account)
        assert data[:8] == discriminator("account", account)
        assert len(data) == a.size
        return {f.name: decode(f.type, data[f.offset:f.offset + f.type.size]) for f in a.fields}

    def pda(self, account: str, **values: Any) -> tuple[Pubkey, int]:
        """The address and canonical bump of a PDA account, from its seeds in
        the IR and the given field values."""
        a = self.account_def(account)
        assert a.seeds is not None, f"{account} is not a PDA type"
        seeds = [s.value if isinstance(s, ir.SeedBytes) else encode(s.field.type, values[s.field.name])
                 for s in a.seeds]
        return Pubkey.find_program_address(seeds, self.program_id)

    def raw(self, account: str, **values: Any) -> bytes:
        a = self.account_def(account)
        return discriminator("account", account) + b"".join(encode(f.type, values.get(f.name, 0)) for f in a.fields)


class Env:
    def __init__(self, program: Program) -> None:
        self.p = program
        self.svm = LiteSVM()
        self.svm.add_program_from_file(program.program_id, program.so)
        # Fixed seed keeps compute-unit numbers stable between runs.
        self.payer = Keypair.from_seed(hashlib.sha256(b"suncoil-test-payer").digest())
        self.svm.airdrop(self.payer.pubkey(), 10_000_000_000)

    def funded(self) -> Keypair:
        k = Keypair()
        self.svm.airdrop(k.pubkey(), 1_000_000_000)
        return k

    def send(self, ix: Instruction, *signers: Keypair) -> TransactionMetadata | FailedTransactionMetadata:
        signers = signers or (self.payer,)
        blockhash = self.svm.latest_blockhash()
        tx = Transaction(list(signers), Message.new_with_blockhash([ix], signers[0].pubkey(), blockhash), blockhash)
        res = self.svm.send_transaction(tx)
        self.svm.expire_blockhash()
        return res

    def state(self, account: str, address: Pubkey) -> dict[str, Any]:
        acc = self.svm.get_account(address)
        assert acc is not None, f"{address} does not exist"
        assert acc.owner == self.p.program_id
        return self.p.state(account, bytes(acc.data))

    def plant(self, address: Pubkey, owner: Pubkey, data: bytes, lamports: int = 10_000_000) -> None:
        self.svm.set_account(address, Account(lamports, data, owner, False, 0))


def ok(res: Any) -> TransactionMetadata:
    assert isinstance(res, TransactionMetadata), f"expected success, got {res}"
    return res


def custom_error(res: Any) -> int:
    assert isinstance(res, FailedTransactionMetadata), f"expected failure, got {res}"
    code = getattr(res.err().err, "code", None)
    assert code is not None, f"expected a custom error, got {res.err()}"
    return int(code)


def error_name(res: Any) -> str:
    """The built-in instruction error, e.g. ``ArithmeticOverflow``."""
    assert isinstance(res, FailedTransactionMetadata), f"expected failure, got {res}"
    return str(res.err().err)
