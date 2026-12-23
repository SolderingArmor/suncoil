"""Tests for blackjack.py: whole games against a second implementation, a
bank that cheats or stops, and a player who leaves."""

import random
from collections import Counter
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol

BET = sol(1)
HOUR = 3600


def chain_of_hashes(seed: bytes, length: int = 30) -> list[bytes]:
    """The last one is public first; each is the hash of the one before."""
    links = [sha256(seed).digest()]
    for _ in range(length):
        links.append(sha256(links[-1]).digest())
    return links


def points(cards: list[int]) -> int:
    values = [min(card % 13 + 1, 10) for card in cards]
    total = sum(values)
    return total + 10 if 1 in values and total + 10 <= 21 else total


@dataclass
class Game:
    chain: LocalChain
    program: Program
    bank: Keypair
    player: Keypair
    id: int
    seed: bytes
    luck: bytes = bytes(32)
    links: list[bytes] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.links = chain_of_hashes(self.seed)
        self.program.open_table(bank=self.bank, id=self.id, bet=BET, link=self.links.pop())
        self.address: Address = self.program.Table.address(bank=self.bank, id=self.id)

    def sit_down(self) -> None:
        self.program.sit_down(player=self.player, table=self.address, bet=BET)
        self.program.choose_luck(player=self.player, table=self.address, luck=self.luck)

    def next_card(self) -> int:
        return int.from_bytes(bytes=sha256(self.links[-1] + self.luck).digest()[:8], byteorder="little") % 52

    def deal(self) -> object:
        link = self.links.pop()
        returned = self.program.deal(bank=self.bank, table=self.address, player=self.player.address, link=link).returned
        self.chain.advance(slots=1)
        return returned

    def deal_first(self) -> object:
        """Two cards for the player and one for the bank."""
        assert self.deal() is None and self.deal() is None
        return self.deal()

    def act(self, name: str) -> None:
        getattr(self.program, name)(player=self.player, table=self.address)
        self.chain.advance(slots=1)

    def claim(self) -> None:
        self.program.claim(table=self.address, bank=self.bank.address, player=self.player.address)


@pytest.fixture
def program(chain: LocalChain) -> Program:
    chain.set_time(1_800_000_000)
    return chain.load(Path(__file__).parents[1] / "blackjack.py")


def new_game(chain: LocalChain, program: Program, id: int = 0, seed: bytes = b"seed", luck: bytes = bytes(32)) -> Game:
    return Game(chain=chain, program=program, bank=chain.wallet(), player=chain.wallet(), id=id, seed=seed, luck=luck)


def play(game: Game, rng: random.Random) -> tuple[str, bool]:
    """A whole game with a model next to it. Returns the result."""
    mine: list[int] = []
    theirs: list[int] = []
    for cards in (mine, mine, theirs):
        cards.append(game.next_card())
        returned = game.deal()
    is_standing, has_doubled = points(mine) == 21, False
    while not is_standing:
        assert returned is None
        action = rng.choice(["hit", "stand", "hit"] if len(mine) > 2 else ["hit", "stand", "double"])
        game.act(action)
        if action == "stand":
            break
        has_doubled = action == "double"
        mine.append(game.next_card())
        returned = game.deal()
        is_standing = points(mine) >= 21 or has_doubled
    while points(mine) <= 21 and points(theirs) < 17:
        assert returned is None
        theirs.append(game.next_card())
        returned = game.deal()
    is_mine, is_theirs = (len(cards) == 2 and points(cards) == 21 for cards in (mine, theirs))
    if is_mine and not is_theirs:
        expected = "BLACKJACK"
    elif points(mine) > 21 or (is_theirs and not is_mine):
        expected = "LOST"
    elif points(theirs) > 21 or points(mine) > points(theirs):
        expected = "WON"
    else:
        expected = "DRAW" if points(mine) == points(theirs) else "LOST"
    assert getattr(returned, "name", returned) == expected, (mine, theirs)
    return expected, has_doubled


def test_random_games(chain: LocalChain, program: Program) -> None:
    rng = random.Random(3)
    found: Counter[str] = Counter()
    bank, player = chain.wallet(sol(1000)), chain.wallet(sol(1000))
    for number in range(60):
        both = chain.balance(bank) + chain.balance(player)
        before = chain.balance(player)
        game = Game(chain=chain, program=program, bank=bank, player=player, id=number, seed=rng.randbytes(8),
                    luck=rng.randbytes(32))
        game.sit_down()
        result, has_doubled = play(game=game, rng=rng)
        found[result] += 1
        gain = {"LOST": -2, "DRAW": 0, "WON": 2, "BLACKJACK": 3}[result] * BET // 2 * (2 if has_doubled else 1)
        fees = both - chain.balance(bank) - chain.balance(player)
        assert 0 <= before + gain - chain.balance(player) <= fees < sol(0.01)
        assert not program.Table.exists(bank=bank, id=number)
    assert len(found) == 4, found


def test_the_bank_cannot_choose_cards(chain: LocalChain, program: Program) -> None:
    game = new_game(chain=chain, program=program)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong people"):
        game.deal()
    game.links = chain_of_hashes(b"seed")[:-1]
    game.sit_down()
    good = game.links[-1]
    for bad in (sha256(b"better").digest(), game.links[-2], sha256(good).digest()):
        game.links.append(bad)
        with pytest.raises(expected_exception=TransactionFailed, match="not the next link"):
            game.deal()
    game.deal_first()
    with pytest.raises(expected_exception=TransactionFailed, match="wait for the player"):
        game.deal()
    with pytest.raises(expected_exception=TransactionFailed, match="not your turn"):
        program.choose_luck(player=game.player, table=game.address, luck=bytes(32))
    with pytest.raises(expected_exception=TransactionFailed, match="there is a player"):
        program.close_table(bank=game.bank, table=game.address)


def test_a_bank_that_stops_loses_its_deposit(chain: LocalChain, program: Program) -> None:
    game = new_game(chain=chain, program=program)
    game.sit_down()
    before = chain.balance(game.player)
    chain.advance(seconds=HOUR - 1)
    with pytest.raises(expected_exception=TransactionFailed, match="still time"):
        game.claim()
    chain.advance(seconds=1)
    # A bank that gives its wallet away cannot block this.
    account = chain.account(game.bank.address)
    assert account is not None
    chain.set_account(address=game.bank.address,
                      account=type(account)(lamports=account.lamports, owner=program.address, data=b""))
    game.claim()
    assert chain.balance(game.player) == before + 3 * BET


@pytest.mark.parametrize(argnames="has_luck", argvalues=[False, True])
def test_a_player_who_leaves_loses(chain: LocalChain, program: Program, has_luck: bool) -> None:
    game = new_game(chain=chain, program=program)
    if has_luck:
        game.sit_down()
        assert game.deal_first() is None
    else:
        program.sit_down(player=game.player, table=game.address, bet=BET)
        with pytest.raises(expected_exception=TransactionFailed, match="wait for the player"):
            game.deal()
    player, bank = chain.balance(game.player), chain.balance(game.bank)
    chain.advance(seconds=HOUR)
    game.claim()
    assert chain.balance(game.player) == player and chain.balance(game.bank) > bank + 3 * BET


def test_wrong_moves(chain: LocalChain, program: Program) -> None:
    game = new_game(chain=chain, program=program)
    with pytest.raises(expected_exception=TransactionFailed, match="another bet"):
        program.sit_down(player=game.player, table=game.address, bet=BET + 1)
    with pytest.raises(expected_exception=TransactionFailed, match="not your table"):
        program.close_table(bank=game.player, table=game.address)
    game.sit_down()
    with pytest.raises(expected_exception=TransactionFailed, match="this table is taken"):
        program.sit_down(player=chain.wallet(), table=game.address, bet=BET)
    game.deal_first()
    game.act("hit")
    with pytest.raises(expected_exception=TransactionFailed, match="not your turn"):
        game.act("stand")
    game.deal()
    if program.Table.exists(bank=game.bank, id=0):
        with pytest.raises(expected_exception=TransactionFailed, match="only with two cards|not your turn"):
            game.act("double")


def test_a_bet_can_be_halved(chain: LocalChain, program: Program) -> None:
    """A blackjack pays one and a half bets, so one lamport is too little."""
    bank = chain.wallet()
    for bet in (0, 1):
        with pytest.raises(expected_exception=TransactionFailed, match="a bet is missing"):
            program.open_table(bank=bank, id=1, bet=bet, link=bytes(32))
    program.open_table(bank=bank, id=1, bet=2, link=bytes(32))
