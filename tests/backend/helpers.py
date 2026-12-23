"""Shared by the back-end tests."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from suncoil.client import Address, Instruction, LocalChain, Program, TransactionFailed

ROOT = Path(__file__).resolve().parents[2]
PROGRAMS = Path(__file__).resolve().parent / "programs"


@contextmanager
def fails(code: int | None, message: str = "", place: str | None = None) -> Iterator[None]:
    """The transaction must fail with this error code (None: an error that is
    not a program's own code)."""
    with pytest.raises(TransactionFailed) as caught:
        yield
    failure = caught.value
    assert failure.code == code, failure
    assert message in str(failure), failure
    if place is not None:
        assert failure.place == place, failure


def with_account(i: Instruction, index: int, **changes: Any) -> Instruction:
    """The instruction with one account changed, e.g. ``signer=False``."""
    accounts = list(i.accounts)
    accounts[index] = replace(accounts[index], **changes)
    return replace(i, accounts=accounts)


def line_of(program: str, text: str) -> str:
    """``name.py:12``: the first line that contains ``text``."""
    lines = (PROGRAMS / program).read_text(encoding="utf-8").splitlines()
    return f"{program}:{next(i for i, line in enumerate(lines, start=1) if text in line)}"


def tamper(chain: LocalChain, address: Address, change: Callable[[bytes], bytes], target: Address | None = None) -> None:
    """Rewrite an account's data, or put the result at another address."""
    account = chain.account(address)
    assert account is not None
    chain.set_account(address=target or address, account=replace(account, data=change(account.data)))


__all__ = ["PROGRAMS", "ROOT", "Program", "fails", "line_of", "tamper", "with_account"]
