"""Tests for lending.py: interest, liquidations, and attacks on the pool. The
prices come from oracle.py, which runs next to it."""

import random
from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, Record, TransactionFailed, token_address

ORACLE = "7wzPJoUZCdZbCNkgxFrvfHJuzL8pRGFCMGiqEsnjJAJT"
ONE = 10**9
YEAR = 365 * 24 * 3600


@dataclass
class Bank:
    """A pool that lends dollars against gold, and short ways to use it."""

    chain: LocalChain
    program: Program
    oracle: Program
    admin: Keypair
    dollar: Address
    gold: Address
    feed: Address
    pool: Address

    @property
    def state(self) -> Record:
        state: Record = self.program.Pool.at(self.pool)
        return state

    def person(self, dollars: int = 0, gold: int = 0) -> Keypair:
        person = self.chain.wallet()
        self.chain.mint_tokens(self.dollar, person, self.admin, dollars)
        self.chain.mint_tokens(self.gold, person, self.admin, gold)
        return person

    def set_price(self, price: float) -> None:
        self.oracle.report(reporter=self.admin, feed=self.feed, price=int(price * ONE))
        self.chain.advance(slots=1)

    def dollars(self, person: Keypair) -> int:
        return self.chain.token_balance(self.dollar, person)

    def loan(self, person: Keypair) -> Address:
        address: Address = self.program.Loan.address(pool=self.pool, borrower=person)
        return address

    def lend(self, person: Keypair, amount: int) -> None:
        self.program.lend(lender=person, pool=self.pool, pot=self.state.pot, amount=amount,
                          source=token_address(person, self.dollar))

    def withdraw(self, person: Keypair, shares: int | None = None) -> int:
        deposit = self.program.Deposit.address(pool=self.pool, lender=person)
        shares = self.program.Deposit.at(deposit).shares if shares is None else shares
        returned = self.program.withdraw(lender=person, pool=self.pool, deposit=deposit, pot=self.state.pot,
                                         target=token_address(person, self.dollar), shares=shares).returned
        assert isinstance(returned, int)
        return returned

    def lock(self, person: Keypair, amount: int) -> None:
        self.program.lock(borrower=person, pool=self.pool, locked=self.state.locked, amount=amount,
                          source=token_address(person, self.gold))

    def unlock(self, person: Keypair, amount: int, **changes: Address) -> None:
        self.program.unlock(borrower=person, pool=self.pool, loan=self.loan(person), locked=self.state.locked,
                            target=token_address(person, self.gold), amount=amount, **{"feed": self.feed, **changes})

    def borrow(self, person: Keypair, amount: int, **changes: Address) -> None:
        accounts = {"feed": self.feed, "loan": self.loan(person), **changes}
        self.program.borrow(borrower=person, pool=self.pool, pot=self.state.pot, amount=amount,
                            target=token_address(person, self.dollar), **accounts)

    def repay(self, person: Keypair, at_most: int) -> None:
        self.program.repay(payer=person, pool=self.pool, loan=self.loan(person), pot=self.state.pot,
                           source=token_address(person, self.dollar), at_most=at_most)

    def liquidate(self, person: Keypair, borrower: Keypair, at_most: int, at_least: int = 0) -> int:
        state = self.state
        returned = self.program.liquidate(
            liquidator=person, pool=self.pool, loan=self.loan(borrower), pot=state.pot, locked=state.locked,
            source=token_address(person, self.dollar), target=token_address(person, self.gold), feed=self.feed,
            at_most=at_most, at_least=at_least).returned
        assert isinstance(returned, int)
        return returned


@pytest.fixture
def bank(chain: LocalChain) -> Bank:
    return open_bank(chain, rate=0)


def open_bank(chain: LocalChain, rate: int) -> Bank:
    chain.set_time(1_800_000_000)
    folder = Path(__file__).parents[1]
    oracle, program = chain.load(folder / "oracle.py", ORACLE), chain.load(folder / "lending.py")
    admin = chain.wallet()
    dollar, gold = chain.create_mint(admin), chain.create_mint(admin)
    oracle.create_feed(admin=admin, name="gold", max_age=10 * YEAR, needed=1)
    feed = oracle.Feed.address(admin=admin, name="gold")
    oracle.add_reporter(admin=admin, feed=feed, reporter=admin)
    pool = program.Pool.address(admin=admin, loan_mint=dollar, collateral_mint=gold)
    program.create_pool(admin=admin, loan_mint=dollar, collateral_mint=gold, pot=token_address(pool, dollar),
                        locked=token_address(pool, gold), feed=feed, rate=rate)
    bank = Bank(chain, program, oracle, admin, dollar, gold, feed, pool)
    bank.set_price(2)
    return bank


def test_borrow_and_repay(bank: Bank) -> None:
    lender, alice = bank.person(dollars=10_000), bank.person(gold=1000)
    bank.lend(lender, 10_000)
    bank.lock(alice, 1000)  # worth 2000
    with pytest.raises(TransactionFailed, match="lock more collateral"):
        bank.borrow(alice, 1501)
    bank.borrow(alice, 1500)
    with pytest.raises(TransactionFailed, match="the loan needs this collateral"):
        bank.unlock(alice, 1)
    with pytest.raises(TransactionFailed, match="too much is lent out"):
        bank.withdraw(lender)
    bank.repay(alice, 750)
    bank.unlock(alice, 500)
    bank.repay(alice, 10**9)
    bank.unlock(alice, 500)
    assert (bank.dollars(alice), bank.chain.token_balance(bank.gold, alice)) == (0, 1000)
    assert bank.withdraw(lender) == 10_000
    assert bank.state.debt == bank.state.debt_shares == 0


def test_interest_goes_to_the_lenders(chain: LocalChain) -> None:
    bank = open_bank(chain, rate=ONE // 10 // YEAR)  # a little less than 10 % in a year
    first, second, alice = bank.person(dollars=10**6), bank.person(dollars=10**6), bank.person(10**6, gold=10**6)
    bank.lend(first, 10**6)
    bank.lock(alice, 10**6)
    bank.borrow(alice, 10**6)
    chain.advance(seconds=YEAR, slots=1)
    bank.lend(second, 10**6)  # gets nothing of the interest so far
    owed = bank.state.debt
    assert 1_090_000 < owed < 1_100_000
    bank.repay(alice, 2 * 10**6)
    assert bank.dollars(alice) == 2 * 10**6 - owed
    assert bank.withdraw(second) in range(10**6 - 3, 10**6 + 1)
    assert owed - 100 < bank.withdraw(first) <= owed


def test_liquidation(bank: Bank) -> None:
    lender, alice, keeper = bank.person(dollars=10_000), bank.person(gold=1000), bank.person(dollars=10_000)
    bank.lend(lender, 10_000)
    bank.lock(alice, 1000)
    bank.borrow(alice, 1500)
    bank.set_price(1.9)
    with pytest.raises(TransactionFailed, match="this loan is covered"):
        bank.liquidate(keeper, alice, 100)
    bank.set_price(1.8)
    with pytest.raises(TransactionFailed, match="the price has changed"):
        bank.liquidate(keeper, alice, 180, at_least=106)
    assert bank.liquidate(keeper, alice, 180) == 105  # 5 % more than 100 gold
    bank.liquidate(keeper, alice, 10**9)  # at most half of the rest
    assert bank.dollars(keeper) == 10_000 - 180 - 660
    with pytest.raises(TransactionFailed, match="this loan is covered"):
        bank.liquidate(keeper, alice, 1)


def test_lenders_share_a_loss(bank: Bank) -> None:
    lenders = [bank.person(dollars=1000), bank.person(dollars=1000)]
    alice, keeper = bank.person(gold=1000), bank.person(dollars=10_000)
    for lender in lenders:
        bank.lend(lender, 1000)
    bank.lock(alice, 1000)
    bank.borrow(alice, 1500)
    bank.set_price(0.5)  # 500 for a loan of 1500
    assert bank.liquidate(keeper, alice, 477) == 1000
    assert bank.state.debt == 0
    assert [bank.withdraw(lender) for lender in lenders] == [488, 489]  # what is left: 500 + 477


def test_first_deposit_attack(bank: Bank) -> None:
    """One share, then a large gift to the pool: the next lender must not lose."""
    mallory, victim = bank.person(dollars=10**6), bank.person(dollars=1000)
    bank.lend(mallory, 1)
    bank.chain.mint_tokens(bank.dollar, bank.pool, bank.admin, 10**6)  # does not count
    bank.lend(victim, 1000)
    assert bank.withdraw(victim) >= 999


def test_wrong_accounts(bank: Bank) -> None:
    lender, alice, mallory = bank.person(dollars=1000), bank.person(gold=1000), bank.person(gold=1)
    bank.lend(lender, 1000)
    bank.lock(alice, 1000)
    bank.lock(mallory, 1)
    with pytest.raises(TransactionFailed, match="not your loan"):
        bank.borrow(mallory, 100, loan=bank.loan(alice))
    # A feed of the same oracle, but of somebody else.
    bank.oracle.create_feed(admin=mallory, name="gold", max_age=100, needed=1)
    fake = bank.oracle.Feed.address(admin=mallory, name="gold")
    bank.oracle.add_reporter(admin=mallory, feed=fake, reporter=mallory)
    bank.oracle.report(reporter=mallory, feed=fake, price=2**60)
    with pytest.raises(TransactionFailed, match="wrong price feed"):
        bank.borrow(mallory, 100, feed=fake)
    with pytest.raises(TransactionFailed, match="account `oracle`"):
        bank.program.borrow(borrower=mallory, pool=bank.pool, pot=bank.state.pot, amount=1, loan=bank.loan(mallory),
                            target=token_address(mallory, bank.dollar), feed=bank.feed, oracle=bank.program.address)


def test_random_use_loses_no_money(chain: LocalChain) -> None:
    """Whatever people do, the pool has the tokens that it counts, and
    everybody can leave in the end."""
    rng = random.Random(11)
    bank = open_bank(chain, rate=30)
    people = [bank.person(dollars=10**6, gold=10**6) for _ in range(4)]
    for person in people:
        bank.lend(person, 1000)
        bank.lock(person, 1000)
    worked = 0
    for _ in range(300):
        person, amount = rng.choice(people), rng.choice([1, 7, 100, 999, 5000, 40_000])
        action = rng.randrange(8)
        chain.advance(seconds=rng.randrange(100_000), slots=1)
        try:
            if action == 0:
                bank.lend(person, amount)
            elif action == 1:
                bank.withdraw(person, amount * 1000)
            elif action == 2:
                bank.lock(person, amount)
            elif action == 3:
                bank.unlock(person, amount)
            elif action <= 5:
                bank.borrow(person, amount)
            elif action == 6:
                bank.repay(person, amount)
            else:
                bank.set_price(rng.uniform(1.5, 2.5))
                bank.liquidate(person, rng.choice(people), amount)
            worked += 1
        except TransactionFailed as failure:
            assert failure.code is not None and failure.code >= 6000 or "arithmetic overflow" in str(failure) \
                or "too small" in str(failure) or "not enough" in str(failure), failure
        state = bank.state
        assert chain.token_account(state.pot).amount == state.cash
        loans = [bank.program.Loan.at(bank.loan(p)) for p in people]
        assert chain.token_account(state.locked).amount == sum(loan.collateral for loan in loans)
        assert state.debt_shares == sum(loan.debt_shares for loan in loans)
    assert worked > 100
    for person in people:
        bank.repay(person, 10**6)
    for person in people:
        bank.withdraw(person)
        bank.unlock(person, bank.program.Loan.at(bank.loan(person)).collateral)
    assert bank.state.shares == bank.state.debt == 0
    assert bank.state.cash < 1000  # what rounding left


def test_a_loan_belongs_to_its_pool(bank: Bank) -> None:
    alice, mallory = bank.person(gold=100), bank.person(dollars=1000)
    bank.lend(mallory, 1000)
    bank.lock(alice, 100)
    bank.borrow(alice, 10)
    pool = bank.program.Pool.address(admin=mallory, loan_mint=bank.dollar, collateral_mint=bank.gold)
    bank.program.create_pool(admin=mallory, loan_mint=bank.dollar, collateral_mint=bank.gold, pot=token_address(pool, bank.dollar),
                             locked=token_address(pool, bank.gold), feed=bank.feed, rate=0)
    with pytest.raises(TransactionFailed, match="loan of another pool"):
        bank.program.liquidate(
            liquidator=mallory, pool=pool, loan=bank.loan(alice), pot=token_address(pool, bank.dollar),
            locked=token_address(pool, bank.gold), source=token_address(mallory, bank.dollar),
            target=token_address(alice, bank.gold), feed=bank.feed, at_most=5, at_least=0)


def test_rules_for_a_new_pool(bank: Bank) -> None:
    admin = bank.chain.wallet()

    def create(collateral_mint: Address, rate: int) -> None:
        pool: Address = bank.program.Pool.address(admin=admin, loan_mint=bank.dollar, collateral_mint=collateral_mint)
        bank.program.create_pool(
            admin=admin, loan_mint=bank.dollar, collateral_mint=collateral_mint, feed=bank.feed, rate=rate,
            pot=token_address(owner=pool, mint=bank.dollar), locked=token_address(owner=pool, mint=collateral_mint))

    with pytest.raises(TransactionFailed, match="two different tokens are needed"):
        create(collateral_mint=bank.dollar, rate=0)
    with pytest.raises(TransactionFailed, match="more than 0.0001 % in a second"):
        create(collateral_mint=bank.gold, rate=1000)
    create(collateral_mint=bank.gold, rate=999)


def test_a_deposit_of_nothing(bank: Bank) -> None:
    lender = bank.person(dollars=1)
    with pytest.raises(TransactionFailed, match="too little"):
        bank.lend(person=lender, amount=0)
    bank.lend(person=lender, amount=1)


def test_borrowing_what_is_in_the_pot(bank: Bank) -> None:
    lender, alice = bank.person(dollars=1000), bank.person(gold=1000)
    bank.lend(person=lender, amount=1000)
    bank.lock(person=alice, amount=1000)  # enough for 1500
    for amount in (0, 1001):
        with pytest.raises(TransactionFailed, match="the pot does not have that much"):
            bank.borrow(person=alice, amount=amount)
    bank.borrow(person=alice, amount=1000)
