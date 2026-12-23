"""Calls to other programs, raw data, events, logs, time and Rust files."""

from __future__ import annotations

import math

import pytest
from helpers import PROGRAMS, fails

from suncoil.addresses import MEMO_PROGRAM, SYSTEM_PROGRAM
from suncoil.client import AccountInfo, Address, Keypair, LocalChain, Program, sol


@pytest.fixture
def program(chain: LocalChain) -> Program:
    return chain.load(PROGRAMS / "calls.py")


@pytest.fixture
def alice(chain: LocalChain) -> Keypair:
    return chain.wallet()


def test_names_from_another_file(program: Program, alice: Keypair) -> None:
    program.setup(owner=alice)
    assert program.State.get(owner=alice).value == 42
    assert program.Settings.get().fee == 21


def test_events_and_print(program: Program, alice: Keypair) -> None:
    receipt = program.report(who=alice, amount=7, mood="WILD")
    assert receipt.events == [
        {"event": "Happened", "who": alice.address, "amount": 7, "mood": program.Mood.WILD, "note": "hello"}]
    assert receipt.printed == ["amount 7 mood=Mood.WILD big=True", str(alice.address)]


def test_clock(chain: LocalChain, program: Program) -> None:
    chain.set_time(1_800_000_000)
    assert program.clock().returned == 1_800_000_000
    chain.advance(seconds=60, slots=10)
    assert program.clock().returned == 1_800_000_060


def test_rust_function(program: Program) -> None:
    for value in (0, 15, 16, 10**11):
        assert program.root(value=value).returned == math.isqrt(value)
    with fails(code=None, message="calls.py"):
        program.root(value=2**41)


def test_invoke(chain: LocalChain, program: Program, alice: Keypair) -> None:
    bob = Keypair().address
    program.pay_by_invoke(source=alice, target=bob, system=SYSTEM_PROGRAM, amount=sol(1))
    assert chain.balance(bob) == sol(1)
    with fails(code=2012, message="not the expected address"):
        program.pay_by_invoke(source=alice, target=bob, system=MEMO_PROGRAM, amount=1)


def test_invoke_with_list_of_accounts(chain: LocalChain, program: Program, alice: Keypair) -> None:
    receipt = program.say(text="hi", signers=[alice, chain.wallet()])
    assert any("hi" in line for line in receipt.logs)
    with fails(code=None):  # the memo program checks that every account signed
        program.say(text="hi", signers=[alice, Keypair().address])


def test_invoke_signed_by_pda(chain: LocalChain, program: Program, alice: Keypair) -> None:
    pot = Address.derive(program.address, "pot", alice.address)
    chain.airdrop(address=pot, lamports=sol(2))
    bob = Keypair().address
    program.pot_by_invoke(player=alice, pot=pot, target=bob, system=SYSTEM_PROGRAM, amount=sol(2))
    assert chain.balance(bob) == sol(2)


def test_program_calls_itself(program: Program, alice: Keypair) -> None:
    program.setup(owner=alice)
    state = program.State.address(owner=alice)
    program.call_myself(owner=alice, state=state, me=program, amount=10)
    assert program.State.at(state).value == 42 + 1 + 10 + 1
    receipt = program.sign_as_state(state=state, me=program)
    assert receipt.printed == [f"signed by {state}"]
    with pytest.raises(expected_exception=TypeError, match="needs the account `authority`"):
        program.needs_signature()


def test_raw_data(chain: LocalChain, program: Program, alice: Keypair) -> None:
    buffer = Keypair().address
    chain.set_account(address=buffer, account=AccountInfo(lamports=sol(1), owner=program.address, data=bytes(12)))
    assert program.raw_data(payer=alice, buffer=buffer, count=5).returned == 6
    account = chain.account(buffer)
    assert account is not None
    assert account.data == b"\7\0\0\0" + (5).to_bytes(length=8, byteorder="little") + (6).to_bytes(
        length=8, byteorder="little")
    assert program.read_outside(buffer=buffer, offset=19).returned == 0
    for offset in (20, 2**64 - 1):
        with fails(code=5904, message="outside the account's data"):
            program.read_outside(buffer=buffer, offset=offset)


def test_write_several(chain: LocalChain, program: Program) -> None:
    buffer = Keypair().address
    expected = b"\0\7ab\2\0\0\0ab\xff\1\0\0\0" + (2).to_bytes(length=8, byteorder="little")
    chain.set_account(address=buffer,
                      account=AccountInfo(lamports=sol(1), owner=program.address, data=bytes(len(expected))))
    program.write_several(buffer=buffer, text="ab")
    account = chain.account(buffer)
    assert account is not None and account.data == expected
    with fails(code=5904, message="outside the account's data"):
        program.write_several(buffer=buffer, text="abc")


def test_keccak(program: Program) -> None:
    # The hash of "abc" from the Keccak reference.
    expected = "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45"
    assert program.eth_hash(text="abc").returned.hex() == expected
