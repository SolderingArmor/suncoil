"""Battleship for money. Each player hides the sea behind one hash, the root
of a Merkle tree, and proves for every shot whether it hit. The winner shows
the whole fleet, so nobody can play without ships."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Exactly, Init, Max, Mut, Payer, Seed, Signer, account, close_account, i64, instruction, now,
    require, sha256, struct, transfer_lamports, u8, u64,
)

SIZE: u8 = 8  # rows and columns
CELLS: u8 = SIZE * SIZE
FLEET: Annotated[list[u8], Exactly(4)] = [4, 3, 2, 2]  # lengths of the ships
TIME_TO_MOVE: i64 = 24 * 60 * 60

Hash = Annotated[bytes, Exactly(32)]


@struct
class Ship:
    row: u8
    column: u8
    is_vertical: bool

    def cells(self, length: u8) -> Annotated[list[u8], Max(4)]:
        require(condition=self.row < SIZE and self.column < SIZE, message="a ship leaves the sea")
        end = (self.row if self.is_vertical else self.column) + length
        require(condition=end <= SIZE, message="a ship leaves the sea")
        start = self.row * SIZE + self.column
        return [start + i * (SIZE if self.is_vertical else 1) for i in range(length)]


@struct
class Player:
    address: Address
    sea: Hash
    shots: u64 = 0  # one bit for each cell that was shot at
    hits: u8 = 0  # how often this player hit


@account
class Game:
    id: u64
    stake: u64
    players: Annotated[list[Player], Max(2)]
    turn: u8  # who shoots
    target: u8 | None  # a shot that waits for its answer
    moved_at: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("sea", self.id)

    @property
    def winner(self) -> u8 | None:
        """Whoever sank all ships, but has not shown their own yet."""
        for i, player in enumerate(self.players):
            if player.hits == sum(FLEET):
                return u8(i)
        return None

    @property
    def awaited(self) -> u8:
        """Whose move it is."""
        if self.winner is not None:
            return self.winner
        return self.turn if self.target is None else 1 - self.turn


def leaf(cell: u8, is_ship: bool, secret: Hash) -> Hash:
    return sha256(b"\x00", cell, is_ship, secret)


def root_of(ships: u64, seed: Hash) -> Hash:
    """The root for a sea, where bit ``i`` of ``ships`` is cell ``i``."""
    nodes: Annotated[list[Hash], Max(7)] = []  # finished parts of the tree, which saves memory
    for cell in range(CELLS):
        nodes.append(leaf(cell=cell, is_ship=ships >> cell & 1 == 1, secret=sha256(seed, cell)))
        count = cell + 1
        while count % 2 == 0:
            right = nodes.pop()
            nodes[-1] = sha256(b"\x01", nodes[-1], right)
            count //= 2
    return nodes[0]


@instruction
def create(host: Payer, game: Init[Game], id: u64, stake: u64, sea: Hash) -> None:
    game.id = id
    game.stake = stake
    game.players.append(Player(address=host.key, sea=sea))
    transfer_lamports(source=host, target=game, amount=stake)


@instruction
def join(guest: Mut[Signer], game: Mut[Game], stake: u64, sea: Hash) -> None:
    require(condition=len(game.players) == 1, message="there are two players already")
    require(condition=game.stake == stake, message="another stake")
    # Whoever copies a sea could copy its proofs, too.
    require(condition=guest.key != game.players[0].address and sea != game.players[0].sea,
            message="play with somebody else")
    game.players.append(Player(address=guest.key, sea=sea))
    game.moved_at = now()
    transfer_lamports(source=guest, target=game, amount=stake)


@instruction
def shoot(player: Signer, game: Mut[Game], cell: u8) -> None:
    require(condition=len(game.players) == 2 and game.winner is None, message="not now")
    require(condition=game.target is None and game.players[game.turn].address == player.key, message="not your turn")
    require(condition=cell < CELLS, message="outside the sea")
    shooter = game.players[game.turn]
    require(condition=shooter.shots & (1 << cell) == 0, message="you shot there before")
    shooter.shots |= 1 << cell
    game.target = cell
    game.moved_at = now()


@instruction
def answer(player: Signer, game: Mut[Game], is_hit: bool, secret: Hash, proof: Annotated[list[Hash], Exactly(6)]) -> None:
    """``secret`` is ``sha256(seed, cell)``; it says nothing about other cells."""
    cell = game.target
    if cell is None:
        raise ValueError("there was no shot")
    defender = game.players[1 - game.turn]
    require(condition=defender.address == player.key, message="the other player answers")
    node = leaf(cell=cell, is_ship=is_hit, secret=secret)
    for level, other in enumerate(proof):
        is_right = cell >> level & 1 == 1
        left, right = (other, node) if is_right else (node, other)
        node = sha256(b"\x01", left, right)
    require(condition=node == defender.sea, message="wrong answer")
    if is_hit:
        game.players[game.turn].hits += 1
    game.turn = 1 - game.turn
    game.target = None
    game.moved_at = now()


@instruction
def show(
    game: Mut[Game], host: Mut[AnyAccount], winner: Mut[AnyAccount], ships: Annotated[list[Ship], Exactly(4)], seed: Hash,
) -> None:
    """The winner shows a correct fleet and gets the money."""
    number = game.winner
    if number is None:
        raise ValueError("nobody has won yet")
    cells: Annotated[set[u8], Max(11)] = set()
    for ship, length in zip(ships, FLEET):
        cells.update(ship.cells(length))
    require(condition=len(cells) == sum(FLEET), message="two ships are in the same place")
    require(condition=root_of(ships=sum(1 << cell for cell in cells), seed=seed) == game.players[number].sea,
            message="this is not what you hid")
    pay(game=game, host=host, winner=winner, number=number)
    close_account(account=game, target=host)


@instruction
def claim(game: Mut[Game], host: Mut[AnyAccount], winner: Mut[AnyAccount]) -> None:
    """The other player did not move in time. Anybody may call it."""
    require(condition=len(game.players) == 2, message="the game has not begun")
    require(condition=now() >= game.moved_at + TIME_TO_MOVE, message="there is still time")
    pay(game=game, host=host, winner=winner, number=1 - game.awaited)
    close_account(account=game, target=host)


@instruction
def cancel(host: Mut[Signer], game: Mut[Game]) -> None:
    require(condition=len(game.players) == 1 and game.players[0].address == host.key,
            message="not your game, or it has begun")
    close_account(account=game, target=host)


def pay(game: Mut[Game], host: Mut[AnyAccount], winner: Mut[AnyAccount], number: u8) -> None:
    require(condition=host.key == game.players[0].address and winner.key == game.players[number].address,
            message="wrong players")
    transfer_lamports(source=game, target=winner, amount=2 * game.stake)
