"""Tests for counter.py. Run them with ``suncoil test`` or ``pytest``."""

from pathlib import Path

import pytest

from suncoil.client import Keypair, LocalChain, Program, TransactionFailed


@pytest.fixture
def program(chain: LocalChain) -> Program:
    return chain.load(Path(__file__).parents[1] / "counter.py")


def test_count(chain: LocalChain, program: Program) -> None:
    alice, counter = chain.wallet(), Keypair()
    program.initialize(authority=alice, counter=counter)
    program.increment(authority=alice, counter=counter, amount=5)
    program.increment(authority=alice, counter=counter, amount=2)
    assert program.Counter.at(counter).count == 7


def test_only_the_authority_counts(chain: LocalChain, program: Program) -> None:
    counter = Keypair()
    program.initialize(authority=chain.wallet(), counter=counter)
    with pytest.raises(expected_exception=TransactionFailed, match="only the authority can increment"):
        program.increment(authority=chain.wallet(), counter=counter, amount=1)
