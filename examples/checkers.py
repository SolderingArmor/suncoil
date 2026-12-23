"""Checkers (English draughts) for money. A move is the path of one piece;
whoever can capture has to, and goes on as long as there is something to
capture."""

from enum import Enum
from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mut, Payer, Seed, Signer, account, close_account, i64, instruction, now, require,
    transfer_lamports, u8, u16, u64,
)

SIZE: i64 = 8
CELLS: u64 = 64
TIME_TO_MOVE: i64 = 24 * 60 * 60
QUIET_MOVES: u16 = 80  # a draw after so many moves without a capture or a man that moves

Board = Annotated[str, Max(CELLS)]
Letter = Annotated[str, Max(4)]  # what `board[0]` gives
Direction = tuple[i64, i64]  # rows up, columns to the right
START: Board = (
    ".w.w.w.w"
    "w.w.w.w."
    ".w.w.w.w"
    "........"
    "........"
    "b.b.b.b."
    ".b.b.b.b"
    "b.b.b.b."
)


class Side(Enum):
    WHITE = 0
    BLACK = 1

    @property
    def other(self) -> "Side":
        return Side.BLACK if self == Side.WHITE else Side.WHITE

    def owns(self, piece: Letter) -> bool:
        return piece.lower() == ("w" if self == Side.WHITE else "b")

    @property
    def last_row(self) -> i64:
        return SIZE - 1 if self == Side.WHITE else 0


@account
class Game:
    host: Address  # plays white and begins
    id: u64
    guest: Address | None
    stake: u64
    board: Board  # row by row; capital letters are kings
    turn: Side
    quiet: u16
    moved_at: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("checkers", self.host, self.id)

    def player(self) -> Address:
        guest = self.guest
        if guest is None:
            raise ValueError("there is no guest yet")
        return self.host if self.turn == Side.WHITE else guest


def cell_at(row: i64, column: i64) -> u64 | None:
    if 0 <= row < SIZE and 0 <= column < SIZE:
        return u64(row * SIZE + column)
    return None


def directions(piece: Letter) -> Annotated[list[Direction], Max(4)]:
    """Men only go forward, kings also back."""
    if piece == "w":
        return [(1, -1), (1, 1)]
    if piece == "b":
        return [(-1, -1), (-1, 1)]
    return [(1, -1), (1, 1), (-1, -1), (-1, 1)]


def can_step(board: Board, start: u64) -> bool:
    row, column = divmod(i64(start), SIZE)
    for up, right in directions(board[start]):
        cell = cell_at(row=row + up, column=column + right)
        if cell is not None and board[cell] == ".":
            return True
    return False


def can_capture(board: Board, start: u64, side: Side) -> bool:
    row, column = divmod(i64(start), SIZE)
    for up, right in directions(board[start]):
        between, end = (cell_at(row=row + up, column=column + right),
                        cell_at(row=row + 2 * up, column=column + 2 * right))
        if between is None or end is None:
            continue
        if side.other.owns(board[between]) and board[end] == ".":
            return True
    return False


def put(board: Board, cell: u64, piece: Letter) -> Board:
    return board[:cell] + piece + board[cell + 1:]


def pieces_of(board: Board, side: Side) -> Annotated[list[u64], Max(12)]:
    return [cell for cell, piece in enumerate(board) if side.owns(piece)]


def follow(board: Board, path: Annotated[list[u8], Max(12)], side: Side) -> tuple[Board, bool]:
    """The board after the move, and if it captured something."""
    require(condition=len(path) >= 2 and all(cell < 64 for cell in path), message="a move needs a start and an end")
    start = u64(path[0])
    piece = board[start]
    require(condition=side.owns(piece), message="not your piece")
    must_capture = any(can_capture(board=board, start=cell, side=side) for cell in pieces_of(board=board, side=side))

    for before, after in zip(path, path[1:]):
        row, column = divmod(i64(before), SIZE)
        new_row, new_column = divmod(i64(after), SIZE)
        up, right = new_row - row, new_column - column
        require(condition=board[u64(after)] == ".", message="there is a piece already")
        if not must_capture:
            require(condition=(up, right) in directions(piece), message="not a move of this piece")
            require(condition=len(path) == 2, message="only one step")
        else:
            require(condition=abs(up) == 2 and abs(right) == 2, message="you have to capture")
            require(condition=(up // 2, right // 2) in directions(piece), message="not a move of this piece")
            between = u64((row + new_row) // 2 * SIZE + (column + new_column) // 2)
            require(condition=side.other.owns(board[between]), message="there is nothing to capture")
            board = put(board=board, cell=between, piece=".")
        board = put(board=put(board=board, cell=u64(before), piece="."), cell=u64(after), piece=piece)

    end = u64(path[-1])
    if piece.islower() and i64(end) // SIZE == side.last_row:
        board = put(board=board, cell=end, piece=piece.upper())  # a new king; its move ends here
    elif must_capture:
        require(condition=not can_capture(board=board, start=end, side=side), message="go on, there is more to capture")
    return board, must_capture


@instruction
def create(host: Payer, game: Init[Game], id: u64, stake: u64) -> None:
    game.host = host.key
    game.id = id
    game.stake = stake
    game.board = START
    transfer_lamports(source=host, target=game, amount=stake)


@instruction
def join(guest: Mut[Signer], game: Mut[Game], stake: u64) -> None:
    require(condition=game.guest is None, message="there is a guest already")
    require(condition=game.host != guest.key, message="play with somebody else")
    require(condition=game.stake == stake, message="another stake")
    game.guest = guest.key
    game.moved_at = now()
    transfer_lamports(source=guest, target=game, amount=stake)


def pay_winner(game: Mut[Game], winner: Side, host: Mut[AnyAccount], guest: Mut[AnyAccount]) -> None:
    require(condition=host.key == game.host and guest.key == game.guest, message="wrong players")
    if winner == Side.WHITE:
        transfer_lamports(source=game, target=host, amount=game.stake * 2)
    else:
        transfer_lamports(source=game, target=guest, amount=game.stake * 2)


@instruction
def move(
    player: Signer, game: Mut[Game], host: Mut[AnyAccount], guest: Mut[AnyAccount], path: Annotated[list[u8], Max(12)],
) -> bool:
    """``path`` are the cells where the piece stops, from 0 to 63. Returns
    True if this move ends the game."""
    require(condition=game.player() == player.key, message="not your turn")
    require(condition=host.key == game.host and guest.key == game.guest, message="wrong players")
    require(condition=now() < game.moved_at + TIME_TO_MOVE, message="too late")
    side = game.turn
    is_man = game.board[u64(path[0])].islower()
    game.board, has_captured = follow(board=game.board, path=path, side=side)
    game.quiet = 0 if has_captured or is_man else game.quiet + 1
    game.turn = side.other
    game.moved_at = now()
    for start in range(56, -1, -8):
        print(game.board[start:start + 8])

    can_go_on = any(
        can_step(board=game.board, start=cell) or can_capture(board=game.board, start=cell, side=side.other)
        for cell in pieces_of(board=game.board, side=side.other)
    )
    if not can_go_on:
        pay_winner(game=game, winner=side, host=host, guest=guest)
    elif game.quiet >= QUIET_MOVES:
        transfer_lamports(source=game, target=guest, amount=game.stake)  # a draw
    else:
        return False
    close_account(account=game, target=host)
    return True


@instruction
def give_up(player: Signer, game: Mut[Game], host: Mut[AnyAccount], guest: Mut[AnyAccount]) -> None:
    require(condition=player.key in (host.key, guest.key), message="not your game")
    pay_winner(game=game, winner=Side.BLACK if player.key == host.key else Side.WHITE, host=host, guest=guest)
    close_account(account=game, target=host)


@instruction
def claim(game: Mut[Game], host: Mut[AnyAccount], guest: Mut[AnyAccount]) -> None:
    """The other player did not move in time. Anybody may call it."""
    require(condition=game.guest is not None, message="there is no guest yet")
    require(condition=now() >= game.moved_at + TIME_TO_MOVE, message="there is still time")
    pay_winner(game=game, winner=game.turn.other, host=host, guest=guest)
    close_account(account=game, target=host)


@instruction
def cancel(host: Mut[Signer], game: Mut[Game]) -> None:
    require(condition=game.host == host.key, message="not your game")
    require(condition=game.guest is None, message="the game has begun")
    close_account(account=game, target=host)
