"""Tests for dca.py. It trades on swap.py, where one gold costs about 4 dollars."""

from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.addresses import TOKEN_PROGRAM
from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol, token_address

EXCHANGE = "4xAmuWLGqSBjFrQDkvRR1XXVJGvPpqgYHv1tvyVcNdhi"
ONE = 10**9
NOW = 1_800_000_000
DAY = 24 * 3600


@dataclass
class Saver:
    chain: LocalChain
    program: Program
    exchange: Program
    maker: Keypair
    alice: Keypair
    gold: Address
    dollar: Address
    pool: Address
    plan: Address

    def buy(self, keeper: Keypair | None = None, **changes: object) -> int:
        accounts = {"safe": token_address(owner=self.plan, mint=self.dollar),
                    "bought_to": token_address(owner=self.alice, mint=self.gold),
                    "pool": self.pool, "vault_in": token_address(owner=self.pool, mint=self.dollar),
                    "vault_out": token_address(owner=self.pool, mint=self.gold), "exchange": self.exchange.address,
                    **changes}
        returned = self.program.buy(keeper=keeper or self.maker, plan=self.plan, token_program=TOKEN_PROGRAM,
                                    **accounts).returned
        self.chain.advance(slots=1)
        assert isinstance(returned, int)
        return returned

    def trade(self, person: Keypair, amount: int) -> None:
        """Buys gold with dollars, which raises the price."""
        self.exchange.swap(trader=person, pool=self.pool, vault_in=token_address(owner=self.pool, mint=self.dollar),
                           vault_out=token_address(owner=self.pool, mint=self.gold),
                           source=token_address(owner=person, mint=self.dollar),
                           target=token_address(owner=person, mint=self.gold), amount=amount, at_least=0)


def open_pool(chain: LocalChain, exchange: Program, maker: Keypair, gold: Address, dollar: Address) -> Address:
    pool: Address = exchange.Pool.address(owner=maker, mint_a=gold, mint_b=dollar)
    exchange.create_pool(owner=maker, mint_a=gold, mint_b=dollar, vault_a=token_address(owner=pool, mint=gold),
                         vault_b=token_address(owner=pool, mint=dollar))
    return pool


@pytest.fixture
def saver(chain: LocalChain) -> Saver:
    """Alice buys gold for 1000 dollars on each of five days, for at most 4.5."""
    chain.set_time(NOW)
    folder = Path(__file__).parents[1]
    program, exchange = chain.load(folder / "dca.py"), chain.load(program=folder / "swap.py", address=EXCHANGE)
    maker, alice = chain.wallet(), chain.wallet()
    gold, dollar = chain.create_mint(maker), chain.create_mint(maker)
    pool = open_pool(chain=chain, exchange=exchange, maker=maker, gold=gold, dollar=dollar)
    chain.mint_tokens(mint=gold, owner=pool, authority=maker, amount=10**6)
    chain.mint_tokens(mint=dollar, owner=pool, authority=maker, amount=4 * 10**6)
    source = chain.mint_tokens(mint=dollar, owner=alice, authority=maker, amount=5000)
    bought_to = chain.create_token_account(payer=alice, owner=alice, mint=gold)
    plan = program.Plan.address(owner=alice, number=1)
    program.create(owner=alice, pool=pool, money=dollar, safe=token_address(owner=plan, mint=dollar), source=source,
                   bought_to=bought_to, number=1, amount=1000, purchases=5, highest_price=4 * ONE + ONE // 2,
                   period=DAY, fee=sol(0.01))
    return Saver(chain=chain, program=program, exchange=exchange, maker=maker, alice=alice, gold=gold, dollar=dollar,
                 pool=pool, plan=plan)


def test_five_days(saver: Saver) -> None:
    keeper, total = saver.chain.wallet(), 0
    for _ in range(5):
        total += saver.buy(keeper)
        with pytest.raises(expected_exception=TransactionFailed, match="not due yet"):
            saver.buy(keeper)
        saver.chain.advance(seconds=DAY, slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="nothing is left"):
        saver.buy(keeper)
    assert saver.chain.token_balance(mint=saver.gold, owner=saver.alice) == total == 1242
    assert saver.chain.balance(keeper.address) == sol(100.05)


def test_a_long_break(saver: Saver) -> None:
    saver.chain.advance(seconds=100 * DAY, slots=1)
    saver.buy()
    with pytest.raises(expected_exception=TransactionFailed, match="not due yet"):
        saver.buy()


def test_a_keeper_cannot_move_the_price(saver: Saver) -> None:
    mallory = saver.chain.wallet()
    saver.chain.mint_tokens(mint=saver.dollar, owner=mallory, authority=saver.maker, amount=10**6)
    saver.chain.create_token_account(payer=mallory, owner=mallory, mint=saver.gold)
    saver.trade(person=mallory, amount=500_000)
    with pytest.raises(expected_exception=TransactionFailed, match="the price has changed"):
        saver.buy(mallory)
    saver.program.change_price(owner=saver.alice, plan=saver.plan, highest_price=6 * ONE)
    saver.buy(mallory)


def test_cancel(saver: Saver) -> None:
    saver.buy()
    before = saver.chain.balance(saver.alice.address)
    accounts = {"plan": saver.plan, "safe": token_address(owner=saver.plan, mint=saver.dollar),
                "target": token_address(owner=saver.alice, mint=saver.dollar)}
    with pytest.raises(expected_exception=TransactionFailed, match="not your plan"):
        saver.program.cancel(owner=saver.maker, **accounts)
    saver.program.cancel(owner=saver.alice, **accounts)
    assert saver.chain.token_balance(mint=saver.dollar, owner=saver.alice) == 4000
    assert saver.chain.balance(saver.alice.address) - before > sol(0.04)  # the fees that nobody has earned
    assert saver.chain.account(saver.plan) is None


def test_attacks(saver: Saver) -> None:
    mallory = saver.chain.wallet()
    theirs = saver.chain.create_token_account(payer=mallory, owner=mallory, mint=saver.gold)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong token accounts"):
        saver.buy(keeper=mallory, bought_to=theirs)
    # A pool of their own, with a bad price.
    pool = open_pool(chain=saver.chain, exchange=saver.exchange, maker=mallory, gold=saver.gold, dollar=saver.dollar)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong pool"):
        saver.buy(keeper=mallory, pool=pool)
    with pytest.raises(TransactionFailed):  # another program instead of the exchange
        saver.buy(keeper=mallory, exchange=saver.program.address)
    with pytest.raises(expected_exception=TransactionFailed, match="not your plan"):
        saver.program.change_price(owner=mallory, plan=saver.plan, highest_price=10**12)


def test_rules_for_a_plan(saver: Saver) -> None:
    plan: Address = saver.program.Plan.address(owner=saver.alice, number=2)
    source = saver.chain.mint_tokens(mint=saver.dollar, owner=saver.alice, authority=saver.maker, amount=5000)

    def create(amount: int = 1000, purchases: int = 5, highest_price: int = ONE, period: int = 60) -> None:
        saver.program.create(
            owner=saver.alice, pool=saver.pool, money=saver.dollar, safe=token_address(owner=plan, mint=saver.dollar),
            source=source, bought_to=token_address(owner=saver.alice, mint=saver.gold), number=2, amount=amount,
            purchases=purchases, highest_price=highest_price, period=period, fee=0)

    for wrong in ({"amount": 0}, {"purchases": 0}, {"highest_price": 0}):
        with pytest.raises(expected_exception=TransactionFailed,
                           match="amount, purchases and price must be more than 0"):
            create(**wrong)
    with pytest.raises(expected_exception=TransactionFailed, match="at least a minute between two purchases"):
        create(period=59)
    create(period=60)


def test_the_price_cannot_become_0(saver: Saver) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="the price must be more than 0"):
        saver.program.change_price(owner=saver.alice, plan=saver.plan, highest_price=0)
