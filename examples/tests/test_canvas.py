"""Tests for canvas.py: a picture in raw bytes, compared with a model."""

import random
from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol


@dataclass
class Wall:
    chain: LocalChain
    program: Program
    owner: Keypair
    canvas: Address
    pixels: Address

    def paint(self, person: Keypair, x: int, y: int, color: int, pays: bool = False) -> int:
        old = self.program.paint(person=person, canvas=self.canvas, pixels=self.pixels, x=x, y=y, color=color, pays=pays).returned
        self.chain.advance(slots=1)
        assert isinstance(old, int)
        return old

    def stamp(self, x: int, y: int, width: int, colors: list[int], owner: Keypair | None = None) -> None:
        self.program.stamp(owner=owner or self.owner, canvas=self.canvas, pixels=self.pixels, x=x, y=y, width=width, colors=colors)
        self.chain.advance(slots=1)

    def picture(self) -> list[list[int]]:
        account = self.chain.account(self.pixels)
        assert account is not None
        halves = [half for both in account.data for half in (both & 15, both >> 4)]
        return [halves[i:i + 256] for i in range(0, len(halves), 256)]


@pytest.fixture
def wall(chain: LocalChain) -> Wall:
    chain.set_time(1_800_000_000)
    program = chain.load(Path(__file__).parents[1] / "canvas.py")
    owner = chain.wallet()
    canvas = program.Canvas.address(title="place")
    pixels = Address.derive(program.address, "pixels", bytes(canvas))
    program.create(owner=owner, canvas=canvas, pixels=pixels, title="place", wait=60, price=sol(0.1))
    sizes = []
    for _ in range(3):
        sizes.append(program.grow(payer=chain.wallet(), canvas=canvas, pixels=pixels).returned)
        chain.advance(slots=1)
    assert sizes == [20_480, 30_720, 32_768]
    with pytest.raises(expected_exception=TransactionFailed, match="full size"):
        program.grow(payer=owner, canvas=canvas, pixels=pixels)
    return Wall(chain=chain, program=program, owner=owner, canvas=canvas, pixels=pixels)


def test_random_pixels(wall: Wall) -> None:
    rng = random.Random(4)
    model = [[0] * 256 for _ in range(256)]
    corners = [(0, 0), (255, 0), (0, 255), (255, 255)]
    people = [wall.chain.wallet() for _ in range(3)]
    for number in range(60):
        x, y = corners[number] if number < 4 else (rng.randrange(256), rng.randrange(4) * 80)
        color = rng.randrange(16)
        assert wall.paint(person=people[number % 3], x=x, y=y, color=color, pays=True) == model[y][x]
        model[y][x] = color
    colors = [rng.choice([*range(16), 255]) for _ in range(21 * 9)]
    wall.stamp(x=100, y=240 - 9, width=21, colors=colors)
    for i, color in enumerate(colors):
        if color != 255:
            model[231 + i // 21][100 + i % 21] = color
    assert wall.picture() == model
    for y in (0, 80, 235, 255):
        for color in (0, 3, 15):
            found = wall.program.count_color(canvas=wall.canvas, pixels=wall.pixels, y=y, color=color).returned
            wall.chain.advance(slots=1)
            assert found == model[y].count(color)


def test_waiting_and_paying(wall: Wall) -> None:
    person = wall.chain.wallet()
    wall.paint(person=person, x=1, y=1, color=5)
    with pytest.raises(expected_exception=TransactionFailed, match="wait a moment"):
        wall.paint(person=person, x=2, y=1, color=5)
    wall.paint(person=person, x=2, y=1, color=5, pays=True)
    wall.paint(person=wall.chain.wallet(), x=3, y=1, color=5)
    wall.chain.advance(seconds=60)
    wall.paint(person=person, x=4, y=1, color=5)
    painter = wall.program.Painter.get(canvas=wall.canvas, person=person)
    assert painter.painted == 3 and wall.program.Canvas.at(wall.canvas).painted == 4
    with pytest.raises(TransactionFailed):  # more than there is
        wall.program.withdraw(owner=wall.owner, canvas=wall.canvas, amount=sol(0.1) + 1)
    wall.program.withdraw(owner=wall.owner, canvas=wall.canvas, amount=sol(0.1))
    with pytest.raises(expected_exception=TransactionFailed, match="not your picture"):
        wall.program.withdraw(owner=person, canvas=wall.canvas, amount=0)


def test_refused(wall: Wall) -> None:
    person = wall.chain.wallet()
    with pytest.raises(expected_exception=TransactionFailed, match="16 colors"):
        wall.paint(person=person, x=0, y=0, color=16)
    with pytest.raises(expected_exception=TransactionFailed, match="not your picture"):
        wall.stamp(x=0, y=0, width=1, colors=[1], owner=person)
    with pytest.raises(expected_exception=TransactionFailed, match="same length"):
        wall.stamp(x=0, y=0, width=2, colors=[1, 2, 3])
    with pytest.raises(TransactionFailed):  # over the edge
        wall.stamp(x=255, y=0, width=2, colors=[1, 2])
    other = wall.program.Canvas.address(title="other")
    wall.program.create(owner=person, canvas=other, pixels=Address.derive(wall.program.address, "pixels", bytes(other)),
                        title="other", wait=0, price=0)
    with pytest.raises(expected_exception=TransactionFailed, match="not your picture"):
        wall.program.stamp(owner=person, canvas=other, pixels=wall.pixels, x=0, y=0, width=1, colors=[1])
    wall.program.freeze(owner=wall.owner, canvas=wall.canvas)
    with pytest.raises(expected_exception=TransactionFailed, match="finished"):
        wall.paint(person=person, x=0, y=0, color=1)


def test_two_pictures(wall: Wall) -> None:
    """Nobody can paint on a picture with the rules of another one."""
    program, mallory = wall.program, wall.chain.wallet()
    canvas = program.Canvas.address(title="free")
    pixels = Address.derive(program.address, "pixels", bytes(canvas))
    program.create(owner=mallory, canvas=canvas, pixels=pixels, title="free", wait=1, price=0)
    own = Wall(chain=wall.chain, program=program, owner=mallory, canvas=canvas, pixels=pixels)
    mixed = Wall(chain=wall.chain, program=program, owner=mallory, canvas=canvas, pixels=wall.pixels)
    with pytest.raises(expected_exception=TransactionFailed, match="another picture"):
        mixed.paint(person=mallory, x=0, y=0, color=1)
    with pytest.raises(expected_exception=TransactionFailed, match="another picture"):
        program.grow(payer=mallory, canvas=canvas, pixels=wall.pixels)
    with pytest.raises(expected_exception=TransactionFailed, match="here everybody has to wait"):
        own.paint(person=mallory, x=0, y=0, color=1, pays=True)
    program.freeze(owner=mallory, canvas=canvas)
    with pytest.raises(expected_exception=TransactionFailed, match="this picture is finished"):
        own.paint(person=mallory, x=0, y=0, color=1)


def test_wrong_canvases(wall: Wall) -> None:
    for title, wait in (("", 0), ("new", -1)):
        canvas = wall.program.Canvas.address(title=title)
        pixels = Address.derive(wall.program.address, "pixels", bytes(canvas))
        with pytest.raises(expected_exception=TransactionFailed, match="a title, and a time to wait"):
            wall.program.create(owner=wall.owner, canvas=canvas, pixels=pixels, title=title, wait=wait, price=0)


def test_refused_stamps(wall: Wall) -> None:
    for color in (16, 254):
        with pytest.raises(expected_exception=TransactionFailed, match="there are 16 colors"):
            wall.stamp(x=0, y=0, width=2, colors=[15, color])
    wall.stamp(x=0, y=0, width=2, colors=[15, 255])
    wall.program.freeze(owner=wall.owner, canvas=wall.canvas)
    with pytest.raises(expected_exception=TransactionFailed, match="this picture is finished"):
        wall.stamp(x=0, y=0, width=1, colors=[1])
    assert wall.picture()[0][:2] == [15, 0]
