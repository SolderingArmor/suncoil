"""Connect four for money: players drop marks into seven columns, and four in
a row win. The board is a text of 42 letters, so that slices with a step give
every column, row and diagonal."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mut, Payer, Seed, Signer, account, close_account, i64, instruction, now, require,
    transfer_lamports, u8, u64,
)

WIDTH: u64 = 7
HEIGHT: u64 = 6
CELLS: u64 = WIDTH * HEIGHT
TIME_TO_MOVE: i64 = 24 * 60 * 60

Board = Annotated[str, Max(CELLS)]  # row by row, from the bottom; "." is empty


@account
class Game:
    host: Address
    id: u64
    guest: Address | None
    stake: u64
    board: Board
    moves: u8
    moved_at: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("game", self.host, self.id)

    @property
    def mark(self) -> Annotated[str, Max(1)]:
        """Of the player whose turn it is."""
        return "XO"[self.moves % 2]

    def player(self) -> Address:
        """Whose turn it is. The host begins."""
        guest = self.guest
        if guest is None:
            raise ValueError("there is no guest yet")
        return self.host if self.moves % 2 == 0 else guest

    def drop(self, column: u64) -> u64:
        """Puts the mark on top of the column and returns its cell."""
        require(condition=column < WIDTH, message="there are seven columns")
        row = self.board[column::7].find(".")
        require(condition=row >= 0, message="this column is full")
        cell = u64(row) * WIDTH + column
        self.board = self.board[:cell] + self.mark + self.board[cell + 1:]
        return cell


def lines_through(board: Board, cell: u64) -> tuple[Board, Board, Board, Board]:
    """The column, the row and both diagonals of a cell."""
    row, column = divmod(cell, WIDTH)
    down_left = min(row, column)
    down_right = min(row, WIDTH - 1 - column)

    def diagonal(start: u64, step: u64, count: u64) -> Board:
        letters: Board = ""
        for i in range(count):
            letters += board[start + i * step]
        return letters

    return (
        board[column::7],
        board[row * WIDTH:(row + 1) * WIDTH],
        diagonal(start=cell - down_left * 8, step=8, count=min(HEIGHT - row, WIDTH - column) + down_left),
        diagonal(start=cell - down_right * 6, step=6, count=min(HEIGHT - row, column + 1) + down_right),
    )


def pay_winner(game: Mut[Game], winner: Address, host: Mut[AnyAccount], guest: Mut[AnyAccount]) -> None:
    if winner == host.key:
        transfer_lamports(source=game, target=host, amount=game.stake * 2)
    else:
        transfer_lamports(source=game, target=guest, amount=game.stake * 2)


@instruction
def create(host: Payer, game: Init[Game], id: u64, stake: u64) -> None:
    game.host = host.key
    game.id = id
    game.stake = stake
    game.board = "." * CELLS
    transfer_lamports(source=host, target=game, amount=stake)


@instruction
def join(guest: Mut[Signer], game: Mut[Game], stake: u64) -> None:
    require(condition=game.guest is None, message="there is a guest already")
    require(condition=game.host != guest.key, message="play with somebody else")
    require(condition=game.stake == stake, message="another stake")
    game.guest = guest.key
    game.moved_at = now()
    transfer_lamports(source=guest, target=game, amount=stake)


@instruction
def move(player: Signer, game: Mut[Game], host: Mut[AnyAccount], guest: Mut[AnyAccount], column: u8) -> bool:
    """Returns True if this move ends the game."""
    require(condition=game.player() == player.key, message="not your turn")
    require(condition=host.key == game.host and guest.key == game.guest, message="wrong players")
    require(condition=now() < game.moved_at + TIME_TO_MOVE, message="too late")
    four = game.mark * 4
    cell = game.drop(u64(column))
    down, across, rising, falling = lines_through(board=game.board, cell=cell)
    print("\n".join([game.board[start:start + 7] for start in range(35, -1, -7)]))

    if four in down or four in across or four in rising or four in falling:
        pay_winner(game=game, winner=player.key, host=host, guest=guest)
    elif "." not in game.board:
        transfer_lamports(source=game, target=guest, amount=game.stake)  # a draw
    else:
        game.moves += 1
        game.moved_at = now()
        return False
    close_account(account=game, target=host)
    return True


@instruction
def claim(game: Mut[Game], host: Mut[AnyAccount], guest: Mut[AnyAccount]) -> None:
    """The other player did not move in time. Anybody may call it."""
    require(condition=host.key == game.host and guest.key == game.guest, message="wrong players")
    require(condition=now() >= game.moved_at + TIME_TO_MOVE, message="there is still time")
    late = game.player()
    pay_winner(game=game, winner=guest.key if late == game.host else host.key, host=host, guest=guest)
    close_account(account=game, target=host)


@instruction
def cancel(host: Mut[Signer], game: Mut[Game]) -> None:
    require(condition=game.host == host.key, message="not your game")
    require(condition=game.guest is None, message="the game has begun")
    close_account(account=game, target=host)
