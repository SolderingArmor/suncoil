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
    with fails(code=3011, message="account `counter`"):
        counter.initialize(authority=alice, counter=mine)


def test_initialize_prefunded_address(chain: LocalChain, counter: Program, alice: Keypair) -> None:
    """Sending lamports to the address first must not block creation."""
    keypair = Keypair()
    chain.transfer(source=alice, target=keypair, lamports=1_000_000)
    counter.initialize(authority=alice, counter=keypair)
    assert chain.balance(keypair) == chain.minimum_balance(COUNTER_SIZE)


def test_initialize_checks(chain: LocalChain, counter: Program, alice: Keypair) -> None:
    with fails(code=3008, message="account `system_program`"):
        counter.initialize(authority=alice, counter=Keypair(), system_program=Keypair())
    instruction = counter.initialize.instruction(authority=alice, counter=Keypair())
    with fails(code=2002, message="account `counter`: the account must sign"):
        chain.send(with_account(i=instruction, index=1, signer=False), signers=[alice])


def test_wrong_authority(chain: LocalChain, counter: Program, mine: Keypair) -> None:
    with fails(code=6000, message="only the authority can increment", place="counter.py:20"):
        counter.increment(authority=chain.wallet(), counter=mine, amount=1)
    assert counter.Counter.at(mine).count == 0


def test_overflow(counter: Program, alice: Keypair, mine: Keypair) -> None:
    counter.increment(authority=alice, counter=mine, amount=2**64 - 2)
    with fails(code=None, message="arithmetic overflow", place="counter.py:21"):
        counter.increment(authority=alice, counter=mine, amount=5)
    assert counter.Counter.at(mine).count == 2**64 - 2


def test_missing_rights(chain: LocalChain, counter: Program, alice: Keypair, mine: Keypair) -> None:
    instruction = counter.increment.instruction(authority=alice, counter=mine, amount=1)
    with fails(code=2002, message="account `authority`"):
        chain.send(with_account(i=instruction, index=0, signer=False))
    with fails(code=2000, message="account `counter`"):
        chain.send(with_account(i=instruction, index=1, writable=False), signers=[alice])


def test_forged_accounts(chain: LocalChain, counter: Program, alice: Keypair, mine: Keypair) -> None:
    fake = Keypair().address

    def increment() -> None:
        counter.increment(authority=alice, counter=fake, amount=1)

    content = counter.Counter.encode(authority=alice, count=0)
    chain.set_account(address=fake, account=AccountInfo(lamports=10**9, owner=Keypair().address, data=content))
    with fails(code=3007, message="belongs to another program"):
        increment()
    tamper(chain=chain, address=mine.address,
           change=lambda data: discriminator(namespace="account", name="Other") + data[8:], target=fake)
    with fails(code=3002, message="different type"):
        increment()
    tamper(chain=chain, address=mine.address, change=lambda data: data + b"\0", target=fake)
    with fails(code=3003, message="expected layout"):
        increment()


def test_bad_instruction_data(chain: LocalChain, counter: Program, alice: Keypair, mine: Keypair) -> None:
    good = counter.increment.instruction(authority=alice, counter=mine, amount=1)
    for data in (b"", b"\1", bytes(8)):
        with fails(code=101, message="unknown instruction"):
            chain.send(Instruction(program=counter.address, accounts=(), data=data))
    for data in (good.data[:-1], good.data + b"\0"):
        with fails(code=102, message="does not match the arguments"):
            chain.send(Instruction(program=counter.address, accounts=good.accounts, data=data), signers=[alice])
    with fails(code=3005, message="`increment` needs 2 accounts: authority, counter"):
        chain.send(Instruction(program=counter.address, accounts=good.accounts[:1], data=good.data), signers=[alice])
