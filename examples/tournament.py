"""A knock-out tournament. Players pay to enter and get a random place in the
tree. Both players of a match report who won; if they do not agree, the
referee decides. The money goes to the first, the second and both others of
the last four."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, At, Init, Max, Mut, Payer, Seed, Signer, account, close_account, current_slot, i64,
    instruction, mul_div, now, read, require, sha256, struct, transfer_lamports, u8, u64,
)

SLOT_HASHES: Address = Address("SysvarS1otHashes111111111111111111111111111")
PATIENCE: i64 = 24 * 60 * 60  # to report a match
MAX_PLAYERS: u64 = 64


@struct
class Match:
    """Two places in the list of players, and what both say."""

    first: u8 | None = None
    second: u8 | None = None
    first_says: u8 | None = None
    second_says: u8 | None = None
    winner: u8 | None = None
    ends_at: i64 = 0


@account
class Tournament:
    host: Address
    id: u64
    referee: Address
    price: u64
    size: u8  # 4, 8, 16, 32 or 64 players
    draw_slot: u64  # the hash of this slot decides about the places
    players: Annotated[list[Address], Max(MAX_PLAYERS)]
    # Match 1 is the final. Matches 2 and 3 lead to it, 4 and 5 to match 2...
    matches: Annotated[list[Match], Max(MAX_PLAYERS)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("tournament", self.host, self.id)

    @property
    def is_running(self) -> bool:
        return len(self.matches) > 0

    def place(self, player: Address) -> u8:
        require(condition=player in self.players, message="not a player")
        return u8(self.players.index(player))

    def finish_match(self, number: u8, winner: u8) -> None:
        """The winner goes on to the next match."""
        self.matches[number].winner = winner
        if number == 1:
            return
        following = self.matches[number // 2]
        if number % 2 == 0:
            following.first = winner
        else:
            following.second = winner
        following.ends_at = now() + PATIENCE

    def loser(self, number: u8) -> u8:
        match = self.matches[number]
        if match.first is None or match.second is None or match.winner is None:
            raise ValueError("this match is not over")
        return match.second if match.winner == match.first else match.first


@instruction
def create(host: Payer, tournament: Init[Tournament], id: u64, referee: Address, price: u64, size: u8) -> None:
    require(condition=size in (4, 8, 16, 32, 64), message="4, 8, 16, 32 or 64 players")
    tournament.host = host.key
    tournament.id = id
    tournament.referee = referee
    tournament.price = price
    tournament.size = size


@instruction
def enter(player: Mut[Signer], tournament: Mut[Tournament]) -> None:
    require(condition=len(tournament.players) < tournament.size, message="it is full")
    require(condition=player.key not in tournament.players, message="you are in already")
    tournament.players.append(player.key)
    transfer_lamports(source=player, target=tournament, amount=tournament.price)
    if len(tournament.players) == tournament.size:
        tournament.draw_slot = current_slot() + 2


@instruction
def leave(player: Mut[Signer], tournament: Mut[Tournament]) -> None:
    """Only before it is full."""
    require(condition=len(tournament.players) < tournament.size, message="it is full")
    del tournament.players[tournament.place(player.key)]
    transfer_lamports(source=tournament, target=player, amount=tournament.price)


@instruction
def start(tournament: Mut[Tournament], slot_hashes: Annotated[AnyAccount, At(SLOT_HASHES)]) -> None:
    """Shuffles the players. Anybody can send this. After about three minutes
    the hash is not in the list any more, and there is a new draw."""
    require(condition=len(tournament.players) == tournament.size, message="it is not full")
    require(condition=not tournament.is_running, message="it runs already")
    newest = read(account=slot_hashes, offset=8, type=u64)
    require(condition=newest >= tournament.draw_slot, message="a moment, please")
    if newest - tournament.draw_slot > 400:
        tournament.draw_slot = current_slot() + 2
        return
    # The newest slot comes first. If some are missing, it is further in front.
    place = min(newest - tournament.draw_slot, read(account=slot_hashes, offset=0, type=u64) - 1)
    while read(account=slot_hashes, offset=8 + 40 * place, type=u64) < tournament.draw_slot:
        place -= 1
    luck = read(account=slot_hashes, offset=16 + 40 * place, type=Address)

    count = len(tournament.players)
    for i in range(count - 1, 0, -1):
        other = u64.from_bytes(bytes=sha256(luck, i)[:8], byteorder="little") % (i + 1)
        tournament.players[i], tournament.players[other] = tournament.players[other], tournament.players[i]
    tournament.matches = [Match() for _ in range(count)]  # number 0 is not used
    for i in range(count // 2):
        match = tournament.matches[count // 2 + i]
        match.first = u8(2 * i)
        match.second = u8(2 * i + 1)
        match.ends_at = now() + PATIENCE


@instruction
def report(player: Signer, tournament: Mut[Tournament], number: u8, winner: Address) -> bool:
    """Returns True if the match is over: both say the same."""
    place, best = tournament.place(player.key), tournament.place(winner)
    match = tournament.matches[number]
    require(condition=match.winner is None, message="this match is over")
    require(condition=match.first is not None and match.second is not None, message="the players are not known yet")
    require(condition=best in (match.first, match.second), message="the winner did not play in this match")
    if place == match.first:
        match.first_says = best
    elif place == match.second:
        match.second_says = best
    else:
        raise ValueError("not your match")
    if match.first_says != match.second_says:
        return False
    tournament.finish_match(number=number, winner=best)
    return True


@instruction
def decide(tournament: Mut[Tournament], sender: Signer, number: u8, winner: Address) -> None:
    """The referee, after both have said something else, or after a day. If
    only one player has said something, anybody can finish the match then.
    Without a word from anybody for a week, the first player goes on, so the
    money never stays here."""
    best = tournament.place(winner)
    match = tournament.matches[number]
    require(condition=match.winner is None, message="this match is over")
    require(condition=match.first is not None and match.second is not None, message="the players are not known yet")
    require(condition=best in (match.first, match.second), message="the winner did not play in this match")
    both = match.first_says is not None and match.second_says is not None
    is_late = now() >= match.ends_at
    if sender.key == tournament.referee:
        require(condition=both or is_late, message="the players still have time")
    elif now() < match.ends_at + 7 * PATIENCE or best != match.first:
        require(condition=is_late and not both, message="only the referee")
        require(condition=best in (match.first_says, match.second_says), message="nobody has said this")
    tournament.finish_match(number=number, winner=best)


@instruction
def pay(
    tournament: Mut[Tournament], host: Mut[AnyAccount], first: Mut[AnyAccount], second: Mut[AnyAccount],
    third: Mut[AnyAccount], fourth: Mut[AnyAccount],
) -> None:
    """After the final: 50 %, 30 % and two times 10 %."""
    require(condition=tournament.is_running, message="it has not started")
    best = tournament.matches[1].winner
    if best is None:
        raise ValueError("the final is not over")
    places = [best, tournament.loser(1), tournament.loser(2), tournament.loser(3)]
    keys = [first.key, second.key, third.key, fourth.key]
    require(condition=host.key == tournament.host, message="wrong host")
    require(condition=all(tournament.players[place] == key for place, key in zip(places, keys)),
            message="wrong winners")
    total = tournament.price * len(tournament.players)
    small, middle = mul_div(a=total, b=10, divisor=100), mul_div(a=total, b=30, divisor=100)
    transfer_lamports(source=tournament, target=fourth, amount=small)
    transfer_lamports(source=tournament, target=third, amount=small)
    transfer_lamports(source=tournament, target=second, amount=middle)
    transfer_lamports(source=tournament, target=first, amount=total - 2 * small - middle)
    close_account(account=tournament, target=host)


@instruction
def cancel(host: Mut[Signer], tournament: Mut[Tournament]) -> None:
    require(condition=tournament.host == host.key, message="not your tournament")
    require(condition=not tournament.players, message="there are players")
    close_account(account=tournament, target=host)
