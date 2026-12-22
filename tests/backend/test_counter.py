"""examples/counter.py on a local chain: what works, and every attack on an
account check that the compiler generates."""

from __future__ import annotations

import pytest
from helpers import ROOT, fails, tamper, with_account

from suncoil.client import AccountInfo, Instruction, Keypair, LocalChain, Program
from suncoil.compiler.rust import discriminator

COUNTER_SIZE = 48


@pytest.fixture
def counter(chain: LocalChain) -> Program:
    return chain.load(ROOT / "examples/counter.py")


@pytest.fixture
def alice(chain: LocalChain) -> Keypair:
    return chain.wallet()


@pytest.fixture
def mine(counter: Program, alice: Keypair) -> Keypair:
    """A counter of Alice."""
    keypair = Keypair()
    counter.initialize(authority=alice, counter=keypair)
    return keypair


def test_initialize_and_increment(chain: LocalChain, counter: Program, alice: Keypair, mine: Keypair) -> None:
    assert counter.Counter.at(mine) == {"authority": alice.address, "count": 0}
    assert chain.balance(mine) == chain.minimum_balance(COUNTER_SIZE)
    receipt = counter.increment(authority=alice, counter=mine, amount=5)
    print(f"increment: {receipt.units} CU")
    counter.increment(authority=alice, counter=mine, amount=7)
    assert counter.Counter.at(mine).count == 12


def test_reinitialize_rejected(counter: Program, alice: Keypair, mine: Keypair) -> None:
    with fails(3011, "account `counter`"):
        counter.initialize(authority=alice, counter=mine)


def test_initialize_prefunded_address(chain: LocalChain, counter: Program, alice: Keypair) -> None:
    """Sending lamports to the address first must not block creation."""
    keypair = Keypair()
    chain.transfer(alice, keypair, 1_000_000)
    counter.initialize(authority=alice, counter=keypair)
    assert chain.balance(keypair) == chain.minimum_balance(COUNTER_SIZE)


def test_initialize_checks(chain: LocalChain, counter: Program, alice: Keypair) -> None:
    with fails(3008, "account `system_program`"):
        counter.initialize(authority=alice, counter=Keypair(), system_program=Keypair())
    instruction = counter.initialize.instruction(authority=alice, counter=Keypair())
    with fails(2002, "account `counter`: the account must sign"):
        chain.send(with_account(instruction, 1, signer=False), signers=[alice])


def test_wrong_authority(chain: LocalChain, counter: Program, mine: Keypair) -> None:
    with fails(6000, "only the authority can increment", place="counter.py:20"):
        counter.increment(authority=chain.wallet(), counter=mine, amount=1)
    assert counter.Counter.at(mine).count == 0


def test_overflow(counter: Program, alice: Keypair, mine: Keypair) -> None:
    counter.increment(authority=alice, counter=mine, amount=2**64 - 2)
    with fails(None, "arithmetic overflow", place="counter.py:21"):
        counter.increment(authority=alice, counter=mine, amount=5)
    assert counter.Counter.at(mine).count == 2**64 - 2


def test_missing_rights(chain: LocalChain, counter: Program, alice: Keypair, mine: Keypair) -> None:
    instruction = counter.increment.instruction(authority=alice, counter=mine, amount=1)
    with fails(2002, "account `authority`"):
        chain.send(with_account(instruction, 0, signer=False))
    with fails(2000, "account `counter`"):
        chain.send(with_account(instruction, 1, writable=False), signers=[alice])


def test_forged_accounts(chain: LocalChain, counter: Program, alice: Keypair, mine: Keypair) -> None:
    fake = Keypair().address

    def increment() -> None:
        counter.increment(authority=alice, counter=fake, amount=1)

    content = counter.Counter.encode(authority=alice, count=0)
    chain.set_account(fake, AccountInfo(10**9, Keypair().address, content))
    with fails(3007, "belongs to another program"):
        increment()
    tamper(chain, mine.address, lambda data: discriminator("account", "Other") + data[8:], target=fake)
    with fails(3002, "different type"):
        increment()
    tamper(chain, mine.address, lambda data: data + b"\0", target=fake)
    with fails(3003, "expected layout"):
        increment()


def test_bad_instruction_data(chain: LocalChain, counter: Program, alice: Keypair, mine: Keypair) -> None:
    good = counter.increment.instruction(authority=alice, counter=mine, amount=1)
    for data in (b"", b"\1", bytes(8)):
        with fails(101, "unknown instruction"):
            chain.send(Instruction(counter.address, (), data))
    for data in (good.data[:-1], good.data + b"\0"):
        with fails(102, "does not match the arguments"):
            chain.send(Instruction(counter.address, good.accounts, data), signers=[alice])
    with fails(3005, "`increment` needs 2 accounts: authority, counter"):
        chain.send(Instruction(counter.address, good.accounts[:1], good.data), signers=[alice])
