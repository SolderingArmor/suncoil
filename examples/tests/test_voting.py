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
    with pytest.raises(expected_exception=TransactionFailed, match="ballot"):
        voting.vote(voter=voter, poll=poll, ballot=voting.Vote.address(poll=poll, voter=voter), option=0)


def test_poll_ends(chain: LocalChain, voting: Program, poll: Address) -> None:
    chain.advance(seconds=60)
    voter = chain.wallet()
    with pytest.raises(expected_exception=TransactionFailed, match="the poll has ended"):
        voting.vote(voter=voter, poll=poll, ballot=voting.Vote.address(poll=poll, voter=voter), option=1)


def test_no_changes_after_opening(voting: Program, author: Keypair, poll: Address) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="already open"):
        voting.add_option(author=author, id=1, name="water")


def test_the_end_is_in_the_future(voting: Program, author: Keypair) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="the end is in the past"):
        voting.create_poll(author=author, id=2, question="Now?", ends_at=START)
    voting.create_poll(author=author, id=2, question="Now?", ends_at=START + 1)


def test_a_draft_is_not_a_poll(chain: LocalChain, voting: Program, author: Keypair) -> None:
    voting.create_poll(author=author, id=2, question="Tea?", ends_at=START + 60)
    draft: Address = voting.Poll.address(author=author, id=2)
    voter = chain.wallet()
    ballot: Address = voting.Vote.address(poll=draft, voter=voter)
    for option in ("yes", "no"):
        with pytest.raises(expected_exception=TransactionFailed, match="at least two options"):
            voting.open_poll(author=author, id=2)
        voting.add_option(author=author, id=2, name=option)
    with pytest.raises(expected_exception=TransactionFailed, match="the poll is not open"):
        voting.vote(voter=voter, poll=draft, ballot=ballot, option=0)
    voting.open_poll(author=author, id=2)
    voting.vote(voter=voter, poll=draft, ballot=ballot, option=0)
