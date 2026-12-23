"""Tests for crafting.py."""

from enum import Enum
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed

NOW = 1_800_000_000  # a multiple of four minutes: the first walk finds wood


class Game:
    def __init__(self, chain: LocalChain, program: Program) -> None:
        self.chain, self.program = chain, program

    def player(self, **items: int) -> Keypair:
        player = self.chain.wallet()
        self.program.create_hero(owner=player)
        self.chain.advance(slots=1)
        while any(self.items(player).get(name, 0) < count for name, count in items.items()):
            self.walk(player)
        return player

    def walk(self, player: Keypair) -> str:
        found = self.program.walk(owner=player, hero=self.hero(player)).returned
        self.chain.advance(seconds=60)
        return str(found.name)

    def hero(self, player: Keypair) -> Address:
        address: Address = self.program.Hero.address(owner=player)
        return address

    def items(self, player: Keypair) -> dict[str, int]:
        return named(self.program.Hero.at(self.hero(player))["items"])

    def craft(self, player: Keypair, item: str) -> int:
        strength = self.program.craft(owner=player, hero=self.hero(player), item=item).returned
        self.chain.advance(slots=1)
        assert isinstance(strength, int)
        return strength


def named(items: dict[Enum, int]) -> dict[str, int]:
    return {item.name: count for item, count in items.items()}


@pytest.fixture
def game(chain: LocalChain) -> Game:
    chain.set_time(NOW)
    return Game(chain=chain, program=chain.load(Path(__file__).parents[1] / "crafting.py"))


def test_walks_and_tools(game: Game) -> None:
    ann = game.player()
    assert [game.walk(ann) for _ in range(5)] == ["WOOD", "WOOD", "STONE", "IRON", "WOOD"]
    with pytest.raises(expected_exception=TransactionFailed, match="not enough items") as failure:
        game.craft(player=ann, item="AXE")
    assert any("1 more needed of item 2" in line for line in failure.value.logs)
    for _ in range(3):
        game.walk(ann)
    assert game.craft(player=ann, item="AXE") == 3
    assert game.items(ann) == {"WOOD": 1, "IRON": 2, "AXE": 1}, "the stones are used up"
    assert game.walk(ann) == "WOOD"
    assert game.items(ann)["WOOD"] == 4, "three at once with an axe"
    with pytest.raises(expected_exception=TransactionFailed, match="cannot be made"):
        game.craft(player=ann, item="STONE")


def test_rest(game: Game) -> None:
    ann = game.player()
    game.program.walk(owner=ann, hero=game.hero(ann))
    game.chain.advance(seconds=59)
    with pytest.raises(expected_exception=TransactionFailed, match="needs a rest"):
        game.walk(ann)
    game.chain.advance(seconds=1)
    game.walk(ann)


def test_second_tool_of_a_kind_does_not_help(game: Game) -> None:
    ann = game.player(WOOD=7, STONE=4, IRON=4)
    assert [game.craft(player=ann, item="AXE"), game.craft(player=ann, item="AXE"),
            game.craft(player=ann, item="SWORD")] == [3, 3, 5]


def test_chests(game: Game) -> None:
    ann, bob, mallory = game.player(WOOD=3), game.player(), game.player()
    program = game.program
    program.create_chest(owner=ann, number=1, friends={bob.address})
    chest = program.Chest.address(owner=ann, number=1)
    program.store(user=ann, hero=game.hero(ann), chest=chest, items={"WOOD": 2})
    with pytest.raises(expected_exception=TransactionFailed, match="not a friend"):
        program.fetch(user=mallory, hero=game.hero(mallory), chest=chest, items={"WOOD": 1})
    with pytest.raises(expected_exception=TransactionFailed, match="not yours"):
        program.store(user=bob, hero=game.hero(ann), chest=chest, items={"WOOD": 1})
    with pytest.raises(expected_exception=TransactionFailed, match="not enough items"):
        program.fetch(user=bob, hero=game.hero(bob), chest=chest, items={"WOOD": 3})
    program.fetch(user=bob, hero=game.hero(bob), chest=chest, items={"WOOD": 2})
    assert (game.items(bob), named(program.Chest.at(chest)["items"])) == ({"WOOD": 2}, {})


def test_trades(game: Game) -> None:
    ann, bob = game.player(WOOD=2), game.player(STONE=1)
    before = {name: game.items(ann).get(name, 0) + game.items(bob).get(name, 0) for name in ("WOOD", "STONE", "IRON")}
    program, mine, theirs = game.program, game.hero(ann), game.hero(bob)
    program.trade(first=ann, second=bob, mine=mine, theirs=theirs, give={"WOOD": 2}, get={"STONE": 1})
    after = {name: game.items(ann).get(name, 0) + game.items(bob).get(name, 0) for name in ("WOOD", "STONE", "IRON")}
    assert after == before and game.items(ann)["STONE"] >= 1
    with pytest.raises(expected_exception=TransactionFailed, match="not enough items"):
        program.trade(first=ann, second=bob, mine=mine, theirs=theirs, give={"SWORD": 1}, get={})
    with pytest.raises(expected_exception=TransactionFailed, match="not yours"):
        program.trade(first=ann, second=ann, mine=mine, theirs=theirs, give={}, get={"WOOD": 1})
    with pytest.raises(TransactionFailed):  # the same hero twice would copy items
        program.trade(first=ann, second=ann, mine=mine, theirs=mine, give={"WOOD": 1}, get={})


def test_a_chest_is_not_a_hero(game: Game) -> None:
    """Both have the fields of `Holder`, but not the same type."""
    ann = game.player()
    game.program.create_chest(owner=ann, number=1, friends=set())
    chest = game.program.Chest.address(owner=ann, number=1)
    with pytest.raises(TransactionFailed):
        game.program.walk(owner=ann, hero=chest)
