"""Dicts and sets in accounts, arguments, results, events and structs."""

from enum import Enum
from typing import Annotated

from suncoil import (
    Address, Init, Max, Mut, Payer, Signer, account, emit, event, instruction, require, struct, u8, u16, u64,
)

Name = Annotated[str, Max(12)]
Shares = Annotated[dict[Address, u64], Max(4)]


class Role(Enum):
    GUEST = 0
    MEMBER = 1
    ADMIN = 2


@struct
class Team:
    lead: Address
    points: Annotated[dict[Name, u16], Max(3)]


@account
class Board:
    owner: Address
    shares: Shares
    roles: Annotated[dict[Address, Role], Max(3)]
    banned: Annotated[set[Address], Max(3)]
    teams: Annotated[dict[u8, Team], Max(2)]
    rounds: Annotated[list[Annotated[set[u8], Max(4)]], Max(2)]
    extra: Annotated[dict[Name, bool], Max(2)] | None


@event
class Changed:
    shares: Shares
    banned: Annotated[set[Address], Max(3)]


@instruction
def create(payer: Payer, board: Init[Board], shares: Shares) -> None:
    board.owner = payer.key
    board.shares = shares


@instruction
def add_share(owner: Signer, board: Mut[Board], holder: Address, amount: u64) -> u64:
    require(condition=owner.key == board.owner, message="only the owner")
    require(condition=holder not in board.banned, message="this holder is banned")
    board.shares[holder] = board.shares.get(holder, 0) + amount
    emit(Changed(shares=board.shares, banned=board.banned))
    return sum(board.shares.values())


@instruction
def ban(board: Mut[Board], holders: Annotated[set[Address], Max(3)]) -> Shares:
    """Returns the shares that are left."""
    board.banned |= holders
    for holder in holders:
        board.shares.pop(holder, 0)
        board.roles.pop(holder, None)
    return board.shares


@instruction
def give_roles(board: Mut[Board], roles: Annotated[dict[Address, Role], Max(3)]) -> u64:
    board.roles.update(roles)
    return sum(1 for role in board.roles.values() if role == Role.ADMIN)


@instruction
def score(board: Mut[Board], team: u8, player: Name, points: u16) -> u16:
    if team not in board.teams:
        board.teams[team] = Team(lead=board.owner, points={})
    board.teams[team].points[player] = board.teams[team].points.get(player, 0) + points
    return sum(board.teams[team].points.values())


@instruction
def play(board: Mut[Board], numbers: Annotated[set[u8], Max(4)], extra: Annotated[dict[Name, bool], Max(2)] | None) -> u64:
    board.rounds.append(numbers.copy())
    board.extra = None if extra is None else extra.copy()
    return u64(len(board.rounds[0] & numbers))
