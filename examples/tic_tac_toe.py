"""Tic-tac-toe for money. Both players put in the same stake, and the winner
takes it all. Who does not move in time loses."""

from enum import Enum
from typing import Annotated

from suncoil import (
    Address, AnyAccount, Exactly, Init, Mut, Payer, Seed, Signer, account, close_account, i64, instruction, now,
    require, transfer_lamports, u8, u64,
)

TIME_TO_MOVE: i64 = 60 * 60


class Mark(Enum):
    NONE = 0
    X = 1  # the host, who begins
    O = 2


class Result(Enum):
    WAITING = 0  # for a guest
    RUNNING = 1
    X_WON = 2
    O_WON = 3
    DRAW = 4


Line = Annotated[list[u8], Exactly(3)]
LINES: Annotated[list[Line], Exactly(8)] = [
    [0, 1, 2], [3, 4, 5], [6, 7, 8], [0, 3, 6], [1, 4, 7], [2, 5, 8], [0, 4, 8], [2, 4, 6],
]


@account
class Game:
    host: Address
    id: u64
    guest: Address
    stake: u64
    board: Annotated[list[Mark], Exactly(9)]
    moves: u8
    result: Result
    move_until: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("game", self.host, self.id)

    def turn(self) -> Mark:
        return Mark.X if self.moves % 2 == 0 else Mark.O

    def has_won(self, mark: Mark) -> bool:
        for line in LINES:
            if self.board[u64(line[0])] is mark and self.board[u64(line[1])] is mark and self.board[u64(line[2])] is mark:
                return True
        return False


@instruction
def open_game(host: Payer, game: Init[Game], id: u64, stake: u64) -> None:
    game.host = host.key
    game.id = id
    game.stake = stake
    transfer_lamports(source=host, target=game, amount=stake)


@instruction
def join(guest: Mut[Signer], game: Mut[Game]) -> None:
    require(condition=game.result is Result.WAITING, message="somebody is playing already")
    require(condition=guest.key != game.host, message="find somebody else to play with")
    game.guest = guest.key
    game.result = Result.RUNNING
    game.move_until = now() + TIME_TO_MOVE
    transfer_lamports(source=guest, target=game, amount=game.stake)


@instruction
def play(player: Signer, game: Mut[Game], position: u8) -> None:
    require(condition=game.result is Result.RUNNING, message="this game is not running")
    require(condition=now() <= game.move_until, message="too late")
    mark = game.turn()
    require(condition=player.key == (game.host if mark is Mark.X else game.guest), message="not your turn")
    require(condition=position < 9, message="the board has 9 fields")
    require(condition=game.board[u64(position)] is Mark.NONE, message="this field is taken")
    game.board[u64(position)] = mark
    game.moves += 1
    game.move_until = now() + TIME_TO_MOVE
    if game.has_won(mark):
        game.result = Result.X_WON if mark is Mark.X else Result.O_WON
    elif game.moves == 9:
        game.result = Result.DRAW


@instruction
def call_time(game: Mut[Game]) -> None:
    """Anybody can end a game whose player does not move."""
    require(condition=game.result is Result.RUNNING, message="this game is not running")
    require(condition=now() > game.move_until, message="there is still time")
    game.result = Result.O_WON if game.turn() is Mark.X else Result.X_WON


@instruction
def pay_out(game: Mut[Game], host: Mut[AnyAccount], guest: Mut[AnyAccount]) -> None:
    """Anybody can send this after the end. The rent goes back to the host."""
    require(condition=host.key == game.host and guest.key == game.guest, message="wrong players")
    if game.result is Result.X_WON:
        transfer_lamports(source=game, target=host, amount=2 * game.stake)
    elif game.result is Result.O_WON:
        transfer_lamports(source=game, target=guest, amount=2 * game.stake)
    elif game.result is Result.DRAW:
        transfer_lamports(source=game, target=host, amount=game.stake)
        transfer_lamports(source=game, target=guest, amount=game.stake)
    else:
        raise ValueError("the game is not over")
    close_account(account=game, target=host)


@instruction
def cancel(host: Mut[Signer], game: Mut[Game]) -> None:
    require(condition=game.host == host.key, message="not your game")
    require(condition=game.result is Result.WAITING, message="the game has begun")
    close_account(account=game, target=host)
