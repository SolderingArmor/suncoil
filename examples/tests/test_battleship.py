"""Tests for battleship.py: whole random games, wrong answers and fleets."""

import hashlib
import random
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol

DAY = 24 * 3600
LENGTHS = [4, 3, 2, 2]
Ship = dict[str, int | bool]
FLEET: list[Ship] = [{"row": i * 2, "column": 0, "is_vertical": False} for i in range(4)]


def digest(*parts: bytes) -> bytes:
    return hashlib.sha256(b"".join(parts)).digest()


def cells_of(ship: Ship, length: int) -> list[int]:
    step = 8 if ship["is_vertical"] else 1
    return [ship["row"] * 8 + ship["column"] + i * step for i in range(length)]


class Player:
    def __init__(self, wallet: Keypair, ships: list[Ship], seed: bytes) -> None:
        self.wallet, self.ships, self.seed = wallet, ships, seed
        self.cells = {cell for ship, length in zip(ships, LENGTHS) for cell in cells_of(ship=ship, length=length)}
        self.levels = [[digest(b"\x00", bytes([cell, cell in self.cells]), self.secret(cell)) for cell in range(64)]]
        while len(self.levels[-1]) > 1:
            nodes = self.levels[-1]
            self.levels.append([digest(b"\x01", nodes[i], nodes[i + 1]) for i in range(0, len(nodes), 2)])
        self.sea = self.levels[-1][0]

    def secret(self, cell: int) -> bytes:
        return digest(self.seed, bytes([cell]))

    def proof(self, cell: int) -> list[bytes]:
        return [self.levels[level][cell >> level ^ 1] for level in range(6)]


class Game:
    def __init__(self, chain: LocalChain, program: Program, *fleets: list[Ship]) -> None:
        self.chain, self.program = chain, program
        fleets = fleets or (FLEET, FLEET)
        self.players = [Player(wallet=chain.wallet(), ships=ships, seed=bytes([i]) * 32) for i,
                        ships in enumerate(fleets)]
        host, guest = self.players
        program.create(host=host.wallet, id=1, stake=sol(1), sea=host.sea)
        self.address: Address = program.Game.address(id=1)
        program.join(guest=guest.wallet, game=self.address, stake=sol(1), sea=guest.sea)

    def shoot(self, number: int, cell: int) -> None:
        self.program.shoot(player=self.players[number].wallet, game=self.address, cell=cell)
        self.chain.advance(slots=1)

    def answer(self, number: int, cell: int, is_hit: bool | None = None, proof: list[bytes] | None = None) -> None:
        player = self.players[number]
        self.program.answer(player=player.wallet, game=self.address, is_hit=cell in player.cells if is_hit is None else is_hit,
                            secret=player.secret(cell), proof=proof or player.proof(cell))
        self.chain.advance(slots=1)

    def round(self, number: int, cell: int) -> None:
        self.shoot(number=number, cell=cell)
        self.answer(number=1 - number, cell=cell)

    def win(self) -> None:
        """The host hits everything, the guest shoots at the other side."""
        others = iter(range(63, -1, -1))
        for cell in sorted(self.players[1].cells)[:-1]:
            self.round(number=0, cell=cell)
            self.round(number=1, cell=next(others))
        self.round(number=0, cell=max(self.players[1].cells))

    def show(self, winner: int = 0, ships: list[Ship] | None = None, seed: bytes | None = None) -> int:
        player = self.players[winner]
        receipt = self.program.show(game=self.address, host=self.players[0].wallet.address, winner=player.wallet.address,
                                 ships=ships or player.ships, seed=seed or player.seed)
        return int(receipt.units)

    def claim(self, winner: int) -> None:
        self.program.claim(game=self.address, host=self.players[0].wallet.address,
                           winner=self.players[winner].wallet.address)


@pytest.fixture
def program(chain: LocalChain) -> Program:
    chain.set_time(1_800_000_000)
    return chain.load(Path(__file__).parents[1] / "battleship.py")


def test_a_game(chain: LocalChain, program: Program) -> None:
    game = Game(chain=chain, program=program)
    game.win()
    with pytest.raises(expected_exception=TransactionFailed, match="not now"):
        game.shoot(number=1, cell=0)
    before = chain.balance(game.players[0].wallet)
    assert game.show() < 200_000
    assert chain.balance(game.players[0].wallet) > before + sol(2)


def test_lies(chain: LocalChain, program: Program) -> None:
    game = Game(chain=chain, program=program)
    guest = game.players[1]
    game.shoot(number=0, cell=0)
    for is_hit, proof in ((False, None), (True, guest.proof(1)), (True, guest.proof(0)[::-1])):
        with pytest.raises(expected_exception=TransactionFailed, match="wrong answer"):
            game.answer(number=1, cell=0, is_hit=is_hit, proof=proof)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong answer"):
        game.answer(number=1, cell=63)  # the right answer for another cell
    with pytest.raises(expected_exception=TransactionFailed, match="the other player answers"):
        game.answer(number=0, cell=0)
    game.answer(number=1, cell=0)
    with pytest.raises(expected_exception=TransactionFailed, match="there was no shot"):
        game.answer(number=1, cell=0)


def test_shots(chain: LocalChain, program: Program) -> None:
    game = Game(chain=chain, program=program)
    with pytest.raises(expected_exception=TransactionFailed, match="not your turn"):
        game.shoot(number=1, cell=0)
    with pytest.raises(expected_exception=TransactionFailed, match="outside the sea"):
        game.shoot(number=0, cell=64)
    game.shoot(number=0, cell=63)
    with pytest.raises(expected_exception=TransactionFailed, match="not your turn"):
        game.shoot(number=0, cell=1)
    game.answer(number=1, cell=63)
    game.round(number=1, cell=63)
    with pytest.raises(expected_exception=TransactionFailed, match="you shot there before"):
        game.shoot(number=0, cell=63)


def test_a_winner_without_ships(chain: LocalChain, program: Program) -> None:
    """Who hides an empty sea is never hit, but gets nothing."""
    game = Game(chain, program, [], FLEET)
    game.win()
    with pytest.raises(expected_exception=TransactionFailed, match="this is not what you hid"):
        game.show(ships=FLEET)
    with pytest.raises(expected_exception=TransactionFailed, match="there is still time"):
        game.claim(1)
    chain.advance(seconds=DAY)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong players"):
        game.claim(0)
    before = chain.balance(game.players[1].wallet)
    game.claim(1)
    assert chain.balance(game.players[1].wallet) == before + sol(2)


def test_wrong_fleets(chain: LocalChain, program: Program) -> None:
    same: list[Ship] = [{"row": 0, "column": 0, "is_vertical": False}] * 4
    game = Game(chain, program, same, FLEET)
    game.win()
    with pytest.raises(expected_exception=TransactionFailed, match="two ships are in the same place"):
        game.show()
    for wrong in ({"row": 0, "column": 5, "is_vertical": False}, {"row": 5, "column": 0, "is_vertical": True},
                  {"row": 8, "column": 0, "is_vertical": False}, {"row": 255, "column": 255, "is_vertical": True}):
        with pytest.raises(expected_exception=TransactionFailed, match="a ship leaves the sea"):
            game.show(ships=[wrong, *FLEET[1:]])


def test_who_is_late(chain: LocalChain, program: Program) -> None:
    game = Game(chain=chain, program=program)
    game.shoot(number=0, cell=5)
    chain.advance(seconds=DAY)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong players"):
        game.claim(1)
    game.claim(0)  # the guest has not answered


def test_joining(chain: LocalChain, program: Program) -> None:
    ann, bob = chain.wallet(), chain.wallet()
    host = Player(wallet=ann, ships=FLEET, seed=b"a" * 32)
    program.create(host=ann, id=2, stake=sol(1), sea=host.sea)
    game = program.Game.address(id=2)
    with pytest.raises(expected_exception=TransactionFailed, match="another stake"):
        program.join(guest=bob, game=game, stake=1, sea=b"b" * 32)
    with pytest.raises(expected_exception=TransactionFailed, match="play with somebody else"):
        program.join(guest=bob, game=game, stake=sol(1), sea=host.sea)
    with pytest.raises(expected_exception=TransactionFailed, match="not now"):
        program.shoot(player=ann, game=game, cell=1)
    with pytest.raises(expected_exception=TransactionFailed, match="the game has not begun"):
        program.claim(game=game, host=ann.address, winner=ann.address)
    with pytest.raises(expected_exception=TransactionFailed, match="not your game"):
        program.cancel(host=bob, game=game)
    program.cancel(host=ann, game=game)
    assert chain.account(game) is None


def random_fleet(rng: random.Random) -> list[Ship]:
    while True:
        ships: list[Ship] = []
        for length in LENGTHS:
            is_vertical = rng.random() < 0.5
            along, across = rng.randrange(9 - length), rng.randrange(8)
            ships.append({"row": along if is_vertical else across, "column": across if is_vertical else along,
                          "is_vertical": is_vertical})
        if len({cell for ship,
                length in zip(ships, LENGTHS) for cell in cells_of(ship=ship, length=length)}) == sum(LENGTHS):
            return ships


@pytest.mark.parametrize(argnames="seed", argvalues=range(5))
def test_random_games(chain: LocalChain, program: Program, seed: int) -> None:
    rng = random.Random(seed)
    game = Game(chain, program, random_fleet(rng), random_fleet(rng))
    left = [rng.sample(population=range(64), k=64) for _ in range(2)]
    hits = [0, 0]
    turn = 0
    while max(hits) < sum(LENGTHS):
        cell = left[turn].pop()
        hits[turn] += cell in game.players[1 - turn].cells
        game.round(number=turn, cell=cell)
        turn = 1 - turn
    winner = hits.index(sum(LENGTHS))
    state = program.Game.at(game.address)
    assert [player.hits for player in state.players] == hits
    game.show(winner)
    assert chain.account(game.address) is None


def test_a_third_player(chain: LocalChain, program: Program) -> None:
    game = Game(chain=chain, program=program)
    with pytest.raises(expected_exception=TransactionFailed, match="there are two players already"):
        program.join(guest=chain.wallet(), game=game.address, stake=sol(1), sea=b"c" * 32)
