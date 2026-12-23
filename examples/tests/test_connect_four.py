"""Tests for connect_four.py, also with random games against a simple model."""

import random
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol

HOUR = 3600


class Match:
    def __init__(self, chain: LocalChain, program: Program, id: int = 1) -> None:
        self.chain, self.program = chain, program
        self.host, self.guest = chain.wallet(), chain.wallet()
        program.create(host=self.host, id=id, stake=sol(1))
        self.address: Address = program.Game.address(host=self.host, id=id)

    def join(self, guest: Keypair | None = None, stake: int = sol(1)) -> None:
        self.program.join(guest=guest or self.guest, game=self.address, stake=stake)

    def move(self, player: Keypair, column: int) -> bool:
        ended = self.program.move(player=player, game=self.address, host=self.host.address, guest=self.guest.address,
                                  column=column).returned
        self.chain.advance(slots=1)
        assert isinstance(ended, bool)
        return ended

    def play(self, columns: str) -> bool:
        """Both in turn; returns True if the last move ended the game."""
        ended = False
        for i, column in enumerate(columns):
            assert not ended, "the game went on after its end"
            ended = self.move(player=[self.host, self.guest][i % 2], column=int(column))
        return ended

    def claim(self) -> None:
        self.program.claim(game=self.address, host=self.host.address, guest=self.guest.address)
        self.chain.advance(slots=1)

    def won(self) -> tuple[int, int]:
        """What host and guest have more or less than before, in SOL."""
        before = sol(100)
        host, guest = (round((self.chain.balance(p) - before) / sol(1)) for p in (self.host, self.guest))
        return host, guest


@pytest.fixture
def program(chain: LocalChain) -> Program:
    chain.set_time(1_800_000_000)
    return chain.load(Path(__file__).parents[1] / "connect_four.py")


@pytest.mark.parametrize(argnames="columns, won", argvalues=[
    ("0101010", (1, -1)),  # a column
    ("0011223", (1, -1)),  # a row
    ("01122323363", (1, -1)),  # rising
    ("65544343303", (1, -1)),  # falling
    ("60112233", None),  # three of the guest, but the host blocks later
    ("6050401", None),
    ("30102", None),
    ("10201020", (-1, 1)),  # the guest's column
])
def test_four_in_a_row(chain: LocalChain, program: Program, columns: str, won: tuple[int, int] | None) -> None:
    match = Match(chain=chain, program=program)
    match.join()
    assert match.play(columns) == (won is not None)
    if won is not None:
        assert match.won() == won
        assert chain.account(match.address) is None


def test_wrong_moves(chain: LocalChain, program: Program) -> None:
    match = Match(chain=chain, program=program)
    with pytest.raises(expected_exception=TransactionFailed, match="there is no guest yet"):
        match.move(player=match.host, column=0)
    match.join()
    with pytest.raises(expected_exception=TransactionFailed, match="not your turn"):
        match.move(player=match.guest, column=0)
    with pytest.raises(expected_exception=TransactionFailed, match="there are seven columns"):
        match.move(player=match.host, column=7)
    match.play("000000")
    with pytest.raises(expected_exception=TransactionFailed, match="this column is full"):
        match.move(player=match.host, column=0)
    mallory = chain.wallet()
    with pytest.raises(expected_exception=TransactionFailed, match="wrong players"):
        program.move(player=match.host, game=match.address, host=mallory.address, guest=match.guest.address, column=1)


def test_guests(chain: LocalChain, program: Program) -> None:
    match = Match(chain=chain, program=program)
    with pytest.raises(expected_exception=TransactionFailed, match="play with somebody else"):
        match.join(match.host)
    with pytest.raises(expected_exception=TransactionFailed, match="another stake"):
        match.join(stake=sol(2))
    match.join()
    with pytest.raises(expected_exception=TransactionFailed, match="there is a guest already"):
        match.join(chain.wallet())
    with pytest.raises(expected_exception=TransactionFailed, match="the game has begun"):
        program.cancel(host=match.host, game=match.address)


def test_time(chain: LocalChain, program: Program) -> None:
    match = Match(chain=chain, program=program)
    match.join()
    chain.advance(seconds=23 * HOUR)
    match.play("3")
    chain.advance(seconds=23 * HOUR)
    with pytest.raises(expected_exception=TransactionFailed, match="there is still time"):
        match.claim()
    chain.advance(seconds=HOUR)
    with pytest.raises(expected_exception=TransactionFailed, match="too late"):
        match.move(player=match.guest, column=3)
    match.claim()
    assert match.won() == (1, -1)


def test_cancel(chain: LocalChain, program: Program) -> None:
    match = Match(chain=chain, program=program)
    with pytest.raises(expected_exception=TransactionFailed, match="not your game"):
        program.cancel(host=match.guest, game=match.address)
    program.cancel(host=match.host, game=match.address)
    assert match.won() == (0, 0)


def has_four(cells: dict[tuple[int, int], int], player: int) -> bool:
    return any(all(cells.get((x + i * dx, y + i * dy)) == player for i in range(4))
               for x in range(7) for y in range(6) for dx, dy in [(1, 0), (0, 1), (1, 1), (1, -1)])


@pytest.mark.parametrize(argnames="seed", argvalues=range(8))
def test_random_games(chain: LocalChain, program: Program, seed: int) -> None:
    rng = random.Random(seed)
    for number in range(4):
        match = Match(chain=chain, program=program, id=number)
        match.join()
        cells: dict[tuple[int, int], int] = {}
        for turn in range(42):
            column = rng.choice([x for x in range(7) if (x, 5) not in cells])
            row = next(y for y in range(6) if (column, y) not in cells)
            cells[column, row] = turn % 2
            ended = match.move(player=[match.host, match.guest][turn % 2], column=column)
            is_won = has_four(cells=cells, player=turn % 2)
            assert ended == (is_won or turn == 41), f"seed {seed}, game {number}, move {turn}"
            if ended:
                assert match.won() == ((0, 0) if not is_won else (1, -1) if turn % 2 == 0 else (-1, 1))
                break


def test_a_draw(chain: LocalChain, program: Program) -> None:
    match = Match(chain=chain, program=program)
    match.join()
    cells: dict[tuple[int, int], int] = {}
    moves: list[int] = []

    def fill() -> bool:
        """Finds a game without four in a row."""
        turn = len(moves)
        if turn == 42:
            return True
        for column in (0, 1, 2, 3, 4, 5, 6):
            row = next((y for y in range(6) if (column, y) not in cells), None)
            if row is None:
                continue
            cells[column, row] = turn % 2
            moves.append(column)
            if not has_four(cells=cells, player=turn % 2) and fill():
                return True
            moves.pop()
            del cells[column, row]
        return False

    assert fill()
    assert match.play("".join(map(str, moves)))
    assert match.won() == (0, 0)
