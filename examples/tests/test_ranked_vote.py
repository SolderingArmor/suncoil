"""Tests for ranked_vote.py, also with random ballots against a model."""

import random
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed

NOW = 1_800_000_000
DAY = 24 * 3600
NAMES = ["Ann", "Bob", "Carol", "Dave", "Eve", "Frank"]


class Election:
    def __init__(self, chain: LocalChain, program: Program, voters: int, candidates: int = 3) -> None:
        self.chain, self.program, self.host = chain, program, chain.wallet()
        program.create(host=self.host, question="Who leads?", ends_at=chain.time + DAY, candidates=NAMES[:candidates])
        self.address: Address = program.Election.address(host=self.host, question="Who leads?")
        self.voters = [chain.wallet() for _ in range(voters)]
        for start in range(0, voters, 20):
            self.allow(self.voters[start:start + 20])

    def allow(self, voters: list[Keypair], host: Keypair | None = None) -> None:
        self.program.allow(host=host or self.host, election=self.address, voters={voter.address for voter in voters})
        self.chain.advance(slots=1)

    def vote(self, voter: Keypair, ranking: list[int]) -> None:
        self.program.vote(voter=voter, election=self.address, ranking=ranking)
        self.chain.advance(slots=1)

    def result(self) -> tuple[str, int, int]:
        self.chain.advance(seconds=DAY)
        result = self.program.result(election=self.address).returned
        return result.winner, result.votes, result.rounds


@pytest.fixture
def program(chain: LocalChain) -> Program:
    chain.set_time(NOW)
    return chain.load(Path(__file__).parents[1] / "ranked_vote.py")


def test_second_choices_count(chain: LocalChain, program: Program) -> None:
    election = Election(chain=chain, program=program, voters=9)
    for voter, ranking in zip(election.voters, [[0]] * 4 + [[1, 2]] * 3 + [[2, 1]] * 2):
        election.vote(voter=voter, ranking=ranking)
    assert election.result() == ("Bob", 5, 2), "Ann was first in the first round, but most prefer the others"


def test_more_than_half_wins_at_once(chain: LocalChain, program: Program) -> None:
    election = Election(chain=chain, program=program, voters=5)
    for voter, ranking in zip(election.voters, [[2]] * 3 + [[0, 1]] * 2):
        election.vote(voter=voter, ranking=ranking)
    assert election.result() == ("Carol", 3, 1)


def test_a_ballot_can_change(chain: LocalChain, program: Program) -> None:
    election = Election(chain=chain, program=program, voters=1)
    election.vote(voter=election.voters[0], ranking=[0, 1, 2])
    election.vote(voter=election.voters[0], ranking=[1])
    assert [list(ballot) for ballot in program.Election.at(election.address).ballots.values()] == [[1]]
    assert election.result() == ("Bob", 1, 1)


def test_wrong_ballots(chain: LocalChain, program: Program) -> None:
    election = Election(chain=chain, program=program, voters=2)
    voter = election.voters[0]
    for ranking, message in [([], "name each candidate once"), ([0, 0], "name each candidate once"), ([3], "no such candidate")]:
        with pytest.raises(expected_exception=TransactionFailed, match=message):
            election.vote(voter=voter, ranking=ranking)
    with pytest.raises(expected_exception=TransactionFailed, match="you cannot vote here"):
        election.vote(voter=chain.wallet(), ranking=[0])
    with pytest.raises(expected_exception=TransactionFailed, match="only the host"):
        election.allow(voters=[chain.wallet()], host=voter)
    with pytest.raises(expected_exception=TransactionFailed, match="still running"):
        program.result(election=election.address)
    with pytest.raises(expected_exception=TransactionFailed, match="nobody has voted"):
        election.result()
    with pytest.raises(expected_exception=TransactionFailed, match="the election is over"):
        election.vote(voter=voter, ranking=[0])
    with pytest.raises(expected_exception=TransactionFailed, match="the election is over"):
        election.allow([chain.wallet()])


@pytest.mark.parametrize(argnames="candidates, message", argvalues=[
    (["Ann"], "name two"), (["Ann", " "], "name two"), (["Ann", "Bob", "Ann"], "the same name"),
])
def test_wrong_candidates(chain: LocalChain, program: Program, candidates: list[str], message: str) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match=message):
        program.create(host=chain.wallet(), question="?", ends_at=NOW + DAY, candidates=candidates)


def test_the_end_is_in_the_future(chain: LocalChain, program: Program) -> None:
    host = chain.wallet()
    with pytest.raises(expected_exception=TransactionFailed, match="this is in the past"):
        program.create(host=host, question="?", ends_at=NOW, candidates=NAMES)
    program.create(host=host, question="?", ends_at=NOW + 1, candidates=NAMES)


def winner_of(ballots: list[list[int]], candidates: int) -> tuple[str, int, int]:
    left, rounds = list(range(candidates)), 1
    while True:
        tops = [next(number for number in ballot if number in left) for ballot in ballots if set(ballot) & set(left)]
        votes = {number: tops.count(number) for number in left}
        best = max(left, key=lambda number: (votes[number], -number))
        if votes[best] * 2 > len(tops) or len(left) == 1:
            return NAMES[best], votes[best], rounds
        left.remove(min(left, key=lambda number: (votes[number], -number)))
        rounds += 1


@pytest.mark.parametrize(argnames="seed", argvalues=range(12))
def test_random_elections(chain: LocalChain, program: Program, seed: int) -> None:
    rng = random.Random(seed)
    candidates, voters = rng.randint(a=2, b=6), 40 if seed == 0 else rng.randint(a=1, b=15)
    election = Election(chain=chain, program=program, voters=voters, candidates=candidates)
    ballots = [rng.sample(population=range(candidates), k=rng.randint(a=1, b=candidates)) for _ in range(voters)]
    for voter, ballot in zip(election.voters, ballots):
        election.vote(voter=voter, ranking=ballot)
    assert election.result() == winner_of(ballots=ballots, candidates=candidates)
