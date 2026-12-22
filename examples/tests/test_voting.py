"""Tests for voting.py."""

from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed

START = 1_800_000_000


@pytest.fixture
def voting(chain: LocalChain) -> Program:
    chain.set_time(START)
    return chain.load(Path(__file__).parents[1] / "voting.py")


@pytest.fixture
def author(chain: LocalChain) -> Keypair:
    return chain.wallet()


@pytest.fixture
def poll(voting: Program, author: Keypair) -> Address:
    voting.create_poll(author=author, id=1, question="Tea or coffee?", ends_at=START + 60)
    voting.add_option(author=author, id=1, name="tea")
    voting.add_option(author=author, id=1, name="coffee")
    voting.open_poll(author=author, id=1)
    address: Address = voting.Poll.address(author=author, id=1)
    return address


def test_vote_once(chain: LocalChain, voting: Program, poll: Address) -> None:
    voter = chain.wallet()
    receipt = voting.vote(voter=voter, poll=poll, ballot=voting.Vote.address(poll=poll, voter=voter), option=1)
    assert receipt.events == [{"event": "Voted", "poll": poll, "voter": voter.address, "option": 1}]
    assert [option.votes for option in voting.Poll.at(poll).options] == [0, 1]
    with pytest.raises(TransactionFailed, match="ballot"):
        voting.vote(voter=voter, poll=poll, ballot=voting.Vote.address(poll=poll, voter=voter), option=0)


def test_poll_ends(chain: LocalChain, voting: Program, poll: Address) -> None:
    chain.advance(seconds=60)
    voter = chain.wallet()
    with pytest.raises(TransactionFailed, match="the poll has ended"):
        voting.vote(voter=voter, poll=poll, ballot=voting.Vote.address(poll=poll, voter=voter), option=1)


def test_no_changes_after_opening(voting: Program, author: Keypair, poll: Address) -> None:
    with pytest.raises(TransactionFailed, match="already open"):
        voting.add_option(author=author, id=1, name="water")
