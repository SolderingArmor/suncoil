"""``Transaction``: looking at the other instructions."""

from __future__ import annotations

from dataclasses import replace

import pytest
from helpers import PROGRAMS

from suncoil.addresses import ED25519_PROGRAM, INSTRUCTIONS_SYSVAR, MEMO_PROGRAM
from suncoil.client import (
    Instruction, Keypair, LocalChain, Program, TransactionFailed, memo, signature_check,
)


@pytest.fixture
def program(chain: LocalChain) -> Program:
    return chain.load(PROGRAMS / "transaction.py")


def run(chain: LocalChain, program: Program, *instructions: Instruction, signers: tuple[Keypair, ...] = ()) -> bytes:
    """What the last instruction returned, as bytes."""
    returned: bytes = chain.send(*instructions, signers=signers).returned
    return returned


def test_places(chain: LocalChain, program: Program) -> None:
    assert program.count().returned == 100
    count = program.count.instruction()
    assert int.from_bytes(bytes=run(chain, program, memo("a"), memo("b"), count), byteorder="little") == 302
    assert "301" in chain.send(memo("a"), count, memo("b")).printed
    assert run(chain, program, memo("a"), program.second_to_last.instruction()) == MEMO_PROGRAM
    with pytest.raises(expected_exception=TransactionFailed, match="the index is out of range"):
        program.second_to_last()
    with pytest.raises(expected_exception=TransactionFailed, match="the index is out of range"):
        program.program_at(index=1)
    with pytest.raises(expected_exception=TransactionFailed, match="the index is out of range"):
        program.program_at(index=2**64 - 1)


def test_accounts(chain: LocalChain, program: Program) -> None:
    alice = chain.wallet()
    note = memo("hi", alice)
    look = program.account_at.instruction(index=0, position=0)
    assert run(chain, program, note, look, signers=(alice,)) == alice.address
    beyond = program.account_at.instruction(index=0, position=1)
    with pytest.raises(expected_exception=TransactionFailed, match="the index is out of range"):
        chain.send(note, beyond, signers=[alice])


def test_data_ends_with_the_instruction(chain: LocalChain, program: Program) -> None:
    """Never the bytes of the next instruction."""
    assert run(chain, program, memo("xyz"), program.byte_at.instruction(index=0, offset=2)) == b"z"
    for offset in (3, 40, 2**64 - 1):
        with pytest.raises(expected_exception=TransactionFailed, match="outside the account's data"):
            chain.send(memo("xyz"), program.byte_at.instruction(index=0, offset=offset))


def test_calls(chain: LocalChain, program: Program) -> None:
    alice, third = chain.wallet(), Keypair().address
    marker = program.marker.instruction(first=alice, second=Keypair(), note="x", third=third)
    other_account = program.marker.instruction(first=alice, second=third, note="x", third=Keypair())
    too_few = replace(marker, accounts=marker.accounts[:2])
    other_program = Instruction(program=MEMO_PROGRAM, accounts=[], data=b"x")
    count = program.count_markers.instruction(third=third)
    found = run(chain, program, marker, other_account, other_program, marker, count, signers=(alice,))
    assert int.from_bytes(bytes=found, byteorder="little") == 2
    with pytest.raises(expected_exception=TransactionFailed, match="needs 3 accounts"):
        chain.send(too_few, count, signers=[alice])  # it fails itself; `calls` is also false, not an error


def test_called_by_another_program(chain: LocalChain, program: Program) -> None:
    caller = chain.load(PROGRAMS / "transaction.py")  # the same code at another address
    target = program.only_directly.instruction()
    program.only_directly()
    with pytest.raises(expected_exception=TransactionFailed, match="do not call this"):
        caller.call_it(program=program, transaction=INSTRUCTIONS_SYSVAR, data=target.data)


def test_only_the_real_sysvar(chain: LocalChain, program: Program) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="this is not the expected address"):
        program.count(transaction=chain.wallet())


def test_signatures(chain: LocalChain, program: Program) -> None:
    oracle, mallory = Keypair(), Keypair()
    message = b"price" + (150).to_bytes(length=8, byteorder="little") + b"SOL"
    check = signature_check(signer=oracle, message=message, signature=oracle.sign(message))

    def is_accepted(first: Instruction, wallet: Keypair = oracle, price: int = 150) -> bool:
        ask = program.signed.instruction(wallet=wallet, price=price, note="SOL")
        return run(chain, program, first, ask) == b"\x01"

    assert is_accepted(check)
    assert not is_accepted(first=check, wallet=mallory)
    assert not is_accepted(first=check, price=151)
    assert not is_accepted(memo("no check"))
    with pytest.raises(TransactionFailed):  # the Ed25519 program refuses it
        is_accepted(signature_check(signer=oracle, message=message, signature=mallory.sign(message)))
    with pytest.raises(expected_exception=TransactionFailed, match="arithmetic overflow"):
        program.signed(wallet=oracle, price=150, note="SOL")


def test_signature_of_other_data(chain: LocalChain, program: Program) -> None:
    """A valid check of Mallory's signature that carries the oracle's address
    and message in unused bytes: programs that only compare those are fooled."""
    oracle, mallory = Keypair(), Keypair()
    message = b"price" + (999).to_bytes(length=8, byteorder="little") + b"SOL"
    signature = mallory.sign(message)
    honest_looking = bytes(oracle.address) + bytes(64) + message
    real = bytes(mallory.address) + signature
    start = 16 + len(honest_looking)
    offsets = (start + 32, 0xFFFF, start, 0xFFFF, 112, len(message), 0xFFFF)
    head = b"\x01\x00" + b"".join(v.to_bytes(length=2, byteorder="little") for v in offsets)
    forged = Instruction(program=ED25519_PROGRAM, accounts=[], data=head + honest_looking + real)
    ask = program.signed.instruction(wallet=oracle, price=999, note="SOL")
    assert run(chain, program, forged, ask) in (None, b"\x00", b"")
