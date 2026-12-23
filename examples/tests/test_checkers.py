"""Tests for checkers.py: whole random games against a second implementation."""

import random
from dataclasses import replace
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol

DAY = 24 * 3600
Board = list[str]
START = list(".w.w.w.ww.w.w.w..w.w.w.w................b.b.b.b..b.b.b.bb.b.b.b.")


def steps(piece: str) -> list[tuple[int, int]]:
    ups = {"w": [1], "b": [-1]}.get(piece, [1, -1])
    return [(up, right) for up in ups for right in (-1, 1)]


def captures(board: Board, cell: int) -> list[tuple[int, int]]:
    """The cells between and behind, for one capture."""
    found, piece = [], board[cell]
    for up, right in steps(piece):
        row, column = cell // 8 + 2 * up, cell % 8 + 2 * right
        if 0 <= row < 8 and 0 <= column < 8:
            between, end = cell + 8 * up + right, row * 8 + column
            if board[between].lower() not in (".", piece.lower()) and board[end] == ".":
                found.append((between, end))
    return found


def capture_paths(board: Board, cell: int) -> list[list[int]]:
    paths = []
    for between, end in captures(board=board, cell=cell):
        after = board[:]
        after[end], after[cell], after[between] = board[cell], ".", "."
        paths += [[cell, *path] for path in capture_paths(board=after, cell=end) or [[end]]]
    return paths


def moves(board: Board, side: str) -> list[list[int]]:
    cells = [cell for cell, piece in enumerate(board) if piece.lower() == side]
    if paths := [path for cell in cells for path in capture_paths(board=board, cell=cell)]:
        return paths
    found = []
    for cell in cells:
        for up, right in steps(board[cell]):
            row, column = cell // 8 + up, cell % 8 + right
            if 0 <= row < 8 and 0 <= column < 8 and board[row * 8 + column] == ".":
                found.append([cell, row * 8 + column])
    return found


def play(board: Board, path: list[int]) -> Board:
    board = board[:]
    for before, after in zip(path, path[1:]):
        if abs(after // 8 - before // 8) == 2:
            board[(before + after) // 2] = "."
        board[after], board[before] = board[before], "."
    if (board[path[-1]], path[-1] // 8) in (("w", 7), ("b", 0)):
        board[path[-1]] = board[path[-1]].upper()
    return board


class Game:
    def __init__(self, chain: LocalChain, program: Program) -> None:
        self.chain, self.program = chain, program
        self.players = {"w": chain.wallet(), "b": chain.wallet()}
        program.create(host=self.players["w"], id=1, stake=sol(1))
        self.address: Address = program.Game.address(host=self.players["w"], id=1)
        program.join(guest=self.players["b"], game=self.address, stake=sol(1))

    def accounts(self) -> dict[str, Address]:
        return {"game": self.address, "host": self.players["w"].address, "guest": self.players["b"].address}

    def move(self, side: str, path: list[int], player: Keypair | None = None) -> bool:
        receipt = self.program.move(player=player or self.players[side], path=path, **self.accounts())
        self.chain.advance(slots=1)
        assert receipt.units < 900_000
        return bool(receipt.returned)

    def set_board(self, board: str, turn: str = "WHITE", quiet: int = 0) -> None:
        """Puts another position on the chain."""
        account = self.chain.account(self.address)
        assert account is not None
        data = account.data.replace("".join(self.board()).encode(), board.encode())
        end = data.index(board.encode()) + 64
        data = data[:end] + bytes([turn == "BLACK"]) + quiet.to_bytes(length=2, byteorder="little") + data[end + 3:]
        self.chain.set_account(address=self.address, account=replace(account, data=data))
        assert self.board() == list(board) and self.program.Game.at(self.address).quiet == quiet

    def board(self) -> Board:
        return list(self.program.Game.at(self.address).board)

    def balance(self, side: str) -> int:
        return self.chain.balance(self.players[side])


@pytest.fixture
def game(chain: LocalChain) -> Game:
    chain.set_time(1_800_000_000)
    return Game(chain=chain, program=chain.load(Path(__file__).parents[1] / "checkers.py"))


@pytest.mark.parametrize(argnames="seed", argvalues=range(8))
def test_random_games(game: Game, seed: int) -> None:
    """Every move gives the same board as in the second implementation, and
    wrong ones are refused."""
    rng, board, side = random.Random(seed), START, "w"
    assert game.board() == START
    for _ in range(300):
        possible = moves(board=board, side=side)
        if not possible:
            break
        wrong = [rng.randrange(64) for _ in range(rng.randint(a=1, b=4))]
        if wrong not in possible:
            with pytest.raises(TransactionFailed):
                game.move(side=side, path=wrong)
        path = rng.choice(possible)
        other = "b" if side == "w" else "w"
        before = game.balance(side)
        board = play(board=board, path=path)
        is_over = game.move(side=side, path=path)
        assert is_over == (not moves(board=board, side=other)) or is_over  # a draw is also an end
        if is_over:
            assert game.chain.account(game.address) is None
            assert moves(board=board, side=other) or game.balance(side) >= before + sol(2)
            return
        assert game.board() == board
        side = other
    raise AssertionError("the game did not end")


def test_captures(game: Game) -> None:
    empty = ["."] * 64
    for cell, piece in ((9, "w"), (18, "b"), (36, "b"), (63, "b"), (16, "w")):
        empty[cell] = piece
    game.set_board("".join(empty))
    with pytest.raises(expected_exception=TransactionFailed, match="you have to capture"):
        game.move(side="w", path=[16, 25])
    with pytest.raises(expected_exception=TransactionFailed, match="there is more to capture"):
        game.move(side="w", path=[9, 27])
    game.move(side="w", path=[9, 27, 45])
    assert [cell for cell, piece in enumerate(game.board()) if piece != "."] == [16, 45, 63]


def test_kings(game: Game) -> None:
    empty = ["."] * 64
    empty[49], empty[62] = "w", "b"
    game.set_board("".join(empty))
    game.move(side="w", path=[49, 56])
    assert game.board()[56] == "W"
    empty = ["."] * 64
    empty[56], empty[62] = "W", "b"
    game.set_board("".join(empty))
    game.move(side="w", path=[56, 49])  # a king also goes back


def test_a_draw(game: Game) -> None:
    empty = ["."] * 64
    empty[0], empty[63] = "W", "B"
    game.set_board(board="".join(empty), quiet=79)
    before = game.balance("w"), game.balance("b")
    assert game.move(side="w", path=[0, 9])
    assert game.balance("b") == before[1] + sol(1)
    assert game.balance("w") > before[0] + sol(1), "and the rent"


def test_wrong_moves(game: Game) -> None:
    mallory = game.chain.wallet()
    for side, path, message in (
        ("b", [40, 33], "not your turn"), ("w", [40, 33], "not your piece"), ("w", [30, 39], "not your piece"),
        ("w", [17, 17], "there is a piece already"), ("w", [17, 25], "not a move of this piece"),
        ("w", [17, 24, 33], "only one step"), ("w", [17], "a start and an end"), ("w", [17, 200], "a start and an end"),
        ("w", [23, 32], "not a move of this piece"),  # around the edge
    ):
        with pytest.raises(expected_exception=TransactionFailed, match=message):
            game.move(side=side, path=path)
    with pytest.raises(expected_exception=TransactionFailed, match="not your turn"):
        game.move(side="w", path=[17, 24], player=mallory)
    with pytest.raises(TransactionFailed):
        game.move(side="w", path=[])


def test_time_and_giving_up(game: Game) -> None:
    program = game.program
    with pytest.raises(expected_exception=TransactionFailed, match="there is still time"):
        program.claim(**game.accounts())
    with pytest.raises(expected_exception=TransactionFailed, match="not your game"):
        program.give_up(player=game.chain.wallet(), **game.accounts())
    game.chain.advance(seconds=DAY)
    with pytest.raises(expected_exception=TransactionFailed, match="too late"):
        game.move(side="w", path=[17, 24])
    with pytest.raises(expected_exception=TransactionFailed, match="wrong players"):
        program.claim(**{**game.accounts(), "guest": game.chain.wallet().address})
    before = game.balance("b")
    program.claim(**game.accounts())
    assert game.balance("b") == before + sol(2)


def test_a_loser_cannot_block_the_winner(game: Game) -> None:
    """Not even by giving their own wallet to another program."""
    host = game.players["w"]
    account = game.chain.account(host.address)
    assert account is not None
    game.chain.set_account(address=host.address, account=replace(account, owner=game.program.address))
    game.chain.advance(seconds=DAY)
    before = game.balance("b")
    game.program.claim(**game.accounts())
    assert game.balance("b") == before + sol(2)


def test_before_the_game(chain: LocalChain, game: Game) -> None:
    ann, bob, program = chain.wallet(), chain.wallet(), game.program
    program.create(host=ann, id=7, stake=5)
    waiting = program.Game.address(host=ann, id=7)
    with pytest.raises(expected_exception=TransactionFailed, match="there is no guest yet"):
        program.move(player=ann, game=waiting, host=ann.address, guest=bob.address, path=[17, 24])
    with pytest.raises(expected_exception=TransactionFailed, match="wrong players"):
        program.give_up(player=ann, game=waiting, host=ann.address, guest=bob.address)
    with pytest.raises(expected_exception=TransactionFailed, match="another stake"):
        program.join(guest=bob, game=waiting, stake=4)
    with pytest.raises(expected_exception=TransactionFailed, match="not your game"):
        program.cancel(host=bob, game=waiting)
    program.cancel(host=ann, game=waiting)
    with pytest.raises(expected_exception=TransactionFailed, match="the game has begun"):
        program.cancel(host=game.players["w"], game=game.address)


def test_who_can_join(chain: LocalChain, game: Game) -> None:
    host, guest, program = chain.wallet(), chain.wallet(), game.program
    program.create(host=host, id=7, stake=5)
    waiting: Address = program.Game.address(host=host, id=7)
    with pytest.raises(expected_exception=TransactionFailed, match="play with somebody else"):
        program.join(guest=host, game=waiting, stake=5)
    program.join(guest=guest, game=waiting, stake=5)
    with pytest.raises(expected_exception=TransactionFailed, match="there is a guest already"):
        program.join(guest=chain.wallet(), game=waiting, stake=5)


def test_nobody_wins_against_a_missing_guest(chain: LocalChain, game: Game) -> None:
    host, program = chain.wallet(), game.program
    program.create(host=host, id=7, stake=5)
    waiting: Address = program.Game.address(host=host, id=7)
    with pytest.raises(expected_exception=TransactionFailed, match="there is no guest yet"):
        program.claim(game=waiting, host=host.address, guest=host.address)


def test_wrong_captures(game: Game) -> None:
    """A man on 36 can capture 45. Behind it is another black piece, and next to it a white one."""
    board = ["."] * 64
    for cell, piece in ((36, "w"), (45, "b"), (27, "b"), (43, "w")):
        board[cell] = piece
    game.set_board("".join(board))
    for path, message in (
        ([36, 18], "not a move of this piece"),  # men do not go back, also not to capture
        ([36, 50], "there is nothing to capture"),  # over their own piece
        ([43, 57], "there is nothing to capture"),  # over an empty cell
    ):
        with pytest.raises(expected_exception=TransactionFailed, match=message):
            game.move(side="w", path=path)
    game.move(side="w", path=[36, 54])
