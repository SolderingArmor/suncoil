"""Tests for perpetuals.py: gains, losses, funding, and attacks on the pool.
The prices come from oracle.py, which runs next to it."""

import random
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, Record, TransactionFailed, token_address

ORACLE = "7wzPJoUZCdZbCNkgxFrvfHJuzL8pRGFCMGiqEsnjJAJT"
ONE = 10**9


@dataclass
class Exchange:
    chain: LocalChain
    program: Program
    oracle: Program
    admin: Keypair
    coin: Address
    feed: Address
    market: Address

    @property
    def state(self) -> Record:
        state: Record = self.program.Market.at(self.market)
        return state

    def coins(self, person: Keypair) -> int:
        return self.chain.token_balance(self.coin, person)

    def person(self, coins: int) -> Keypair:
        person = self.chain.wallet()
        self.chain.mint_tokens(self.coin, person, self.admin, coins)
        return person

    def set_price(self, price: float) -> None:
        self.oracle.report(reporter=self.admin, feed=self.feed, price=int(price * ONE))
        self.chain.advance(slots=1)

    def accounts(self, **changes: Address) -> dict[str, Address]:
        return {"market": self.market, "safe": self.state.safe, "feed": self.feed, **changes}

    def open(self, person: Keypair, size: int, margin: int, worst_price: float | None = None, **changes: Address) -> None:
        worst = worst_price if worst_price is not None else (10**6 if size > 0 else 0)
        self.program.open_position(trader=person, source=token_address(person, self.coin), size=size, margin=margin,
                                   worst_price=int(worst * ONE), **self.accounts(**changes))
        self.chain.advance(slots=1)

    def position(self, person: Keypair) -> Address:
        address: Address = self.program.Position.address(market=self.market, trader=person)
        return address

    def close(self, person: Keypair, at_least: int = 0, **changes: Address) -> int:
        amount = self.program.close_position(
            trader=person, position=self.position(person), target=token_address(person, self.coin), at_least=at_least,
            **self.accounts(**changes)).returned
        self.chain.advance(slots=1)
        assert isinstance(amount, int)
        return amount

    def liquidate(self, person: Keypair, trader: Keypair) -> int:
        amount = self.program.liquidate(trader=trader.address, position=self.position(trader),
                                        target=token_address(person, self.coin), **self.accounts()).returned
        self.chain.advance(slots=1)
        assert isinstance(amount, int)
        return amount

    def take(self, admin: Keypair, amount: int) -> None:
        self.program.take_from_pool(admin=admin, target=token_address(admin, self.coin), amount=amount, **self.accounts())


def open_exchange(chain: LocalChain, rate: int) -> Exchange:
    chain.set_time(1_800_000_000)
    folder = Path(__file__).parents[1]
    oracle, program = chain.load(folder / "oracle.py", ORACLE), chain.load(folder / "perpetuals.py")
    admin = chain.wallet()
    coin = chain.create_mint(admin)
    chain.mint_tokens(coin, admin, admin, 100_000)
    oracle.create_feed(admin=admin, name="SOL", max_age=10**9, needed=1)
    feed = oracle.Feed.address(admin=admin, name="SOL")
    oracle.add_reporter(admin=admin, feed=feed, reporter=admin)
    market = program.Market.address(admin=admin, coin=coin, feed=feed)
    safe = token_address(market, coin)
    program.create_market(admin=admin, coin=coin, feed=feed, safe=safe, rate=rate)
    program.add_to_pool(admin=admin, market=market, safe=safe, source=token_address(admin, coin), amount=100_000)
    exchange = Exchange(chain, program, oracle, admin, coin, feed, market)
    exchange.set_price(100)
    return exchange


@pytest.fixture
def exchange(chain: LocalChain) -> Exchange:
    return open_exchange(chain, rate=0)


@pytest.mark.parametrize("size, price, expected", [
    (100, 105, 1500), (100, 95, 500), (-100, 95, 1500), (-100, 105, 500), (100, 80, 0), (100, 10_000, 101_000),
])
def test_gains_and_losses(exchange: Exchange, size: int, price: int, expected: int) -> None:
    """1000 coins hold 100 units for 100 each: ten times the money. A loss is
    at most the margin, and a gain at most the pool."""
    alice = exchange.person(1000)
    exchange.open(alice, size, 1000)
    exchange.set_price(price)
    with pytest.raises(TransactionFailed, match="the price has changed"):
        exchange.close(alice, at_least=expected + 1)
    assert exchange.close(alice) == exchange.coins(alice) == expected
    state = exchange.state
    assert (state.longs, state.shorts, state.pool) == (0, 0, 101_000 - expected)


def test_limits(exchange: Exchange) -> None:
    alice, whale, mallory = exchange.person(1000), exchange.person(10**6), exchange.person(0)
    with pytest.raises(TransactionFailed, match="more margin"):
        exchange.open(alice, 101, 1000)
    with pytest.raises(TransactionFailed, match="the price has changed"):
        exchange.open(alice, 10, 1000, worst_price=99)
    with pytest.raises(TransactionFailed, match="the price has changed"):
        exchange.open(alice, -10, 1000, worst_price=101)
    with pytest.raises(TransactionFailed, match="cannot be empty"):
        exchange.open(alice, 0, 1000)
    with pytest.raises(TransactionFailed):  # the smallest number has no positive one
        exchange.open(alice, -(2**63), 1000)
    with pytest.raises(TransactionFailed, match="the pool is too small"):
        exchange.open(whale, 1001, 10**6)
    exchange.open(whale, 900, 10**6)
    with pytest.raises(TransactionFailed, match="the pool is too small"):
        exchange.take(exchange.admin, 10_001)
    exchange.take(exchange.admin, 10_000)
    with pytest.raises(TransactionFailed, match="only the admin"):
        exchange.take(mallory, 1)


def test_forged_accounts(exchange: Exchange) -> None:
    alice, mallory = exchange.person(1000), exchange.person(1000)
    exchange.oracle.create_feed(admin=mallory, name="SOL", max_age=10**9, needed=1)
    feed = exchange.oracle.Feed.address(admin=mallory, name="SOL")
    with pytest.raises(TransactionFailed, match="wrong price feed"):
        exchange.open(mallory, 10, 1000, feed=feed)
    with pytest.raises(TransactionFailed, match="wrong safe"):
        exchange.open(mallory, 10, 1000, safe=token_address(alice, exchange.coin))
    exchange.open(alice, 10, 1000)
    with pytest.raises(TransactionFailed, match="not your position"):
        exchange.program.close_position(trader=mallory, position=exchange.position(alice), at_least=0,
                                        target=token_address(mallory, exchange.coin), **exchange.accounts())


def test_liquidation(exchange: Exchange) -> None:
    alice, bob = exchange.person(1000), exchange.person(0)
    exchange.open(alice, 100, 1000)
    exchange.set_price(92)  # 200 are left, 2 % would be 184
    with pytest.raises(TransactionFailed, match="enough margin"):
        exchange.liquidate(bob, alice)
    exchange.set_price(91.5)  # 150 are left
    # Giving the wallet to another program does not help Alice.
    wallet = exchange.chain.account(alice.address)
    assert wallet is not None
    exchange.chain.set_account(alice.address, replace(wallet, owner=exchange.program.address))
    assert exchange.liquidate(bob, alice) == exchange.coins(bob) == 45
    assert exchange.state.pool == 100_000 + 1000 - 45
    with pytest.raises(TransactionFailed):
        exchange.close(alice)


def test_the_larger_side_pays(chain: LocalChain) -> None:
    exchange = open_exchange(chain, rate=1000)  # 0.0001 % per second
    alice, bob = exchange.person(10_000), exchange.person(10_000)
    exchange.open(alice, 300, 10_000)
    exchange.open(bob, -100, 10_000)
    chain.advance(seconds=10_000)  # half of the rate, as 3/4 are long and 1/4 is short: 0.5 % of 100
    exchange.set_price(100)
    assert exchange.close(alice) == 10_000 - 150
    assert exchange.close(bob) == 10_000 + 50


def test_random_trades_keep_every_coin(chain: LocalChain) -> None:
    exchange = open_exchange(chain, rate=5000)
    rng = random.Random(8)
    people = [exchange.person(10_000) for _ in range(4)]
    margins: dict[int, int] = {}
    price = 100.0
    for _ in range(60):
        number = rng.randrange(4)
        person = people[number]
        chain.advance(seconds=rng.randrange(500))
        if number in margins:
            try:
                exchange.liquidate(exchange.admin, person)
            except TransactionFailed as failure:
                assert "enough margin" in str(failure)
                exchange.close(person)
            del margins[number]
        elif exchange.coins(person) > 100:
            margin = rng.randrange(100, exchange.coins(person) + 1)
            size = int(margin * rng.uniform(1, 9) / price)
            exchange.open(person, rng.choice([-size, size]), margin)
            margins[number] = margin
        price *= rng.uniform(0.93, 1.07)
        exchange.set_price(price)
        state = exchange.state
        assert chain.token_account(state.safe).amount == state.pool + sum(margins.values())
    for number in margins:
        exchange.close(people[number])
    assert exchange.coins(exchange.admin) + sum(map(exchange.coins, people)) + exchange.state.pool == 140_000


def test_only_the_admin_fills_the_pool(exchange: Exchange) -> None:
    mallory = exchange.person(100)
    with pytest.raises(TransactionFailed, match="only the admin"):
        exchange.program.add_to_pool(admin=mallory, market=exchange.market, safe=exchange.state.safe,
                                     source=token_address(mallory, exchange.coin), amount=1)


def test_the_highest_rate(exchange: Exchange) -> None:
    admin, highest_rate = exchange.chain.wallet(), ONE // 86_400
    market: Address = exchange.program.Market.address(admin=admin, coin=exchange.coin, feed=exchange.feed)
    accounts = {"coin": exchange.coin, "feed": exchange.feed, "safe": token_address(owner=market, mint=exchange.coin)}
    with pytest.raises(TransactionFailed, match="at most the whole value in a day"):
        exchange.program.create_market(admin=admin, rate=highest_rate + 1, **accounts)
    exchange.program.create_market(admin=admin, rate=highest_rate, **accounts)
