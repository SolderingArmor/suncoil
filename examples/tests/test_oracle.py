"""Tests for oracle.py: the median, old prices, and who may report."""

import random
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed


@pytest.fixture
def oracle(chain: LocalChain) -> Program:
    chain.set_time(1_800_000_000)
    return chain.load(Path(__file__).parents[1] / "oracle.py")


def new_feed(chain: LocalChain, oracle: Program, admin: Keypair, reporters: list[Keypair], needed: int) -> Address:
    oracle.create_feed(admin=admin, name="SOL/USD", max_age=60, needed=needed)
    feed: Address = oracle.Feed.address(admin=admin, name="SOL/USD")
    for reporter in reporters:
        oracle.add_reporter(admin=admin, feed=feed, reporter=reporter)
    return feed


def test_one_liar_changes_nothing(chain: LocalChain, oracle: Program) -> None:
    admin, reporters = chain.wallet(), [chain.wallet() for _ in range(3)]
    feed = new_feed(chain=chain, oracle=oracle, admin=admin, reporters=reporters, needed=2)
    with pytest.raises(expected_exception=TransactionFailed, match="not enough fresh prices"):
        oracle.price(feed=feed)
    for reporter, price in zip(reporters, (150, 152, 10**18)):
        oracle.report(reporter=reporter, feed=feed, price=price)
    assert oracle.price(feed=feed).returned == 152


def test_old_prices_do_not_count(chain: LocalChain, oracle: Program) -> None:
    admin, reporters = chain.wallet(), [chain.wallet() for _ in range(3)]
    feed = new_feed(chain=chain, oracle=oracle, admin=admin, reporters=reporters, needed=2)
    for reporter, price in zip(reporters, (100, 200, 300)):
        oracle.report(reporter=reporter, feed=feed, price=price)
        chain.advance(seconds=30, slots=1)
    assert oracle.price(feed=feed).returned == 200  # 100 is 90 seconds old
    chain.advance(seconds=1)
    with pytest.raises(expected_exception=TransactionFailed, match="not enough fresh prices"):
        oracle.price(feed=feed)


def test_the_median_of_random_prices(chain: LocalChain, oracle: Program) -> None:
    rng = random.Random(5)
    admin, reporters = chain.wallet(), [chain.wallet() for _ in range(15)]
    feed = new_feed(chain=chain, oracle=oracle, admin=admin, reporters=reporters, needed=1)
    prices: list[int] = []
    for reporter in reporters:
        prices.append(rng.choice([rng.randrange(start=1, stop=2**64), rng.randrange(start=1, stop=5)]))
        oracle.report(reporter=reporter, feed=feed, price=prices[-1])
        assert oracle.price(feed=feed).returned == sorted(prices)[(len(prices) - 1) // 2]
    with pytest.raises(expected_exception=TransactionFailed, match="list"):
        oracle.add_reporter(admin=admin, feed=feed, reporter=Keypair())


def test_who_may_do_what(chain: LocalChain, oracle: Program) -> None:
    admin, alice, mallory = chain.wallet(), chain.wallet(), chain.wallet()
    feed = new_feed(chain=chain, oracle=oracle, admin=admin, reporters=[alice], needed=1)
    with pytest.raises(expected_exception=TransactionFailed, match="not a reporter"):
        oracle.report(reporter=mallory, feed=feed, price=1)
    with pytest.raises(expected_exception=TransactionFailed, match="only the admin"):
        oracle.add_reporter(admin=mallory, feed=feed, reporter=mallory)
    with pytest.raises(expected_exception=TransactionFailed, match="is a reporter already"):
        oracle.add_reporter(admin=admin, feed=feed, reporter=alice)
    oracle.report(reporter=alice, feed=feed, price=7)
    oracle.remove_reporter(admin=admin, feed=feed, reporter=alice)
    with pytest.raises(expected_exception=TransactionFailed, match="not enough fresh prices"):
        oracle.price(feed=feed)


def test_limits_and_prices_are_more_than_0(chain: LocalChain, oracle: Program) -> None:
    admin, reporter = chain.wallet(), chain.wallet()
    for max_age, needed in ((0, 1), (-1, 1), (60, 0)):
        with pytest.raises(expected_exception=TransactionFailed, match="both limits must be more than 0"):
            oracle.create_feed(admin=admin, name="SOL/USD", max_age=max_age, needed=needed)
    feed = new_feed(chain=chain, oracle=oracle, admin=admin, reporters=[reporter], needed=1)
    with pytest.raises(expected_exception=TransactionFailed, match="a price cannot be 0"):
        oracle.report(reporter=reporter, feed=feed, price=0)
