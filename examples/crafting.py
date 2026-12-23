"""A game where heroes find things, make better ones and trade. Heroes and
chests both hold items, so they inherit that from one class."""

from enum import Enum
from typing import Annotated

from suncoil import (
    Address, Init, Max, Mut, Payer, Seed, Signer, account, address_of, i64, instruction, now, require, u8, u32, u64,
)

REST: i64 = 60  # seconds between two walks


class Item(Enum):
    WOOD = 1
    STONE = 2
    IRON = 3
    AXE = 10
    SWORD = 11

    @property
    def is_tool(self) -> bool:
        return self.value >= 10

    def cost(self) -> "Items":
        """What a hero needs to make it."""
        match self:
            case Item.AXE:
                return {Item.WOOD: 3, Item.STONE: 2}
            case Item.SWORD:
                return {Item.WOOD: 1, Item.IRON: 4}
            case _:
                return {}


Items = Annotated[dict[Item, u32], Max(5)]


class NotEnough(Exception):
    pass


@account
class Holder:
    """Something that holds items."""

    owner: Address
    items: Items

    def check_owner(self, signer: Signer) -> None:
        require(condition=self.owner == signer.key, message="not yours")

    def put(self, items: Items) -> None:
        for item, count in items.items():
            self.items[item] = self.items.get(item, 0) + count

    def take(self, items: Items) -> None:
        for item, count in items.items():
            have = self.items.get(item, 0)
            if have < count:
                print(f"{count - have} more needed of item {item.value}")
                raise NotEnough("not enough items")
            if have == count:
                self.items.pop(item, None)
            else:
                self.items[item] = have - count


@account
class Hero(Holder):
    walked_at: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("hero", self.owner)

    @property
    def strength(self) -> u32:
        """Every kind of tool helps once."""
        return 1 + 2 * u32(sum(item.is_tool for item in self.items))


@account
class Chest(Holder):
    """Friends of the owner may use it."""

    number: u8
    friends: Annotated[set[Address], Max(5)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("chest", self.owner, self.number)

    def check_owner(self, signer: Signer) -> None:
        require(condition=signer.key in self.friends | {self.owner}, message="not a friend of the owner")


@instruction
def create_hero(owner: Payer, hero: Init[Hero]) -> None:
    hero.owner = owner.key


@instruction
def create_chest(owner: Payer, chest: Init[Chest], number: u8, friends: Annotated[set[Address], Max(5)]) -> None:
    chest.owner = owner.key
    chest.number = number
    chest.friends = friends


@instruction
def walk(owner: Signer, hero: Mut[Hero]) -> Item:
    """Finds something. The time decides, so players can choose what they
    find; a real game needs better chance, see lottery.py."""
    hero.check_owner(owner)
    require(condition=now() >= hero.walked_at + REST, message="your hero needs a rest")
    hero.walked_at = now()
    found = [Item.WOOD, Item.WOOD, Item.STONE, Item.IRON][u64(now() // REST) % 4]
    hero.put({found: hero.strength})
    return found


@instruction
def craft(owner: Signer, hero: Mut[Hero], item: Item) -> u32:
    """Returns the new strength."""
    hero.check_owner(owner)
    require(condition=item.is_tool, message="this cannot be made")
    hero.take(item.cost())
    hero.put({item: 1})
    return hero.strength


@instruction
def store(user: Signer, hero: Mut[Hero], chest: Mut[Chest], items: Items) -> None:
    hero.check_owner(user)
    chest.check_owner(user)
    hero.take(items)
    chest.put(items)


@instruction
def fetch(user: Signer, hero: Mut[Hero], chest: Mut[Chest], items: Items) -> None:
    hero.check_owner(user)
    chest.check_owner(user)
    chest.take(items)
    hero.put(items)


@instruction
def trade(first: Signer, second: Signer, mine: Mut[Hero], theirs: Mut[Hero], give: Items, get: Items) -> None:
    """Both sign the same trade."""
    mine.check_owner(first)
    theirs.check_owner(second)
    require(condition=address_of(mine) != address_of(theirs), message="trade with somebody else")
    mine.take(give)
    theirs.take(get)
    mine.put(get)
    theirs.put(give)
