"""A prize for whoever solves a sudoku first. A solution that is sent openly
could be copied by somebody faster, so solvers first send only a hash of it,
and show it in a later block."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Exactly, Init, InitIfNeeded, Max, Mut, Payer, Seed, Signer, account, address_of, close_account,
    current_slot, i64, instruction, now, require, sha256, transfer_lamports, u8, u64,
)

Hash = Annotated[bytes, Exactly(32)]
Nine = Annotated[list[u8], Exactly(9)]
Grid = Annotated[list[Nine], Exactly(9)]

DIGITS: Annotated[set[u8], Max(9)] = {1, 2, 3, 4, 5, 6, 7, 8, 9}


@account
class Puzzle:
    author: Address
    id: u64
    prize: u64
    ends_at: i64
    grid: Grid  # 0 is an empty cell
    solver: Address | None

    def seeds(self) -> tuple[Seed, ...]:
        return ("puzzle", self.author, self.id)


@account
class Claim:
    """A hidden solution."""

    puzzle: Address
    solver: Address
    hash: Hash
    slot: u64  # when it was sent

    def seeds(self) -> tuple[Seed, ...]:
        return ("claim", self.puzzle, self.solver)


def groups_of(grid: Grid) -> Annotated[list[Nine], Max(27)]:
    """All rows, columns and boxes."""
    groups: Annotated[list[Nine], Max(27)] = [row[:] for row in grid]
    groups += [[row[i] for row in grid] for i in range(9)]
    groups += [[grid[top + i // 3][left + i % 3] for i in range(9)] for top in (0, 3, 6) for left in (0, 3, 6)]
    return groups


def is_solution(grid: Grid, puzzle: Grid) -> bool:
    if any(set(group) != DIGITS for group in groups_of(grid)):
        return False
    return all(given in (0, digit) for row, start in zip(grid, puzzle) for digit, given in zip(row, start))


@instruction
def create(author: Payer, puzzle: Init[Puzzle], id: u64, prize: u64, ends_at: i64, grid: Grid) -> None:
    require(ends_at > now(), "already over")
    for group in groups_of(grid):
        digits = [digit for digit in group if digit != 0]
        require(len(digits) == len(set(digits)) and max(group) <= 9, "a digit is there twice, or is none")
    puzzle.author = author.key
    puzzle.id = id
    puzzle.prize = prize
    puzzle.ends_at = ends_at
    puzzle.grid = grid
    transfer_lamports(source=author, target=puzzle, amount=prize)


@instruction
def hide(solver: Payer, puzzle: Puzzle, claim: InitIfNeeded[Claim], hash: Hash) -> None:
    """``hash`` is ``sha256(puzzle, solver, all 81 digits, salt)``."""
    require(puzzle.solver is None, "somebody was faster")
    claim.puzzle = address_of(puzzle)
    claim.solver = solver.key
    claim.hash = hash
    claim.slot = current_slot()


@instruction
def show(solver: Mut[Signer], puzzle: Mut[Puzzle], claim: Mut[Claim], grid: Grid, salt: Hash) -> None:
    require(puzzle.solver is None, "somebody was faster")
    require(claim.puzzle == address_of(puzzle) and claim.solver == solver.key, "not your claim")
    require(current_slot() > claim.slot, "wait for the next block")
    digits = b"".join([bytes(row) for row in grid])
    require(sha256(claim.puzzle, solver.key, digits, salt) == claim.hash, "this is not what you hid")
    require(is_solution(grid=grid, puzzle=puzzle.grid), "not a solution")
    puzzle.solver = solver.key
    transfer_lamports(source=puzzle, target=solver, amount=puzzle.prize)
    close_account(account=claim, target=solver)


@instruction
def give_up(solver: Mut[Signer], claim: Mut[Claim]) -> None:
    """Returns the rent of a claim that came too late."""
    require(claim.solver == solver.key, "not your claim")
    close_account(account=claim, target=solver)


@instruction
def close(author: Mut[AnyAccount], puzzle: Mut[Puzzle]) -> None:
    require(puzzle.author == author.key, "wrong author")
    require(puzzle.solver is not None or now() >= puzzle.ends_at, "still open")
    close_account(account=puzzle, target=author)
