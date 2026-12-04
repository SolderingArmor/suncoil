"""Shared behaviour tests for every counter build (see ../SPEC.md).

Each build is a .so path; tests run it in LiteSVM. Compute-unit usage is
recorded into cu_results for the spike report.
"""

from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path

import pytest
from solders.account import Account
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.litesvm import LiteSVM
from solders.message import Message
from solders.pubkey import Pubkey
from solders.system_program import ID as SYSTEM_PROGRAM_ID
from solders.transaction import Transaction
from solders.transaction_metadata import FailedTransactionMetadata, TransactionMetadata

SPIKE = Path(__file__).resolve().parent.parent
TOOLS = os.environ.get("SPIKE_TOOLS", "v1.54")
BUILDS = {
    "rust": SPIKE / "rust_counter/target/deploy/rust_counter.so",
    "c": SPIKE / f"c_counter/target/{TOOLS}/c_counter.so",
}
PROGRAM_ID = Pubkey(hashlib.sha256(b"suncoil-spike-counter").digest())
COUNTER_SIZE = 49


def disc(name: str) -> bytes:
    return hashlib.sha256(name.encode()).digest()[:8]


IX_INITIALIZE = disc("global:initialize")
IX_INCREMENT = disc("global:increment")
COUNTER_DISC = disc("account:Counter")

cu_results: dict[tuple[str, str], int] = {}


class Env:
    def __init__(self, so: Path) -> None:
        self.svm = LiteSVM()
        self.svm.add_program_from_file(PROGRAM_ID, so)
        # Fixed seed: PDA bump search cost depends on the key, keep CU numbers stable.
        self.authority = Keypair.from_seed(hashlib.sha256(b"spike-authority").digest())
        self.svm.airdrop(self.authority.pubkey(), 10_000_000_000)

    def pda(self, authority: Pubkey | None = None) -> tuple[Pubkey, int]:
        a = authority or self.authority.pubkey()
        return Pubkey.find_program_address([b"counter", bytes(a)], PROGRAM_ID)

    def send(self, ix: Instruction, *signers: Keypair):
        signers = signers or (self.authority,)
        msg = Message.new_with_blockhash([ix], signers[0].pubkey(), self.svm.latest_blockhash())
        tx = Transaction(list(signers), msg, self.svm.latest_blockhash())
        res = self.svm.send_transaction(tx)
        self.svm.expire_blockhash()
        return res

    def initialize_ix(self, counter: Pubkey | None = None, system: Pubkey = SYSTEM_PROGRAM_ID) -> Instruction:
        return Instruction(
            PROGRAM_ID,
            IX_INITIALIZE,
            [
                AccountMeta(self.authority.pubkey(), True, True),
                AccountMeta(counter or self.pda()[0], False, True),
                AccountMeta(system, False, False),
            ],
        )

    def increment_ix(
        self, amount: int, counter: Pubkey | None = None, signer: bool = True, writable: bool = True
    ) -> Instruction:
        return Instruction(
            PROGRAM_ID,
            IX_INCREMENT + struct.pack("<Q", amount),
            [
                AccountMeta(self.authority.pubkey(), signer, True),
                AccountMeta(counter or self.pda()[0], False, writable),
            ],
        )

    def counter_state(self) -> tuple[bytes, Pubkey, int, int]:
        acc = self.svm.get_account(self.pda()[0])
        assert acc is not None
        d = bytes(acc.data)
        assert len(d) == COUNTER_SIZE
        return d[:8], Pubkey(d[8:40]), struct.unpack("<Q", d[40:48])[0], d[48]


def ok(res) -> TransactionMetadata:
    assert isinstance(res, TransactionMetadata), f"expected success, got {res}"
    return res


def custom_error(res) -> int:
    assert isinstance(res, FailedTransactionMetadata), f"expected failure, got {res}"
    code = getattr(res.err().err, "code", None)
    assert code is not None, f"expected custom error, got {res.err()}"
    return code


@pytest.fixture(params=list(BUILDS), ids=list(BUILDS))
def env(request) -> Env:
    so = BUILDS[request.param]
    if not so.exists():
        pytest.skip(f"{so} not built")
    e = Env(so)
    e.name = request.param
    return e


def test_initialize_and_increment(env: Env) -> None:
    r = ok(env.send(env.initialize_ix()))
    cu_results[(env.name, "initialize")] = r.compute_units_consumed()
    d, authority, count, bump = env.counter_state()
    assert d == COUNTER_DISC
    assert authority == env.authority.pubkey()
    assert count == 0
    assert bump == env.pda()[1]
    acc = env.svm.get_account(env.pda()[0])
    assert acc.owner == PROGRAM_ID
    assert acc.lamports == env.svm.minimum_balance_for_rent_exemption(COUNTER_SIZE)

    r = ok(env.send(env.increment_ix(5)))
    cu_results[(env.name, "increment")] = r.compute_units_consumed()
    ok(env.send(env.increment_ix(7)))
    assert env.counter_state()[2] == 12


def test_reinitialize_rejected(env: Env) -> None:
    ok(env.send(env.initialize_ix()))
    assert custom_error(env.send(env.initialize_ix())) == 3011


def test_initialize_wrong_pda(env: Env) -> None:
    assert custom_error(env.send(env.initialize_ix(counter=Keypair().pubkey()))) == 2006


def test_initialize_wrong_system_program(env: Env) -> None:
    assert custom_error(env.send(env.initialize_ix(system=Keypair().pubkey()))) == 3008


def test_overflow(env: Env) -> None:
    ok(env.send(env.initialize_ix()))
    ok(env.send(env.increment_ix(2**64 - 2)))
    assert custom_error(env.send(env.increment_ix(5))) == 6000
    assert env.counter_state()[2] == 2**64 - 2


def test_missing_signer(env: Env) -> None:
    ok(env.send(env.initialize_ix()))
    payer = Keypair()
    env.svm.airdrop(payer.pubkey(), 1_000_000_000)
    ix = env.increment_ix(1, signer=False)
    assert custom_error(env.send(ix, payer)) == 2002


def test_not_writable(env: Env) -> None:
    ok(env.send(env.initialize_ix()))
    assert custom_error(env.send(env.increment_ix(1, writable=False))) == 2000


def _plant(env: Env, owner: Pubkey, data: bytes) -> Pubkey:
    """Place a fake account at the authority's PDA address."""
    addr = env.pda()[0]
    env.svm.set_account(addr, Account(10_000_000, data, owner, False, 0))
    return addr


def test_wrong_owner(env: Env) -> None:
    pda, bump = env.pda()
    data = COUNTER_DISC + bytes(env.authority.pubkey()) + bytes(8) + bytes([bump])
    _plant(env, Keypair().pubkey(), data)
    assert custom_error(env.send(env.increment_ix(1))) == 3007


def test_type_confusion(env: Env) -> None:
    pda, bump = env.pda()
    data = disc("account:Other") + bytes(env.authority.pubkey()) + bytes(8) + bytes([bump])
    _plant(env, PROGRAM_ID, data)
    assert custom_error(env.send(env.increment_ix(1))) == 3002


def test_wrong_size(env: Env) -> None:
    _plant(env, PROGRAM_ID, COUNTER_DISC + bytes(10))
    assert custom_error(env.send(env.increment_ix(1))) == 3003


def test_pda_substitution(env: Env) -> None:
    """Another user's counter cannot be incremented by this authority."""
    other = Keypair()
    env.svm.airdrop(other.pubkey(), 1_000_000_000)
    victim, _ = env.pda(other.pubkey())
    ok(env.send(Instruction(
        PROGRAM_ID, IX_INITIALIZE,
        [AccountMeta(other.pubkey(), True, True), AccountMeta(victim, False, True),
         AccountMeta(SYSTEM_PROGRAM_ID, False, False)],
    ), other))
    assert custom_error(env.send(env.increment_ix(1, counter=victim))) == 2006


def test_unknown_instruction(env: Env) -> None:
    ix = Instruction(PROGRAM_ID, b"\x00" * 8, [])
    assert custom_error(env.send(ix)) == 101
    ix = Instruction(PROGRAM_ID, b"\x01", [])
    assert custom_error(env.send(ix)) == 101


def test_bad_instruction_data(env: Env) -> None:
    ok(env.send(env.initialize_ix()))
    ix = env.increment_ix(1)
    ix = Instruction(PROGRAM_ID, IX_INCREMENT + b"\x01\x02", ix.accounts)
    assert custom_error(env.send(ix)) == 102


def test_not_enough_accounts(env: Env) -> None:
    ix = Instruction(PROGRAM_ID, IX_INCREMENT + struct.pack("<Q", 1),
                     [AccountMeta(env.authority.pubkey(), True, True)])
    assert custom_error(env.send(ix)) == 3005
