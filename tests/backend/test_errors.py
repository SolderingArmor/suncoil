"""Every failure says what happened, and where if a program knows it."""

from __future__ import annotations

import re

import pytest
from helpers import PROGRAMS

from suncoil.client import Instruction, Keypair, LocalChain, Program, TransactionFailed, sol


@pytest.fixture
def errors(chain: LocalChain) -> Program:
    return chain.load(PROGRAMS / "errors.py")


@pytest.fixture
def alice(chain: LocalChain, errors: Program) -> Keypair:
    alice = chain.wallet(sol(10))
    errors.make(owner=alice)
    return alice


def line_of(text: str) -> int:
    lines = (PROGRAMS / "errors.py").read_text().splitlines()
    return next(number for number, line in enumerate(lines, start=1) if text in line)


@pytest.mark.parametrize(argnames="count, message", argvalues=[(7, "odd"), (10, "too many")])
def test_raise(errors: Program, alice: Keypair, count: int, message: str) -> None:
    with pytest.raises(TransactionFailed) as failure:
        errors.put(owner=alice, count=count)
    assert failure.value.message == message
    assert failure.value.place == f"errors.py:{line_of(message)}"
    assert failure.value.code is not None and failure.value.code >= 6000
    assert errors.put(owner=alice, count=8).returned == 4


def test_raise_connects_accounts(chain: LocalChain, errors: Program, alice: Keypair) -> None:
    """``if box.owner != owner.key: raise`` tells clients the seeds, as
    ``require`` does; the check itself still works."""
    with pytest.raises(expected_exception=TransactionFailed, match="not yours"):
        errors.put(owner=chain.wallet(), box=errors.Box.address(owner=alice), count=2)


def test_failure_undoes_everything(chain: LocalChain, errors: Program, alice: Keypair) -> None:
    box = errors.Box.address(owner=alice)
    with pytest.raises(expected_exception=TransactionFailed, match="insufficient lamports"):
        errors.spend(owner=alice, box=box, amount=sol(50))
    assert errors.Box.at(box).count == 0


def test_reasons_of_the_chain(chain: LocalChain, errors: Program, alice: Keypair) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="^the program crashed, or needs more compute units"):
        errors.spin(rounds=10**9)  # not "hello", which the program printed
    with pytest.raises(expected_exception=TransactionFailed, match="the wallet that pays the fee has no SOL"):
        errors.spin(rounds=1, fee_payer=Keypair())
    with pytest.raises(expected_exception=TransactionFailed, match="less SOL than the rent"):
        chain.transfer(source=alice, target=Keypair(), lamports=5)
    with pytest.raises(expected_exception=TransactionFailed, match="there is no program at this address"):
        chain.send(Instruction(program=Keypair().address, accounts=[], data=b""))


def test_wrong_calls(chain: LocalChain, errors: Program, alice: Keypair) -> None:
    with pytest.raises(expected_exception=ValueError, match="box: not a Solana address"):
        errors.put(owner=alice, box="hello", count=1)
    with pytest.raises(expected_exception=TypeError, match=re.escape("did you mean `count`?")):
        errors.put(owner=alice, cuont=1)
    with pytest.raises(expected_exception=LookupError, match="there is no Box at"):
        errors.Box.get(owner=Keypair())
    with pytest.raises(expected_exception=ValueError, match="not a mint"):
        chain.mint(alice)
    with pytest.raises(expected_exception=ValueError, match="not a token account"):
        chain.token_account(alice)
