"""examples/counter.py compiled and run in LiteSVM.

Modelled on the spike's suite (spikes/0001-backend/tests), adapted to v0's
keypair ``Init`` accounts (the spike counter is a PDA).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.system_program import TransferParams, transfer
from svm import Env, Program, custom_error, error_name, ok

from suncoil.compiler.rust import discriminator

ROOT = Path(__file__).resolve().parents[2]
COUNTER_SIZE = 48


class Counter(Env):
    def __init__(self, program: Program) -> None:
        super().__init__(program)
        self.counter = Keypair()

    def initialize(self, counter: Keypair | None = None, **accounts: Pubkey):
        counter = counter or self.counter
        ix = self.p.ix("initialize", {"authority": self.payer.pubkey(), "counter": counter.pubkey(), **accounts})
        return self.send(ix, self.payer, counter)

    def increment(self, amount: int, signer: Keypair | None = None, counter: Pubkey | None = None):
        signer = signer or self.payer
        ix = self.p.ix("increment", {"authority": signer.pubkey(), "counter": counter or self.counter.pubkey()},
                       amount=amount)
        return self.send(ix, signer)

    def count(self) -> int:
        return int(self.state("Counter", self.counter.pubkey())["count"])


@pytest.fixture
def env(compiled: Callable[[Path], Program]) -> Counter:
    return Counter(compiled(ROOT / "examples/counter.py"))


def test_initialize_and_increment(env: Counter) -> None:
    r = ok(env.initialize())
    print(f"initialize: {r.compute_units_consumed()} CU")
    state = env.state("Counter", env.counter.pubkey())
    assert state == {"authority": env.payer.pubkey(), "count": 0}
    acc = env.svm.get_account(env.counter.pubkey())
    assert acc is not None
    assert acc.lamports == env.svm.minimum_balance_for_rent_exemption(COUNTER_SIZE)

    r = ok(env.increment(5))
    print(f"increment: {r.compute_units_consumed()} CU")
    ok(env.increment(7))
    assert env.count() == 12


def test_reinitialize_rejected(env: Counter) -> None:
    ok(env.initialize())
    assert custom_error(env.initialize()) == 3011


def test_initialize_prefunded_address(env: Counter) -> None:
    """Sending lamports to the address first must not block creation."""
    ok(env.send(transfer(TransferParams(from_pubkey=env.payer.pubkey(), to_pubkey=env.counter.pubkey(),
                                        lamports=1_000_000))))
    ok(env.initialize())
    assert env.count() == 0
    acc = env.svm.get_account(env.counter.pubkey())
    assert acc is not None and acc.lamports == env.svm.minimum_balance_for_rent_exemption(COUNTER_SIZE)


def test_initialize_wrong_system_program(env: Counter) -> None:
    assert custom_error(env.initialize(system_program=Keypair().pubkey())) == 3008


def test_initialize_counter_must_sign(env: Counter) -> None:
    i = env.p.ix("initialize", {"authority": env.payer.pubkey(), "counter": env.counter.pubkey()})
    i.accounts = [i.accounts[0], AccountMeta(env.counter.pubkey(), False, True), i.accounts[2]]
    assert custom_error(env.send(i)) == 2002


def test_wrong_authority(env: Counter) -> None:
    ok(env.initialize())
    assert custom_error(env.increment(1, signer=env.funded())) == 6000
    assert env.count() == 0


def test_overflow(env: Counter) -> None:
    ok(env.initialize())
    ok(env.increment(2**64 - 2))
    assert error_name(env.increment(5)).endswith("ArithmeticOverflow")
    assert env.count() == 2**64 - 2


def test_missing_signer(env: Counter) -> None:
    ok(env.initialize())
    i = env.p.ix("increment", {"authority": env.payer.pubkey(), "counter": env.counter.pubkey()}, amount=1)
    i.accounts = [AccountMeta(env.payer.pubkey(), False, False), i.accounts[1]]
    other = env.funded()
    assert custom_error(env.send(i, other)) == 2002


def test_not_writable(env: Counter) -> None:
    ok(env.initialize())
    i = env.p.ix("increment", {"authority": env.payer.pubkey(), "counter": env.counter.pubkey()}, amount=1)
    i.accounts = [i.accounts[0], AccountMeta(env.counter.pubkey(), False, False)]
    assert custom_error(env.send(i)) == 2000


def test_wrong_owner(env: Counter) -> None:
    fake = Keypair().pubkey()
    env.plant(fake, Keypair().pubkey(), env.p.raw("Counter", authority=env.payer.pubkey()))
    assert custom_error(env.increment(1, counter=fake)) == 3007


def test_type_confusion(env: Counter) -> None:
    fake = Keypair().pubkey()
    data = discriminator("account", "Other") + env.p.raw("Counter", authority=env.payer.pubkey())[8:]
    env.plant(fake, env.p.program_id, data)
    assert custom_error(env.increment(1, counter=fake)) == 3002


def test_wrong_size(env: Counter) -> None:
    fake = Keypair().pubkey()
    env.plant(fake, env.p.program_id, env.p.raw("Counter", authority=env.payer.pubkey()) + b"\x00")
    assert custom_error(env.increment(1, counter=fake)) == 3003


def test_unknown_instruction(env: Counter) -> None:
    assert custom_error(env.send(Instruction(env.p.program_id, b"\x00" * 8, []))) == 101
    assert custom_error(env.send(Instruction(env.p.program_id, b"\x01", []))) == 101


def test_bad_instruction_data(env: Counter) -> None:
    ok(env.initialize())
    i = env.p.ix("increment", {"authority": env.payer.pubkey(), "counter": env.counter.pubkey()}, amount=1)
    assert custom_error(env.send(Instruction(env.p.program_id, bytes(i.data)[:-1], i.accounts))) == 102
    assert custom_error(env.send(Instruction(env.p.program_id, bytes(i.data) + b"\x00", i.accounts))) == 102


def test_not_enough_accounts(env: Counter) -> None:
    i = env.p.ix("increment", {"authority": env.payer.pubkey(), "counter": env.counter.pubkey()}, amount=1)
    assert custom_error(env.send(Instruction(env.p.program_id, bytes(i.data), i.accounts[:1]))) == 3005
