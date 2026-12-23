"""Tests for sudoku.py: hidden solutions, copied ones, and wrong grids."""

import hashlib
import random
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol

NOW = 1_800_000_000
Grid = list[list[int]]


def solution_of(seed: int) -> Grid:
    """A random solved sudoku."""
    rng = random.Random(seed)
    bands = [rng.sample(population=range(3), k=3) for _ in range(3)]
    order = [band * 3 + row for band, rows in zip(rng.sample(population=range(3), k=3), bands) for row in rows]
    digits = rng.sample(population=range(1, 10), k=9)
    return [[digits[(row * 3 + row // 3 + column) % 9] for column in range(9)] for row in order]


def puzzle_of(solution: Grid, seed: int, empty: int = 50) -> Grid:
    cells = set(random.Random(seed).sample(population=range(81), k=empty))
    return [[0 if row * 9 + column in cells else solution[row][column] for column in range(9)] for row in range(9)]


class Game:
    def __init__(self, chain: LocalChain, program: Program) -> None:
        self.chain, self.program, self.author = chain, program, chain.wallet()
        self.solution = solution_of(1)
        self.puzzle = self.create(puzzle_of(solution=self.solution, seed=2))

    def create(self, grid: Grid, id: int = 1, prize: int = sol(2)) -> Address:
        self.program.create(author=self.author, id=id, prize=prize, ends_at=self.chain.time + 1000, grid=grid)
        address: Address = self.program.Puzzle.address(author=self.author, id=id)
        return address

    def hide(self, solver: Keypair, grid: Grid, salt: bytes = b"s" * 32, name: Keypair | None = None) -> None:
        digits = bytes(digit for row in grid for digit in row)
        hidden = hashlib.sha256(bytes(self.puzzle) + bytes((name or solver).address) + digits + salt).digest()
        self.program.hide(solver=solver, puzzle=self.puzzle, hash=hidden)

    def show(self, solver: Keypair, grid: Grid, salt: bytes = b"s" * 32) -> int:
        claim = self.program.Claim.address(puzzle=self.puzzle, solver=solver)
        receipt = self.program.show(solver=solver, puzzle=self.puzzle, claim=claim, grid=grid, salt=salt)
        return int(receipt.units)


@pytest.fixture
def game(chain: LocalChain) -> Game:
    chain.set_time(NOW)
    return Game(chain=chain, program=chain.load(Path(__file__).parents[1] / "sudoku.py"))


def test_first_solution_wins(game: Game) -> None:
    ann = game.chain.wallet()
    before = game.chain.balance(ann)
    game.hide(solver=ann, grid=game.solution)
    with pytest.raises(expected_exception=TransactionFailed, match="wait for the next block"):
        game.show(solver=ann, grid=game.solution)
    game.chain.advance(slots=1)
    assert game.show(solver=ann, grid=game.solution) < 200_000
    assert game.chain.balance(ann) == before + sol(2), "with the rent of the claim"
    assert game.program.Puzzle.at(game.puzzle).solver == ann.address
    game.program.close(author=game.author.address, puzzle=game.puzzle)
    assert game.chain.account(game.puzzle) is None


def test_a_copied_solution_is_too_late(game: Game) -> None:
    ann, mallory = game.chain.wallet(), game.chain.wallet()
    game.hide(solver=ann, grid=game.solution)
    game.hide(solver=mallory, grid=game.solution, name=ann)  # copies the hash
    game.chain.advance(slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="this is not what you hid"):
        game.show(solver=mallory, grid=game.solution)
    game.hide(solver=mallory, grid=game.solution)  # has seen the transaction of ann
    with pytest.raises(expected_exception=TransactionFailed, match="wait for the next block"):
        game.show(solver=mallory, grid=game.solution)
    game.show(solver=ann, grid=game.solution)
    game.chain.advance(slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="somebody was faster"):
        game.show(solver=mallory, grid=game.solution)
    claim = game.program.Claim.address(puzzle=game.puzzle, solver=mallory)
    with pytest.raises(expected_exception=TransactionFailed, match="not your claim"):
        game.program.give_up(solver=ann, claim=claim)
    game.program.give_up(solver=mallory, claim=claim)


def test_wrong_solutions(game: Game) -> None:
    ann = game.chain.wallet()
    swapped = [row[:] for row in game.solution]
    swapped[0][0], swapped[0][1] = swapped[0][1], swapped[0][0]  # the row is still right
    zeros = [[0] * 9 for _ in range(9)]
    no_boxes = [[(row + column) % 9 + 1 for column in range(9)] for row in range(9)]  # only rows and columns
    for number, wrong in enumerate((solution_of(7), swapped, zeros, no_boxes,
                                    puzzle_of(solution=game.solution, seed=2))):
        game.hide(solver=ann, grid=wrong, salt=bytes([number]) * 32)
        game.chain.advance(slots=1)
        with pytest.raises(expected_exception=TransactionFailed, match="not a solution"):
            game.show(solver=ann, grid=wrong, salt=bytes([number]) * 32)


def test_wrong_puzzles(game: Game) -> None:
    for wrong in ([[1, 1] + [0] * 7] + [[0] * 9 for _ in range(8)], [[1] + [0] * 8] * 2 + [[0] * 9 for _ in range(7)],
                  [[10] + [0] * 8] + [[0] * 9 for _ in range(8)]):
        with pytest.raises(expected_exception=TransactionFailed, match="a digit is there twice, or is none"):
            game.create(grid=wrong, id=2)


def test_closing(game: Game) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="still open"):
        game.program.close(author=game.author.address, puzzle=game.puzzle)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong author"):
        game.program.close(author=game.chain.wallet().address, puzzle=game.puzzle)
    game.chain.advance(seconds=1000)
    before = game.chain.balance(game.author)
    game.program.close(author=game.author.address, puzzle=game.puzzle)
    assert game.chain.balance(game.author) > before + sol(2)


@pytest.mark.parametrize(argnames="seed", argvalues=range(4))
def test_random_grids(game: Game, seed: int) -> None:
    """One changed digit is always found."""
    rng, ann = random.Random(seed), game.chain.wallet()
    game.solution = solution_of(seed + 10)
    game.puzzle = game.create(grid=puzzle_of(solution=game.solution, seed=seed), id=seed + 10)
    for number in range(4):
        wrong = [row[:] for row in game.solution]
        row, column = rng.randrange(9), rng.randrange(9)
        wrong[row][column] = rng.choice([digit for digit in range(256) if digit != wrong[row][column]])
        game.hide(solver=ann, grid=wrong, salt=bytes([number]) * 32)
        game.chain.advance(slots=1)
        with pytest.raises(expected_exception=TransactionFailed, match="not a solution"):
            game.show(solver=ann, grid=wrong, salt=bytes([number]) * 32)
    game.hide(solver=ann, grid=game.solution)
    game.chain.advance(slots=1)
    game.show(solver=ann, grid=game.solution)


def test_a_puzzle_ends_in_the_future(game: Game) -> None:
    grid = puzzle_of(solution=game.solution, seed=2)
    with pytest.raises(expected_exception=TransactionFailed, match="already over"):
        game.program.create(author=game.author, id=2, prize=1, ends_at=NOW, grid=grid)
    game.program.create(author=game.author, id=2, prize=1, ends_at=NOW + 1, grid=grid)


def test_nobody_hides_a_solution_too_late(game: Game) -> None:
    """They would pay the rent of a claim for nothing."""
    ann, bob = game.chain.wallet(), game.chain.wallet()
    game.hide(solver=ann, grid=game.solution)
    game.chain.advance(slots=1)
    game.show(solver=ann, grid=game.solution)
    with pytest.raises(expected_exception=TransactionFailed, match="somebody was faster"):
        game.hide(solver=bob, grid=game.solution)
