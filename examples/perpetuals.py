"""Perpetual futures: bets on a price, up or down, with up to ten times the
money. A pool pays the winners and gets what the losers lose. The larger side
pays the smaller one for every second, which keeps both sides even. Prices
come from the program in oracle.py."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, At, Init, Mint, Mut, Payer, Program, Seed, Signer, TokenAccount, account, address_of,
    close_account, create_token_account, discriminator, i64, i128, instruction, invoke, now, readonly, require,
    returned_value, transfer_tokens, u64,
)

ORACLE: Address = Address("7wzPJoUZCdZbCNkgxFrvfHJuzL8pRGFCMGiqEsnjJAJT")  # the address of your oracle program
ONE: i128 = 1_000_000_000  # prices and rates have nine decimals
LARGEST_LEVERAGE: i128 = 10
SMALLEST_MARGIN: i128 = 50  # a position ends if less than 1 / 50 of its value is left
REWARD: i128 = 200  # 1 / 200 of the value for who ends it


@account
class Market:
    admin: Address
    coin: Address
    safe: Address
    feed: Address  # coins for one unit, times ONE
    rate: u64  # at most this part of the value per second, times ONE
    pool: u64  # coins that can pay winners
    longs: u64  # units
    shorts: u64
    funding: i128  # what one long unit has paid since the beginning, times ONE
    updated_at: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("market", self.admin, self.coin, self.feed)

    def update(self, price: u64) -> None:
        """Longs pay shorts while there are more longs, and the other way."""
        passed = i128(now() - self.updated_at)
        self.updated_at = now()
        both = i128(self.longs) + i128(self.shorts)
        if both > 0:
            difference = i128(self.longs) - i128(self.shorts)
            rate = i128(self.rate) * difference // both
            self.funding += i128(price) * rate * passed // ONE

    def add(self, size: i64) -> None:
        if size > 0:
            self.longs += u64(size)
        else:
            self.shorts += u64(-size)

    def check_pool(self, price: u64) -> None:
        """The pool must be large enough for the bets of the larger side."""
        at_risk = i128(max(self.longs, self.shorts)) * i128(price) // ONE
        require(condition=at_risk <= i128(self.pool), message="the pool is too small for this")

    def subtract(self, size: i64) -> None:
        if size > 0:
            self.longs -= u64(size)
        else:
            self.shorts -= u64(-size)


@account
class Position:
    market: Address
    trader: Address
    size: i64  # units; negative for a bet that the price falls
    price: u64  # when it was opened
    margin: u64
    funding: i128  # of the market, when it was opened

    def seeds(self) -> tuple[Seed, ...]:
        return ("position", self.market, self.trader)

    def value(self, price: u64) -> i128:
        return i128(abs(self.size)) * i128(price) // ONE

    def worth(self, price: u64, funding: i128) -> i128:
        """What is left of the margin. ``//`` rounds down, so in favour of the
        pool, for gains and for losses."""
        gain = i128(self.size) * (i128(price) - i128(self.price))
        paid = i128(self.size) * (funding - self.funding)
        return i128(self.margin) + (gain - paid) // ONE


def price_of(oracle: Program, feed: AnyAccount, market: Market) -> u64:
    require(condition=feed.key == market.feed, message="wrong price feed")
    invoke(program=oracle, accounts=[readonly(feed)], data=discriminator("global:price"))
    return returned_value(program=oracle, type=u64)


@instruction
def create_market(
    admin: Payer, market: Init[Market], coin: Mint, feed: AnyAccount, safe: Mut[AnyAccount], rate: u64,
) -> None:
    require(condition=i128(rate) <= ONE // 86_400, message="at most the whole value in a day")
    market.admin = admin.key
    market.coin = coin.key
    market.feed = feed.key
    market.safe = safe.key
    market.rate = rate
    market.updated_at = now()
    create_token_account(payer=admin, account=safe, owner=market, mint=coin)


@instruction
def add_to_pool(admin: Signer, market: Mut[Market], safe: Mut[TokenAccount], source: Mut[TokenAccount], amount: u64) -> None:
    require(condition=market.admin == admin.key, message="only the admin")
    require(condition=safe.key == market.safe, message="wrong safe")
    market.pool += amount
    transfer_tokens(source=source, target=safe, authority=admin, amount=amount)


@instruction
def take_from_pool(
    admin: Signer, market: Mut[Market], safe: Mut[TokenAccount], target: Mut[TokenAccount], feed: AnyAccount,
    oracle: Annotated[Program, At(ORACLE)], amount: u64,
) -> None:
    require(condition=market.admin == admin.key, message="only the admin")
    require(condition=safe.key == market.safe, message="wrong safe")
    market.pool -= amount
    market.check_pool(price_of(oracle=oracle, feed=feed, market=market))
    transfer_tokens(source=safe, target=target, authority=market, amount=amount)


@instruction
def open_position(
    trader: Payer, market: Mut[Market], position: Init[Position], safe: Mut[TokenAccount], source: Mut[TokenAccount],
    feed: AnyAccount, oracle: Annotated[Program, At(ORACLE)], size: i64, margin: u64, worst_price: u64,
) -> None:
    require(condition=safe.key == market.safe, message="wrong safe")
    require(condition=size != 0, message="a position cannot be empty")
    price = price_of(oracle=oracle, feed=feed, market=market)
    require(condition=price <= worst_price if size > 0 else price >= worst_price, message="the price has changed")
    market.update(price)
    market.add(size)
    position.market = address_of(market)
    position.trader = trader.key
    position.size = size
    position.price = price
    position.margin = margin
    position.funding = market.funding
    value = position.value(price)
    require(condition=value > 0 and value <= i128(margin) * LARGEST_LEVERAGE, message="more margin is needed")
    market.check_pool(price)
    transfer_tokens(source=source, target=safe, authority=trader, amount=margin)


@instruction
def close_position(
    trader: Mut[Signer], market: Mut[Market], position: Mut[Position], safe: Mut[TokenAccount],
    target: Mut[TokenAccount], feed: AnyAccount, oracle: Annotated[Program, At(ORACLE)], at_least: u64,
) -> u64:
    require(condition=position.market == address_of(market) and position.trader == trader.key,
            message="not your position")
    require(condition=safe.key == market.safe, message="wrong safe")
    price = price_of(oracle=oracle, feed=feed, market=market)
    market.update(price)
    market.subtract(position.size)
    all_coins = market.pool + position.margin
    amount = u64(min(max(position.worth(price=price, funding=market.funding), 0), i128(all_coins)))
    require(condition=amount >= at_least, message="the price has changed")
    market.pool = all_coins - amount
    transfer_tokens(source=safe, target=target, authority=market, amount=amount)
    close_account(account=position, target=trader)
    return amount


@instruction
def liquidate(
    market: Mut[Market], position: Mut[Position], trader: Mut[AnyAccount], safe: Mut[TokenAccount],
    target: Mut[TokenAccount], feed: AnyAccount, oracle: Annotated[Program, At(ORACLE)],
) -> u64:
    """Anybody can end a position that has lost almost everything, before it
    loses more than its margin. Returns the reward, paid to ``target``."""
    require(condition=position.market == address_of(market) and position.trader == trader.key, message="wrong position")
    require(condition=safe.key == market.safe, message="wrong safe")
    price = price_of(oracle=oracle, feed=feed, market=market)
    market.update(price)
    market.subtract(position.size)
    value = position.value(price)
    worth = position.worth(price=price, funding=market.funding)
    require(condition=worth * SMALLEST_MARGIN < value, message="this position has enough margin")
    all_coins = market.pool + position.margin
    reward = u64(min(value // REWARD, i128(position.margin)))
    market.pool = all_coins - reward
    transfer_tokens(source=safe, target=target, authority=market, amount=reward)
    close_account(account=position, target=trader)
    return reward
