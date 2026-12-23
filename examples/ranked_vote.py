"""An election where voters rank the candidates. If nobody is first on more
than half of the ballots, the last candidate drops out, and their voters'
next choice counts. So nobody wastes a vote on a small party."""

from typing import Annotated

from suncoil import (
    Address, Init, Max, Mut, Payer, Seed, Signer, account, i64, instruction, now, require, struct, u8, u16, u64,
)

MAX_VOTERS: u16 = 40

Name = Annotated[str, Max(20)]
Ranking = Annotated[list[u8], Max(6)]  # numbers of candidates, the best one first
Tally = Annotated[dict[u8, u16], Max(6)]


@struct
class Result:
    winner: Name
    votes: u16
    rounds: u8


@account
class Election:
    host: Address
    question: Annotated[str, Max(32)]
    ends_at: i64
    candidates: Annotated[list[Name], Max(6)]
    voters: Annotated[set[Address], Max(MAX_VOTERS)]  # who may vote
    ballots: Annotated[dict[Address, Ranking], Max(MAX_VOTERS)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("election", self.host, self.question)

    def count(self, out: Annotated[set[u8], Max(6)]) -> Tally:
        """Counts the best choice of every ballot that is still there."""
        tally: Tally = {number: 0 for number in range(u8(len(self.candidates))) if number not in out}
        for ranking in self.ballots.values():
            choice = next((number for number in ranking if number not in out), None)
            if choice is not None:
                tally[choice] += 1
        return tally


@instruction
def create(
    host: Payer, election: Init[Election], question: Annotated[str, Max(32)], ends_at: i64,
    candidates: Annotated[list[Name], Max(6)],
) -> None:
    require(condition=ends_at > now(), message="this is in the past")
    require(condition=len(candidates) >= 2 and all(name.strip() != "" for name in candidates),
            message="name two candidates")
    require(condition=len(set(candidates)) == len(candidates), message="two candidates have the same name")
    election.host = host.key
    election.question = question
    election.ends_at = ends_at
    election.candidates = candidates


@instruction
def allow(host: Signer, election: Mut[Election], voters: Annotated[set[Address], Max(20)]) -> u64:
    require(condition=election.host == host.key, message="only the host")
    require(condition=now() < election.ends_at, message="the election is over")
    election.voters |= voters
    return len(election.voters)


@instruction
def vote(voter: Signer, election: Mut[Election], *, ranking: Ranking) -> None:
    """A voter may change their ballot until the end. Not all candidates have
    to be on it."""
    require(condition=voter.key in election.voters, message="you cannot vote here")
    require(condition=now() < election.ends_at, message="the election is over")
    require(condition=len(ranking) > 0 and len(set(ranking)) == len(ranking), message="name each candidate once")
    require(condition=u64(max(ranking)) < len(election.candidates), message="no such candidate")
    election.ballots[voter.key] = ranking


@instruction
def result(election: Election) -> Result:
    """Of two candidates with the same few votes, the later one drops out."""
    require(condition=now() >= election.ends_at, message="the election is still running")
    require(condition=len(election.ballots) > 0, message="nobody has voted")
    out: Annotated[set[u8], Max(6)] = set()
    rounds: u8 = 1
    while True:
        tally = election.count(out)
        best = max(tally, key=lambda number: tally[number])
        if tally[best] * 2 > sum(tally.values()) or len(tally) == 1:
            return Result(winner=election.candidates[best], votes=tally[best], rounds=rounds)
        out.add(min(list(tally)[::-1], key=lambda number: tally[number]))
        rounds += 1
