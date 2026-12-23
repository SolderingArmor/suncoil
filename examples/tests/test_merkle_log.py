"""Tests for merkle_log.py, with the code that makes proofs from the events."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, Record, TransactionFailed

DEPTH = 24
NOW = 1_800_000_000


def node_of(left: bytes, right: bytes) -> bytes:
    return sha256(b"\x01" + left + right).digest()


def entry_of(added: Record) -> bytes:
    return sha256(b"\x00" + added.document + bytes(added.author) + added.time.to_bytes(8, "little")).digest()


def root_and_proof(entries: list[bytes], number: int) -> tuple[bytes, list[bytes]]:
    level, empty, proof = entries, bytes(32), []
    for _ in range(DEPTH):
        level = level if len(level) % 2 == 0 else [*level, empty]
        proof.append(level[number ^ 1])
        level = [node_of(left=level[i], right=level[i + 1]) for i in range(0, len(level), 2)]
        empty, number = node_of(left=empty, right=empty), number // 2
    return level[0], proof


@pytest.fixture
def program(chain: LocalChain) -> Program:
    chain.set_time(NOW)
    return chain.load(Path(__file__).parents[1] / "merkle_log.py")


@pytest.fixture
def log(chain: LocalChain, program: Program) -> Address:
    creator = chain.wallet()
    program.create(creator=creator, name="notary")
    address: Address = program.Log.address(creator=creator, name="notary")
    return address


def add(chain: LocalChain, program: Program, log: Address, author: Keypair, text: str) -> Record:
    receipt = program.add(author=author, log=log, document=sha256(text.encode()).digest())
    chain.advance(seconds=5, slots=1)
    event: Record = receipt.events[0]
    assert receipt.returned == event.number
    return event


def check(program: Program, log: Address, added: Record, proof: list[bytes], **changes: object) -> None:
    values = {"document": added.document, "author": added.author, "time": added.time, "number": added.number, **changes}
    program.check(log=log, proof=proof, **values)


def test_every_entry(chain: LocalChain, program: Program, log: Address) -> None:
    people = [chain.wallet(), chain.wallet()]
    added = [add(chain=chain, program=program, log=log, author=people[i % 2], text=f"document {i}") for i in range(20)]
    entries = [entry_of(a) for a in added]
    state = program.Log.at(log)
    assert state.count == 20 and len(state.roots) == 16
    for size in (5, 6, 19, 20):  # the roots of the last 16 entries
        assert state.roots[size - 21] == root_and_proof(entries=entries[:size], number=0)[0]
    for i, a in enumerate(added):
        check(program=program, log=log, added=a, proof=root_and_proof(entries=entries, number=i)[1])
    # A proof from before the last entries is still valid, but not forever.
    check(program=program, log=log, added=added[2], proof=root_and_proof(entries=entries[:5], number=2)[1])
    with pytest.raises(expected_exception=TransactionFailed, match="this is not in the log"):
        check(program=program, log=log, added=added[2], proof=root_and_proof(entries=entries[:4], number=2)[1])


def test_lies(chain: LocalChain, program: Program, log: Address) -> None:
    alice, mallory = chain.wallet(), chain.wallet()
    added = [add(chain=chain, program=program, log=log, author=alice, text=text) for text in ("a", "b", "c")]
    entries = [entry_of(a) for a in added]
    proof = root_and_proof(entries=entries, number=1)[1]
    check(program=program, log=log, added=added[1], proof=proof)
    lies: list[dict[str, object]] = [
        {"author": mallory.address}, {"time": NOW}, {"document": added[0].document}, {"number": 0}, {"number": 2},
    ]
    for lie in lies:
        with pytest.raises(expected_exception=TransactionFailed, match="this is not in the log"):
            check(program=program, log=log, added=added[1], proof=proof, **lie)
    with pytest.raises(expected_exception=TransactionFailed, match="there is no such entry"):
        check(program=program, log=log, added=added[1], proof=proof, number=3)
    with pytest.raises(expected_exception=TransactionFailed,
                       match="there is no such entry"):  # the same bits above the tree
        check(program=program, log=log, added=added[1], proof=proof, number=1 + 2**DEPTH)
    with pytest.raises(ValueError):  # the client wants a proof of the full length
        check(program=program, log=log, added=added[1], proof=proof[:-1])


def test_costs(chain: LocalChain, program: Program, log: Address) -> None:
    alice = chain.wallet()
    receipt = program.add(author=alice, log=log, document=bytes(32))
    assert receipt.units < 60_000  # of 200,000


def test_a_full_log(chain: LocalChain, program: Program, log: Address) -> None:
    alice = chain.wallet()
    account = chain.account(log)
    assert account is not None
    # Nobody waits for 16 million entries, so all but the last are only counted.
    fields = {**program.Log.at(log), "count": 2**DEPTH - 1}
    data: bytes = program.Log.encode(**fields).ljust(len(account.data), b"\0")
    chain.set_account(address=log, account=replace(account, data=data))
    add(chain=chain, program=program, log=log, author=alice, text="the last one")
    with pytest.raises(expected_exception=TransactionFailed, match="this log is full"):
        add(chain=chain, program=program, log=log, author=alice, text="one too many")
    assert program.Log.at(log).count == 2**DEPTH
