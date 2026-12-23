"""Polls: each wallet votes once, until the poll ends."""

from enum import Enum
from typing import Annotated

from suncoil import (
    Address, Init, Max, Mut, Payer, Seed, Signer, account, address_of, emit, event, i64, instruction, now, require,
    struct, u8, u32, u64,
)

MAX_OPTIONS: u32 = 8


class Status(Enum):
    DRAFT = 0
    OPEN = 1


@struct
class Option:
    name: Annotated[str, Max(32)]
    votes: u64


@account
class Poll:
    author: Address
    id: u64
    question: Annotated[str, Max(100)]
    status: Status
    ends_at: i64
    options: Annotated[list[Option], Max(MAX_OPTIONS)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("poll", self.author, self.id)

    def require_open(self) -> None:
        require(condition=self.status == Status.OPEN, message="the poll is not open")
        require(condition=now() < self.ends_at, message="the poll has ended")


@account
class Vote:
    """Exists if the voter has voted, so nobody can vote twice."""

    poll: Address
    voter: Address
    option: u8

    def seeds(self) -> tuple[Seed, ...]:
        return ("vote", self.poll, self.voter)


@event
class Voted:
    poll: Address
    voter: Address
    option: u8


@instruction
def create_poll(author: Payer, poll: Init[Poll], id: u64, question: Annotated[str, Max(100)], ends_at: i64) -> None:
    require(condition=ends_at > now(), message="the end is in the past")
    poll.author = author.key
    poll.id = id
    poll.question = question
    poll.ends_at = ends_at


@instruction
def add_option(author: Signer, poll: Mut[Poll], id: u64, name: Annotated[str, Max(32)]) -> None:
    require(condition=poll.author == author.key and poll.id == id, message="not your poll")
    require(condition=poll.status == Status.DRAFT, message="the poll is already open")
    poll.options.append(Option(name=name, votes=0))


@instruction
def open_poll(author: Signer, poll: Mut[Poll], id: u64) -> None:
    require(condition=poll.author == author.key and poll.id == id, message="not your poll")
    require(condition=len(poll.options) >= 2, message="a poll needs at least two options")
    poll.status = Status.OPEN


@instruction
def vote(voter: Payer, poll: Mut[Poll], ballot: Init[Vote], option: u8) -> None:
    poll.require_open()
    poll.options[option].votes += 1
    ballot.poll = address_of(poll)
    ballot.voter = voter.key
    ballot.option = option
    emit(Voted(poll=address_of(poll), voter=voter.key, option=option))
