"""Tests for robots.py: random programs run in the same way in a second
interpreter, written in plain Python."""

import random
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol

WAIT, PUSH, ADD, SUBTRACT, SWAP, COPY, JUMP, JUMP_IF, MY_PLACE, ENEMY_PLACE, ENERGY, MOVE, SHOOT, REST = range(14)
# Uses most commands: calculates with both places, rests, walks and shoots.
HUNTER = bytes([ENEMY_PLACE, SWAP, MY_PLACE, SWAP, ADD, REST, PUSH, 3, MOVE, PUSH, 0, MOVE, SHOOT])
GUARD = bytes([SHOOT, REST, REST])
SLEEPER = bytes([WAIT])


@dataclass
class Model:
    """A robot in plain Python."""

    code: bytes
    x: int
    y: int
    health: int = 10
    energy: int = 10
    place: int = 0
    stack: list[int] = field(default_factory=list)

    def pop(self) -> int:
        return self.stack.pop() if self.stack else 0

    def push(self, *values: int) -> None:
        for value in values:
            self.stack = [*self.stack, max(-1000, min(1000, value))][-8:]

    def next_byte(self) -> int:
        byte = self.code[self.place]
        self.place = (self.place + 1) % len(self.code)
        return byte

    def step(self, enemy: "Model") -> None:
        command = self.next_byte()
        if command == PUSH:
            self.push(self.next_byte())
        elif command == ADD:
            self.push(self.pop() + self.pop())
        elif command == SUBTRACT:
            last = self.pop()
            self.push(self.pop() - last)
        elif command == SWAP:
            last, before = self.pop(), self.pop()
            self.push(last, before)
        elif command == COPY:
            last = self.pop()
            self.push(last, last)
        elif command == JUMP:
            self.place = self.next_byte() % len(self.code)
        elif command == JUMP_IF:
            target = self.next_byte() % len(self.code)
            self.place = target if self.pop() > 0 else self.place
        elif command == MY_PLACE:
            self.push(self.x, self.y)
        elif command == ENEMY_PLACE:
            self.push(enemy.x, enemy.y)
        elif command == ENERGY:
            self.push(self.energy)
        elif command == MOVE:
            direction = self.pop() % 4
            if self.energy >= 1:
                self.energy -= 1
                right, down = [(0, -1), (1, 0), (0, 1), (-1, 0)][direction]
                self.x, self.y = max(0, min(15, self.x + right)), max(0, min(15, self.y + down))
        elif command == SHOOT and self.energy >= 3:
            self.energy -= 3
            if abs(self.x - enemy.x) + abs(self.y - enemy.y) <= 5:
                enemy.health -= 2
        elif command == REST:
            self.energy = min(self.energy + 2, 20)


@dataclass
class Arena:
    chain: LocalChain
    program: Program
    first: Keypair
    second: Keypair
    id: int = 0

    @property
    def fight(self) -> Address:
        address: Address = self.program.Fight.address(first=self.first, id=self.id)
        return address

    def begin(self, codes: tuple[bytes, bytes]) -> None:
        self.program.challenge(first=self.first, id=self.id, bet=sol(1), code=codes[0])
        self.program.join(second=self.second, fight=self.fight, bet=sol(1), code=codes[1])
        self.chain.advance(slots=1)

    def run(self, first: Address | None = None) -> bool:
        returned = self.program.run(fight=self.fight, first=first or self.first.address, second=self.second.address).returned
        self.chain.advance(slots=1)
        return bool(returned)


@pytest.fixture
def arena(chain: LocalChain) -> Arena:
    return Arena(chain=chain, program=chain.load(Path(__file__).parents[1] / "robots.py"), first=chain.wallet(),
                 second=chain.wallet())


def simulate(arena: Arena, codes: tuple[bytes, bytes]) -> int:
    """Runs a fight with a model next to it. Returns 0 for a draw, else the winner."""
    arena.begin(codes)
    robots = [Model(code=codes[0], x=2, y=2), Model(code=codes[1], x=13, y=13)]
    before = [arena.chain.balance(arena.first), arena.chain.balance(arena.second)]
    steps, is_over = 0, False
    while not is_over:
        while not is_over:
            robots[0].step(robots[1])
            robots[1].step(robots[0])
            steps += 1
            is_over = steps == 400 or min(robot.health for robot in robots) <= 0
            if steps % 40 == 0:
                break
        assert arena.run() == is_over
        if not is_over:
            for found, robot in zip(arena.program.Fight.at(arena.fight).robots, robots):
                assert (found.x, found.y, found.health, found.energy, found.place, found.stack) == (
                    robot.x, robot.y, robot.health, robot.energy, robot.place, robot.stack)
    winner = 0 if robots[0].health == robots[1].health else 1 if robots[0].health > robots[1].health else 2
    gains = [arena.chain.balance(person) - old for person, old in zip((arena.first, arena.second), before)]
    rent = gains[0] - {0: 1, 1: 2, 2: 0}[winner] * sol(1)  # the first player has paid for the account
    assert 0 < rent < sol(0.02) and gains[1] == {0: 1, 1: 0, 2: 2}[winner] * sol(1)
    return winner


def test_known_robots(arena: Arena) -> None:
    results = []
    for codes in ((HUNTER, SLEEPER), (SLEEPER, HUNTER), (SLEEPER, SLEEPER), (GUARD, GUARD)):
        results.append(simulate(arena=arena, codes=codes))
        arena.id += 1
    assert results[2:] == [0, 0]


def test_a_robot_that_walks_and_shoots_wins(arena: Arena) -> None:
    walker = bytes([PUSH, 1, MOVE, PUSH, 2, MOVE, REST, REST, REST, SHOOT])
    assert simulate(arena=arena, codes=(walker, SLEEPER)) == 1


def test_random_programs(arena: Arena) -> None:
    """Any bytes are a program."""
    rng = random.Random(11)
    winners = set()
    for _ in range(12):
        codes = [bytes(rng.choice([rng.randrange(14), rng.choice([MOVE, SHOOT, REST, PUSH]), rng.randrange(256)])
                       for _ in range(rng.randrange(start=1, stop=65))) for _ in range(2)]
        winners.add(simulate(arena=arena, codes=(codes[0], codes[1])))
        arena.id += 1
    assert len(winners) > 1


def test_refused(arena: Arena) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="a program is missing"):
        arena.program.challenge(first=arena.first, id=0, bet=1, code=b"")
    arena.program.challenge(first=arena.first, id=0, bet=5, code=GUARD)
    with pytest.raises(expected_exception=TransactionFailed, match="another bet"):
        arena.program.join(second=arena.second, fight=arena.fight, bet=4, code=GUARD)
    with pytest.raises(expected_exception=TransactionFailed, match="a program is missing"):
        arena.program.join(second=arena.second, fight=arena.fight, bet=5, code=b"")
    with pytest.raises(expected_exception=TransactionFailed, match="wrong players"):
        arena.run()
    with pytest.raises(expected_exception=TransactionFailed, match="not your fight"):
        arena.program.cancel(first=arena.second, fight=arena.fight)
    arena.program.join(second=arena.second, fight=arena.fight, bet=5, code=GUARD)
    with pytest.raises(expected_exception=TransactionFailed, match="two players already"):
        arena.program.join(second=arena.first, fight=arena.fight, bet=5, code=GUARD)
    with pytest.raises(expected_exception=TransactionFailed, match="has begun"):
        arena.program.cancel(first=arena.first, fight=arena.fight)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong players"):
        arena.run(first=arena.second.address)
