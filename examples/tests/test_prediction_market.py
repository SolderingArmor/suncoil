"""Tests for prediction_market.py: every coin comes out again, once."""

from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

import pytest

from suncoil.addresses import TOKEN_2022_PROGRAM
from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, token_address

DAY = 24 * 3600


class Answer(IntEnum):
    OPEN = 0
    YES = 1
    NO = 2
    UNKNOWN = 3


@dataclass
class Game:
    chain: LocalChain
    program: Program
    judge: Keypair
    coin: Address
    market: Address
    yes: Address
    no: Address

    def mine(self, person: Keypair, mint: Address) -> Address:
        return token_address(owner=person, mint=mint, token_program=TOKEN_2022_PROGRAM)

    def coins(self, person: Keypair) -> int:
        return self.chain.token_balance(mint=self.coin, owner=person)

    def pairs(self, name: str, person: Keypair, amount: int) -> None:
        coins = "source" if name == "buy_pairs" else "target"
        who = "buyer" if name == "buy_pairs" else "seller"
        getattr(self.program, name)(
            market=self.market, safe=token_address(owner=self.market, mint=self.coin), yes=self.yes, no=self.no,
            my_yes=self.mine(person=person, mint=self.yes), my_no=self.mine(person=person, mint=self.no), amount=amount,
            **{who: person, coins: token_address(owner=person, mint=self.coin)})

    def redeem(self, person: Keypair, token: Address, amount: int) -> int:
        returned = self.program.redeem(
            owner=person, market=self.market, safe=token_address(owner=self.market, mint=self.coin), token=token,
            target=token_address(owner=person, mint=self.coin), tokens=self.mine(person=person, mint=token),
            amount=amount).returned
        assert isinstance(returned, int)
        return returned


@pytest.fixture
def game(chain: LocalChain) -> Game:
    chain.set_time(1_800_000_000)
    return new_game(chain=chain, program=chain.load(Path(__file__).parents[1] / "prediction_market.py"), number=1)


def new_game(chain: LocalChain, program: Program, number: int) -> Game:
    judge = chain.wallet()
    coin = chain.create_mint(authority=judge, decimals=6)
    market = program.Market.address(judge=judge, id=number)
    yes, no = (Address.derive(program.address, name, market) for name in ("yes", "no"))
    program.open_market(judge=judge, coin=coin, safe=token_address(owner=market, mint=coin), yes=yes, no=no, id=number,
                        question="Will it rain in Paris tomorrow?", ends_at=chain.time + DAY)
    return Game(chain=chain, program=program, judge=judge, coin=coin, market=market, yes=yes, no=no)


def test_the_right_answer_is_paid(chain: LocalChain, game: Game) -> None:
    alice, bob = chain.wallet(), chain.wallet()
    chain.mint_tokens(mint=game.coin, owner=alice, authority=game.judge, amount=1000)
    chain.create_token_account(payer=bob, owner=bob, mint=game.coin)
    game.pairs(name="buy_pairs", person=alice, amount=1000)
    chain.transfer_tokens(mint=game.no, source=alice, target=bob, amount=1000)  # Bob thinks it will not rain
    with pytest.raises(expected_exception=TransactionFailed, match="there is no answer yet"):
        game.redeem(person=alice, token=game.yes, amount=1)
    with pytest.raises(expected_exception=TransactionFailed, match="too early"):
        game.program.decide(judge=game.judge, market=game.market, answer=Answer.NO)
    chain.advance(seconds=DAY)
    with pytest.raises(expected_exception=TransactionFailed, match="only the judge"):
        game.program.decide(judge=bob, market=game.market, answer=Answer.NO)
    game.program.decide(judge=game.judge, market=game.market, answer=Answer.NO)
    with pytest.raises(expected_exception=TransactionFailed, match="decided already"):
        game.program.decide(judge=game.judge, market=game.market, answer=Answer.YES)
    assert game.redeem(person=alice, token=game.yes, amount=1000) == 0
    assert game.redeem(person=bob, token=game.no, amount=1000) == 1000
    with pytest.raises(TransactionFailed):
        game.redeem(person=bob, token=game.no, amount=1)
    assert game.coins(bob) == 1000 and chain.token_account(token_address(owner=game.market, mint=game.coin)).amount == 0


def test_pairs_can_always_be_sold(chain: LocalChain, game: Game) -> None:
    alice = chain.wallet()
    chain.mint_tokens(mint=game.coin, owner=alice, authority=game.judge, amount=1000)
    game.pairs(name="buy_pairs", person=alice, amount=1000)
    game.pairs(name="sell_pairs", person=alice, amount=400)
    chain.advance(seconds=DAY)
    with pytest.raises(expected_exception=TransactionFailed, match="the market is closed"):
        game.pairs(name="buy_pairs", person=alice, amount=1)
    game.program.decide(judge=game.judge, market=game.market, answer=Answer.YES)
    game.pairs(name="sell_pairs", person=alice, amount=100)
    assert game.redeem(person=alice, token=game.yes, amount=500) == 500
    assert game.coins(alice) == 1000


def test_a_lost_judge(chain: LocalChain, game: Game) -> None:
    alice = chain.wallet()
    chain.mint_tokens(mint=game.coin, owner=alice, authority=game.judge, amount=101)
    game.pairs(name="buy_pairs", person=alice, amount=101)
    chain.advance(seconds=8 * DAY - 1)
    with pytest.raises(expected_exception=TransactionFailed, match="the judge still has time"):
        game.program.give_up(market=game.market)
    chain.advance(seconds=1)
    game.program.give_up(market=game.market)
    assert game.redeem(person=alice, token=game.yes, amount=101) == game.redeem(
        person=alice, token=game.no, amount=101) == 50


def test_tokens_of_another_market(chain: LocalChain, game: Game) -> None:
    """Mallory opens a market, decides it, and tries to redeem in the first."""
    other = new_game(chain=chain, program=game.program, number=2)
    mallory = chain.wallet()
    chain.mint_tokens(mint=other.coin, owner=mallory, authority=other.judge, amount=100)
    chain.mint_tokens(mint=game.coin, owner=mallory, authority=game.judge, amount=0)
    other.pairs(name="buy_pairs", person=mallory, amount=100)
    chain.advance(seconds=DAY)
    game.program.decide(judge=game.judge, market=game.market, answer=Answer.YES)
    with pytest.raises(expected_exception=TransactionFailed, match="tokens of another market"):
        game.redeem(person=mallory, token=other.yes, amount=100)


def test_the_end_is_in_the_future(chain: LocalChain, game: Game) -> None:
    market = game.program.Market.address(judge=game.judge, id=2)
    yes, no = (Address.derive(game.program.address, name, market) for name in ("yes", "no"))
    accounts = {"judge": game.judge, "coin": game.coin, "safe": token_address(owner=market, mint=game.coin),
                "yes": yes, "no": no}
    with pytest.raises(expected_exception=TransactionFailed, match="the end must be in the future"):
        game.program.open_market(id=2, question="Is it now?", ends_at=chain.time, **accounts)
    game.program.open_market(id=2, question="Is it now?", ends_at=chain.time + 1, **accounts)


def test_one_real_answer(chain: LocalChain, game: Game) -> None:
    chain.advance(seconds=8 * DAY)
    with pytest.raises(expected_exception=TransactionFailed, match="this is not an answer"):
        game.program.decide(judge=game.judge, market=game.market, answer=Answer.OPEN)
    game.program.decide(judge=game.judge, market=game.market, answer=Answer.YES)
    with pytest.raises(expected_exception=TransactionFailed, match="decided already"):  # the losers want a half
        game.program.give_up(market=game.market)
    assert game.program.Market.at(game.market).answer.name == "YES"
