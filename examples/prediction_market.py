"""A prediction market. One coin buys a pair: one YES and one NO token. People
trade them anywhere; the price of YES is what they think the chance is. In the
end, the tokens of the right answer are worth one coin each."""

from enum import Enum
from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of, burn_tokens,
    create_mint, create_token_account, i64, instruction, mint_tokens, now, require, transfer_tokens, u64,
)

PATIENCE: i64 = 7 * 24 * 60 * 60  # for the judge to decide


class Answer(Enum):
    OPEN = 0
    YES = 1
    NO = 2
    UNKNOWN = 3  # both tokens are worth half a coin


@account
class Market:
    judge: Address
    id: u64
    question: Annotated[str, Max(200)]
    coin: Address
    safe: Address
    yes: Address
    no: Address
    ends_at: i64
    answer: Answer

    def seeds(self) -> tuple[Seed, ...]:
        return ("market", self.judge, self.id)


@instruction
def open_market(
    judge: Payer, market: Init[Market], coin: Mint, safe: Mut[AnyAccount], yes: Mut[AnyAccount], no: Mut[AnyAccount],
    id: u64, question: Annotated[str, Max(200)], ends_at: i64,
) -> None:
    require(condition=ends_at > now(), message="the end must be in the future")
    market.judge = judge.key
    market.id = id
    market.question = question
    market.coin = coin.key
    market.safe = safe.key
    market.yes = yes.key
    market.no = no.key
    market.ends_at = ends_at
    create_token_account(payer=judge, account=safe, owner=market, mint=coin)
    create_mint(payer=judge, mint=yes, authority=address_of(market), decimals=coin.decimals, name="Yes", symbol="YES",
                seeds=("yes", address_of(market)))
    create_mint(payer=judge, mint=no, authority=address_of(market), decimals=coin.decimals, name="No", symbol="NO",
                seeds=("no", address_of(market)))


@instruction
def buy_pairs(
    buyer: Payer, market: Market, safe: Mut[TokenAccount], source: Mut[TokenAccount], yes: Mut[Mint], no: Mut[Mint],
    my_yes: Mut[AnyAccount], my_no: Mut[AnyAccount], amount: u64,
) -> None:
    require(condition=safe.key == market.safe and yes.key == market.yes and no.key == market.no,
            message="accounts of another market")
    require(condition=market.answer == Answer.OPEN and now() < market.ends_at, message="the market is closed")
    create_token_account(payer=buyer, account=my_yes, owner=buyer, mint=yes)
    create_token_account(payer=buyer, account=my_no, owner=buyer, mint=no)
    transfer_tokens(source=source, target=safe, authority=buyer, amount=amount)
    mint_tokens(mint=yes, target=my_yes, authority=market, amount=amount)
    mint_tokens(mint=no, target=my_no, authority=market, amount=amount)


@instruction
def sell_pairs(
    seller: Signer, market: Market, safe: Mut[TokenAccount], target: Mut[TokenAccount], yes: Mut[Mint], no: Mut[Mint],
    my_yes: Mut[TokenAccount], my_no: Mut[TokenAccount], amount: u64,
) -> None:
    """A pair is worth one coin at any time, whatever the answer is."""
    require(condition=safe.key == market.safe and yes.key == market.yes and no.key == market.no,
            message="accounts of another market")
    burn_tokens(source=my_yes, mint=yes, authority=seller, amount=amount)
    burn_tokens(source=my_no, mint=no, authority=seller, amount=amount)
    transfer_tokens(source=safe, target=target, authority=market, amount=amount)


@instruction
def decide(judge: Signer, market: Mut[Market], answer: Answer) -> None:
    require(condition=market.judge == judge.key, message="only the judge")
    require(condition=now() >= market.ends_at, message="too early")
    require(condition=market.answer == Answer.OPEN, message="decided already")
    require(condition=answer != Answer.OPEN, message="this is not an answer")
    market.answer = answer


@instruction
def give_up(market: Mut[Market]) -> None:
    """If the judge does not decide, anybody can end the market."""
    require(condition=market.answer == Answer.OPEN, message="decided already")
    require(condition=now() >= market.ends_at + PATIENCE, message="the judge still has time")
    market.answer = Answer.UNKNOWN


@instruction
def redeem(
    owner: Signer, market: Market, safe: Mut[TokenAccount], target: Mut[TokenAccount], token: Mut[Mint],
    tokens: Mut[TokenAccount], amount: u64,
) -> u64:
    """Returns the coins that ``amount`` YES or NO tokens are worth."""
    require(condition=safe.key == market.safe, message="accounts of another market")
    require(condition=token.key == market.yes or token.key == market.no, message="tokens of another market")
    require(condition=market.answer != Answer.OPEN, message="there is no answer yet")
    coins: u64 = 0
    if market.answer == Answer.UNKNOWN:
        coins = amount // 2
    elif (market.answer == Answer.YES) == (token.key == market.yes):
        coins = amount
    burn_tokens(source=tokens, mint=token, authority=owner, amount=amount)
    transfer_tokens(source=safe, target=target, authority=market, amount=coins)
    return coins
