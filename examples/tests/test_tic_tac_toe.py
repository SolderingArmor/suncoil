"""Tests for tic_tac_toe.py: every way a game can end, and who gets the money."""

import random
from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol

LINES = [{0, 1, 2}, {3, 4, 5}, {6, 7, 8}, {0, 3, 6}, {1, 4, 7}, {2, 5, 8}, {0, 4, 8}, {2, 4, 6}]
STAKE = sol(1)


@dataclass
class Table:
    chain: LocalChain
    program: Program
    host: Keypair
    guest: Keypair
    game: Address

    def play(self, *positions: int) -> None:
        for position in positions:
            moves = self.program.Game.at(self.game).moves
            self.program.play(player=self.guest if moves % 2 else self.host, game=self.game, position=position)
            self.chain.advance(slots=1)

    def pay_out(self) -> tuple[int, int]:
        """What the host and the guest get, without the rent."""
        before = self.chain.balance(self.host.address), self.chain.balance(self.guest.address)
        rent = self.chain.balance(self.game) - 2 * STAKE
        self.program.pay_out(game=self.game, host=self.host.address, guest=self.guest.address)
        assert self.chain.balance(self.game) == 0
        host, guest = self.chain.balance(self.host.address), self.chain.balance(self.guest.address)
        return host - before[0] - rent, guest - before[1]


@pytest.fixture
def table(chain: LocalChain) -> Table:
    chain.set_time(1_800_000_000)
    program = chain.load(Path(__file__).parents[1] / "tic_tac_toe.py")
    return new_table(chain=chain, program=program, number=1)


def new_table(chain: LocalChain, program: Program, number: int) -> Table:
    host, guest = chain.wallet(), chain.wallet()
    program.open_game(host=host, id=number, stake=STAKE)
    game = program.Game.address(host=host, id=number)
    program.join(guest=guest, game=game)
    return Table(chain=chain, program=program, host=host, guest=guest, game=game)


def test_the_host_wins(table: Table) -> None:
    table.play(0, 3, 1, 4)
    with pytest.raises(expected_exception=TransactionFailed, match="the game is not over"):
        table.pay_out()
    table.play(2)
    with pytest.raises(expected_exception=TransactionFailed, match="not running"):
        table.play(5)
    assert table.pay_out() == (2 * STAKE, 0)
    with pytest.raises(TransactionFailed):  # the account is closed
        table.program.pay_out(game=table.game, host=table.host.address, guest=table.guest.address)


def test_random_games(chain: LocalChain, table: Table) -> None:
    rng = random.Random(3)
    for number in range(2, 22):
        game = new_table(chain=chain, program=table.program, number=number)
        free, marks = list(range(9)), (set[int](), set[int]())
        expected = (STAKE, STAKE)
        for move in range(9):
            position = free.pop(rng.randrange(len(free)))
            marks[move % 2].add(position)
            game.play(position)
            if any(line <= marks[move % 2] for line in LINES):
                expected = (0, 2 * STAKE) if move % 2 else (2 * STAKE, 0)
                break
        assert game.pay_out() == expected


def test_no_cheating(chain: LocalChain, table: Table) -> None:
    program, game = table.program, table.game
    with pytest.raises(expected_exception=TransactionFailed, match="not your turn"):
        program.play(player=table.guest, game=game, position=0)
    with pytest.raises(expected_exception=TransactionFailed, match="9 fields"):
        table.play(9)
    table.play(4)
    with pytest.raises(expected_exception=TransactionFailed, match="taken"):
        table.play(4)
    with pytest.raises(expected_exception=TransactionFailed, match="somebody is playing"):
        program.join(guest=chain.wallet(), game=game)
    with pytest.raises(expected_exception=TransactionFailed, match="the game has begun"):
        program.cancel(host=table.host, game=game)
    table.play(0, 5, 1, 3)
    mallory = chain.wallet()
    with pytest.raises(expected_exception=TransactionFailed, match="wrong players"):
        program.pay_out(game=game, host=mallory.address, guest=table.guest.address)


def test_who_does_not_move_loses(table: Table) -> None:
    table.play(0)
    with pytest.raises(expected_exception=TransactionFailed, match="there is still time"):
        table.program.call_time(game=table.game)
    table.chain.advance(seconds=3601)
    with pytest.raises(expected_exception=TransactionFailed, match="too late"):
        table.play(1)
    table.program.call_time(game=table.game)
    assert table.pay_out() == (2 * STAKE, 0)


def test_nobody_joins(chain: LocalChain, table: Table) -> None:
    host = chain.wallet()
    table.program.open_game(host=host, id=1, stake=STAKE)
    game = table.program.Game.address(host=host, id=1)
    with pytest.raises(expected_exception=TransactionFailed, match="somebody else"):
        table.program.join(guest=host, game=game)
    with pytest.raises(expected_exception=TransactionFailed, match="not your game"):
        table.program.cancel(host=table.guest, game=game)
    table.program.cancel(host=host, game=game)
    assert chain.balance(game) == 0


def test_time_counts_only_during_a_game(chain: LocalChain, table: Table) -> None:
    host = chain.wallet()
    table.program.open_game(host=host, id=1, stake=STAKE)
    with pytest.raises(expected_exception=TransactionFailed, match="this game is not running"):  # nobody has joined
        table.program.call_time(game=table.program.Game.address(host=host, id=1))
    table.play(0, 3, 1, 4, 2)
    chain.advance(seconds=3601)
    with pytest.raises(expected_exception=TransactionFailed, match="this game is not running"):  # the winner would lose
        table.program.call_time(game=table.game)
    assert table.pay_out() == (2 * STAKE, 0)
