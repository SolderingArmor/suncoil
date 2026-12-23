"""Blackjack against a bank that cannot cheat. The bank first fixes a chain of
hashes, and the player adds a number of their own. Each card comes from the
next link of the chain, which everybody can check but only the bank knows."""

from enum import Enum
from typing import Annotated

from suncoil import (
    Address, AnyAccount, Exactly, Init, Max, Mut, Payer, Seed, Signer, account, close_account, event, emit, i64,
    instruction, now, require, sha256, transfer_lamports, u8, u64,
)

Hash = Annotated[bytes, Exactly(32)]
Cards = Annotated[list[u8], Max(12)]  # from 0 to 51: four times ace, 2 to 10, jack, queen, king

TIME_TO_ACT: i64 = 60 * 60
NAMES: Annotated[list[Annotated[str, Max(2)]], Exactly(13)] = [
    "A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K",
]


class Turn(Enum):
    NOBODY = 0  # no player yet
    LUCK = 1  # the player has to choose a number
    BANK = 2  # has to deal a card
    PLAYER = 3


class Result(Enum):
    LOST = 0
    DRAW = 1
    WON = 2
    BLACKJACK = 3


@event
class Finished:
    player: Address
    result: Result
    payout: u64


@account
class Table:
    bank: Address
    id: u64
    bet: u64
    link: Hash  # the last known one; the next one has this hash
    player: Address | None
    luck: Hash  # from the player
    turn: Turn
    has_doubled: bool
    is_standing: bool
    cards: Cards
    bank_cards: Cards
    moved_at: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("blackjack", self.bank, self.id)

    def draw(self, link: Hash) -> u8:
        """The next card. The deck is endless: each card is equally likely."""
        require(condition=sha256(link) == self.link, message="not the next link of the chain")
        self.link = link
        return u8(u64.from_bytes(bytes=sha256(link, self.luck)[:8], byteorder="little") % 52)

    @property
    def must_deal_to_bank(self) -> bool:
        return self.is_standing or (len(self.cards) == 2 and not self.bank_cards)

    @property
    def result(self) -> Result:
        mine, theirs = points(self.cards), points(self.bank_cards)
        if mine > 21:
            return Result.LOST
        if is_blackjack(self.cards) != is_blackjack(self.bank_cards):
            return Result.BLACKJACK if is_blackjack(self.cards) else Result.LOST
        if theirs > 21 or mine > theirs:
            return Result.WON
        return Result.DRAW if mine == theirs else Result.LOST


def points(cards: Cards) -> u64:
    """An ace counts 11, or 1 if that would be too much."""
    ranks = [card % 13 for card in cards]
    total = sum(min(u64(rank) + 1, 10) for rank in ranks)
    return total + 10 if 0 in ranks and total <= 11 else total


def is_blackjack(cards: Cards) -> bool:
    return len(cards) == 2 and points(cards) == 21


@instruction
def open_table(bank: Payer, table: Init[Table], id: u64, bet: u64, link: Hash) -> None:
    """The deposit is enough if the player doubles the bet and wins."""
    require(condition=bet >= 2, message="a bet is missing")
    table.bank = bank.key
    table.id = id
    table.bet = bet
    table.link = link
    transfer_lamports(source=bank, target=table, amount=2 * bet)


@instruction
def sit_down(player: Mut[Signer], table: Mut[Table], bet: u64) -> None:
    """The number comes later: a bank that knew it now could look at all cards
    and take the place itself if the player would win."""
    require(condition=table.player is None, message="this table is taken")
    require(condition=table.bet == bet, message="another bet")
    table.player = player.key
    table.turn = Turn.LUCK
    table.moved_at = now()
    transfer_lamports(source=player, target=table, amount=bet)


@instruction
def choose_luck(player: Signer, table: Mut[Table], luck: Hash) -> None:
    """Any 32 bytes. Now all cards are fixed, and only the bank knows them."""
    require(condition=table.player == player.key and table.turn == Turn.LUCK, message="not your turn")
    table.luck = luck
    table.turn = Turn.BANK
    table.moved_at = now()


@instruction
def deal(bank: Mut[Signer], table: Mut[Table], player: Mut[AnyAccount], link: Hash) -> Result | None:
    """Gives the next card. Returns the result if this ends the game."""
    require(condition=table.bank == bank.key and table.player == player.key, message="wrong people")
    require(condition=table.turn == Turn.BANK, message="wait for the player")
    card = table.draw(link)
    table.moved_at = now()
    if table.must_deal_to_bank:
        table.bank_cards.append(card)
    else:
        table.cards.append(card)
    print(f"player {show(table.cards)}, bank {show(table.bank_cards)}")

    if len(table.cards) < 2 or not table.bank_cards:
        return None  # two cards for the player and one for the bank to begin with
    mine = points(table.cards)
    if mine >= 21 or table.has_doubled or len(table.cards) == 12:
        table.is_standing = True
    if not table.is_standing:
        table.turn = Turn.PLAYER
        return None
    if mine <= 21 and points(table.bank_cards) < 17:
        return None  # the bank takes more

    result = table.result
    stake = table.bet * (2 if table.has_doubled else 1)
    match result:
        case Result.LOST:
            payout: u64 = 0
        case Result.DRAW:
            payout = stake
        case Result.WON:
            payout = 2 * stake
        case Result.BLACKJACK:
            payout = 2 * stake + stake // 2
    emit(Finished(player=player.key, result=result, payout=payout))
    transfer_lamports(source=table, target=player, amount=payout)
    close_account(account=table, target=bank)
    return result


def show(cards: Cards) -> Annotated[str, Max(40)]:
    return " ".join(NAMES[card % 13] for card in cards)


@instruction
def hit(player: Signer, table: Mut[Table]) -> None:
    """Asks for a card."""
    require(condition=table.player == player.key and table.turn == Turn.PLAYER, message="not your turn")
    table.turn = Turn.BANK
    table.moved_at = now()


@instruction
def stand(player: Signer, table: Mut[Table]) -> None:
    """No more cards. Now the bank takes some until it has 17."""
    require(condition=table.player == player.key and table.turn == Turn.PLAYER, message="not your turn")
    table.is_standing = True
    table.turn = Turn.BANK
    table.moved_at = now()


@instruction
def double(player: Mut[Signer], table: Mut[Table]) -> None:
    """Twice the bet, for exactly one more card."""
    require(condition=table.player == player.key and table.turn == Turn.PLAYER, message="not your turn")
    require(condition=len(table.cards) == 2, message="only with two cards")
    table.has_doubled = True
    table.turn = Turn.BANK
    table.moved_at = now()
    transfer_lamports(source=player, target=table, amount=table.bet)


@instruction
def claim(table: Mut[Table], bank: Mut[AnyAccount], player: Mut[AnyAccount]) -> None:
    """Who does not act in time loses. A bank that stops dealing loses its
    whole deposit, so it never pays to hide a card."""
    require(condition=table.bank == bank.key and table.player == player.key, message="wrong people")
    require(condition=now() >= table.moved_at + TIME_TO_ACT, message="there is still time")
    if table.turn == Turn.BANK:
        stake = table.bet * (2 if table.has_doubled else 1)
        transfer_lamports(source=table, target=player, amount=2 * table.bet + stake)
    close_account(account=table, target=bank)


@instruction
def close_table(bank: Mut[Signer], table: Mut[Table]) -> None:
    require(condition=table.bank == bank.key, message="not your table")
    require(condition=table.player is None, message="there is a player")
    close_account(account=table, target=bank)
