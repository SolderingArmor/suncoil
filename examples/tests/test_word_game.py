"""Tests for word_game.py: random games, and hosts who lie."""

import hashlib
import random
from collections import Counter
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol

DAY = 24 * 3600
WORDS = ["apple", "paper", "geese", "eerie", "llama", "level", "robot", "world"]
SALT = b"salt" * 8


def digest(*parts: bytes) -> bytes:
    return hashlib.sha256(b"".join(parts)).digest()


def tree(words: list[str]) -> list[list[bytes]]:
    levels = [[digest(b"\x00", word.encode()) for word in words]]
    while len(levels[-1]) > 1:
        nodes = levels[-1]
        levels.append([digest(b"\x01", *sorted(nodes[i:i + 2])) for i in range(0, len(nodes), 2)])
    return levels


def proof(word: str) -> list[bytes]:
    """For a word that is not in the list, the proof of another one."""
    index, path = WORDS.index(word) if word in WORDS else 0, []
    for level in tree(WORDS)[:-1]:
        path.append(level[index ^ 1])
        index //= 2
    return path


def marks_of(guess: str, word: str) -> str:
    """Written in another way than in the program."""
    marks = ["G" if a == b else "-" for a, b in zip(guess, word)]
    left = Counter(b for a, b in zip(guess, word) if a != b)
    for i, letter in enumerate(guess):
        if marks[i] == "-" and left[letter] > 0:
            marks[i], left[letter] = "Y", left[letter] - 1
    return "".join(marks)


class Game:
    def __init__(self, chain: LocalChain, program: Program, word: str = "paper") -> None:
        self.chain, self.program, self.word = chain, program, word
        self.host, self.player = chain.wallet(), chain.wallet()
        self.root = tree(WORDS)[-1][0]
        program.create(host=self.host, id=1, stake=sol(1), hash=digest(word.encode(), SALT), words=self.root)
        self.address: Address = program.Game.address(host=self.host, id=1)
        self.program.join(player=self.player, game=self.address, stake=sol(1), words=self.root)

    def guess(self, word: str, player: Keypair | None = None) -> None:
        self.program.guess(player=player or self.player, game=self.address, word=word)
        self.chain.advance(slots=1)

    def answer(self, marks: str) -> None:
        self.program.answer(host=self.host, game=self.address, marks=marks)
        self.chain.advance(slots=1)

    def turn(self, word: str) -> None:
        self.guess(word)
        self.answer(marks_of(guess=word, word=self.word))

    def show(self, word: str | None = None, salt: bytes = SALT) -> bool:
        word = word or self.word
        returned = self.program.show(game=self.address, host=self.host.address, player=self.player.address, word=word,
                                     salt=salt, proof=proof(word)).returned
        assert isinstance(returned, bool)
        return returned

    def claim(self) -> None:
        self.program.claim(game=self.address, host=self.host.address, player=self.player.address)

    def balances(self) -> tuple[int, int]:
        return self.chain.balance(self.host), self.chain.balance(self.player)


@pytest.fixture
def program(chain: LocalChain) -> Program:
    chain.set_time(1_800_000_000)
    return chain.load(Path(__file__).parents[1] / "word_game.py")


def test_the_player_wins(chain: LocalChain, program: Program) -> None:
    game = Game(chain=chain, program=program)
    game.turn("apple")
    with pytest.raises(expected_exception=TransactionFailed, match="the player can still guess"):
        game.show()
    game.turn("paper")
    with pytest.raises(expected_exception=TransactionFailed, match="wait for the host"):
        game.guess("world")
    assert program.Game.at(game.address).guesses[0].marks == "YYG-Y"
    before = game.balances()
    assert game.show()
    after = game.balances()
    assert after[1] - before[1] == sol(2) and after[0] > before[0], "the host gets the rent"


def test_the_host_wins(chain: LocalChain, program: Program) -> None:
    game = Game(chain=chain, program=program)
    for _ in range(6):
        game.turn("world")
    before = game.balances()
    assert not game.show()
    assert game.balances()[0] - before[0] > sol(2)


def test_a_wrong_mark(chain: LocalChain, program: Program) -> None:
    game = Game(chain=chain, program=program)
    game.guess("apple")
    game.answer("-YG-Y")
    for _ in range(5):
        game.turn("world")
    assert game.show(), "the player wins"


def test_a_word_that_is_none(chain: LocalChain, program: Program) -> None:
    game = Game(chain=chain, program=program, word="zzzzq")
    for _ in range(6):
        game.turn("world")
    assert game.show()


def test_another_word(chain: LocalChain, program: Program) -> None:
    game = Game(chain=chain, program=program)
    for _ in range(6):
        game.turn("world")
    for word, salt in (("apple", SALT), ("paper", b"x" * 32)):
        with pytest.raises(expected_exception=TransactionFailed, match="this is not the hidden word"):
            game.show(word=word, salt=salt)


def test_saying_that_it_is_right(chain: LocalChain, program: Program) -> None:
    """The host ends the game early with a lie."""
    game = Game(chain=chain, program=program)
    game.guess("world")
    game.answer("GGGGG")
    assert game.show()


@pytest.mark.parametrize(argnames="moves", argvalues=range(4))
def test_who_is_late(chain: LocalChain, program: Program, moves: int) -> None:
    """After a guess, or in the end, the host is late; else the player."""
    game = Game(chain=chain, program=program)
    if moves == 1:
        game.guess("world")
    elif moves == 2:
        game.turn("world")
    elif moves == 3:
        game.turn("paper")
    with pytest.raises(expected_exception=TransactionFailed, match="there is still time"):
        game.claim()
    chain.advance(seconds=DAY)
    before = game.balances()
    game.claim()
    has_player_won = game.balances()[1] - before[1] == sol(2)
    assert has_player_won == (moves in (1, 3))


def test_wrong_input(chain: LocalChain, program: Program) -> None:
    game = Game(chain=chain, program=program)
    mallory = chain.wallet()
    with pytest.raises(expected_exception=TransactionFailed, match="not your game"):
        game.guess(word="world", player=mallory)
    for word in ("worl", "World", "wor d", "wörl", ""):
        with pytest.raises(expected_exception=TransactionFailed, match="five small letters"):
            game.guess(word)
    with pytest.raises(expected_exception=TransactionFailed, match="there is no guess"):
        game.answer("-----")
    game.guess("world")
    for marks in ("----", "XXXXX", ""):
        with pytest.raises(expected_exception=TransactionFailed, match="five of G, Y and -"):
            game.answer(marks)
    with pytest.raises(expected_exception=TransactionFailed, match="there is a player already"):
        program.join(player=mallory, game=game.address, stake=sol(1), words=game.root)
    with pytest.raises(expected_exception=TransactionFailed, match="it has begun"):
        program.cancel(host=game.host, game=game.address)


def test_paying_somebody_else(chain: LocalChain, program: Program) -> None:
    game = Game(chain=chain, program=program)
    game.turn("paper")
    with pytest.raises(expected_exception=TransactionFailed, match="wrong players"):
        program.show(game=game.address, host=game.host.address, player=chain.wallet().address, word="paper", salt=SALT,
                     proof=proof("paper"))


@pytest.mark.parametrize(argnames="seed", argvalues=range(6))
def test_random_games(chain: LocalChain, program: Program, seed: int) -> None:
    rng = random.Random(seed)
    game = Game(chain=chain, program=program, word=rng.choice(WORDS))
    guesses: list[str] = []
    is_honest = True
    while len(guesses) < 6 and game.word not in guesses:
        guess = rng.choice([rng.choice(WORDS), "".join(rng.choices(population="aelp", k=5))])
        marks = marks_of(guess=guess, word=game.word)
        if rng.random() < 0.05 and guess != game.word:
            marks = "".join(rng.choices(population="GY-", k=5))
            marks = marks if marks != "GGGGG" else "-----"
            is_honest = is_honest and marks == marks_of(guess=guess, word=game.word)
        game.guess(guess)
        game.answer(marks)
        guesses.append(guess)
    assert game.show() == (not is_honest or game.word in guesses)
    assert chain.account(game.address) is None


def test_the_player_knows_the_rules(chain: LocalChain, program: Program) -> None:
    """The host cannot replace the game by one with other words or stakes."""
    host, player = chain.wallet(), chain.wallet()
    root = tree(WORDS)[-1][0]
    program.create(host=host, id=1, stake=sol(1), hash=digest(b"paper", SALT), words=root)
    game = program.Game.address(host=host, id=1)
    for stake, words in ((sol(2), root), (sol(1), digest(b"other"))):
        with pytest.raises(expected_exception=TransactionFailed, match="another game"):
            program.join(player=player, game=game, stake=stake, words=words)
