"""Guess a word of five letters, for money. The host hides the word behind a
hash and marks every guess. In the end they show the word, and the program
checks all marks again: a host who lied has lost."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Exactly, Init, Max, Mut, Payer, Seed, Signer, account, close_account, i64, instruction, now,
    require, sha256, struct, transfer_lamports, u8, u64,
)

LENGTH: u8 = 5
TRIES: u8 = 6
TIME_TO_ANSWER: i64 = 24 * 60 * 60

Hash = Annotated[bytes, Exactly(32)]
Letter = Annotated[str, Max(1)]
Word = Annotated[str, Max(LENGTH)]


@struct
class Guess:
    word: Word
    marks: Word  # "G": right place, "Y": another place, "-": not in the word; empty: no answer yet


@account
class Game:
    host: Address
    id: u64
    stake: u64
    hash: Hash
    words: Hash  # the root of a Merkle tree with all allowed words
    player: Address | None
    guesses: Annotated[list[Guess], Max(TRIES)]
    moved_at: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("words", self.host, self.id)

    @property
    def is_over(self) -> bool:
        """Only the word is still missing."""
        if not self.guesses:
            return False
        last = self.guesses[-1]
        return last.marks == "GGGGG" or (last.marks != "" and len(self.guesses) == TRIES)

    @property
    def waits_for_host(self) -> bool:
        return self.is_over or (len(self.guesses) > 0 and self.guesses[-1].marks == "")


def marks_of(guess: Word, word: Word) -> Word:
    """A letter gets only as many marks as it is in the word."""
    left = [letter for letter, other in zip(word, guess) if letter != other]
    marks: Word = ""
    for letter, other in zip(guess, word):
        if letter == other:
            marks += "G"
        elif letter in left:
            left.remove(letter)
            marks += "Y"
        else:
            marks += "-"
    return marks


def is_word(text: Word) -> bool:
    return len(text) == LENGTH and all("a" <= letter <= "z" for letter in text)


def is_in_list(word: Word, root: Hash, proof: Annotated[list[Hash], Max(16)]) -> bool:
    node = sha256(b"\x00", word.encode())
    for other in proof:
        node = sha256(b"\x01", min(node, other), max(node, other))
    return node == root


def pay(game: Mut[Game], host: Mut[AnyAccount], player: Mut[AnyAccount], has_player_won: bool) -> None:
    require(condition=host.key == game.host and player.key == game.player, message="wrong players")
    if has_player_won:
        transfer_lamports(source=game, target=player, amount=2 * game.stake)
    else:
        transfer_lamports(source=game, target=host, amount=2 * game.stake)


@instruction
def create(host: Payer, game: Init[Game], id: u64, stake: u64, hash: Hash, words: Hash) -> None:
    """``hash`` is ``sha256(word, salt)`` with 32 random bytes as the salt."""
    game.host = host.key
    game.id = id
    game.stake = stake
    game.hash = hash
    game.words = words
    transfer_lamports(source=host, target=game, amount=stake)


@instruction
def join(player: Mut[Signer], game: Mut[Game], stake: u64, words: Hash) -> None:
    """``words`` is the list that the player knows."""
    require(condition=game.player is None, message="there is a player already")
    require(condition=game.stake == stake and game.words == words, message="another game")
    game.player = player.key
    game.moved_at = now()
    transfer_lamports(source=player, target=game, amount=stake)


@instruction
def guess(player: Signer, game: Mut[Game], word: Word) -> None:
    require(condition=game.player == player.key, message="not your game")
    require(condition=not game.waits_for_host, message="wait for the host")
    require(condition=is_word(word), message="five small letters")
    game.guesses.append(Guess(word=word, marks=""))
    game.moved_at = now()


@instruction
def answer(host: Signer, game: Mut[Game], marks: Word) -> None:
    require(condition=game.host == host.key, message="not your game")
    require(condition=len(game.guesses) > 0 and not game.guesses[-1].marks, message="there is no guess")
    require(condition=len(marks) == LENGTH and all(mark in "GY-" for mark in marks), message="five of G, Y and -")
    game.guesses[-1].marks = marks
    game.moved_at = now()
    print(f"{len(game.guesses)}. {game.guesses[-1].word} {marks}")


@instruction
def show(
    game: Mut[Game], host: Mut[AnyAccount], player: Mut[AnyAccount], word: Word, salt: Hash,
    proof: Annotated[list[Hash], Max(16)],
) -> bool:
    """Returns True if the player has won."""
    require(condition=game.is_over, message="the player can still guess")
    require(condition=sha256(word, salt) == game.hash, message="this is not the hidden word")
    is_honest = is_in_list(word=word, root=game.words, proof=proof) and all(
        guess.marks == marks_of(guess=guess.word, word=word) for guess in game.guesses
    )
    has_player_won = not is_honest or word in [guess.word for guess in game.guesses]
    pay(game=game, host=host, player=player, has_player_won=has_player_won)
    close_account(account=game, target=host)
    return has_player_won


@instruction
def claim(game: Mut[Game], host: Mut[AnyAccount], player: Mut[AnyAccount]) -> None:
    """Somebody did not answer in time, and loses. Anybody may call it."""
    require(condition=now() >= game.moved_at + TIME_TO_ANSWER, message="there is still time")
    pay(game=game, host=host, player=player, has_player_won=game.waits_for_host)
    close_account(account=game, target=host)


@instruction
def cancel(host: Mut[Signer], game: Mut[Game]) -> None:
    require(condition=game.host == host.key and game.player is None, message="not your game, or it has begun")
    close_account(account=game, target=host)
