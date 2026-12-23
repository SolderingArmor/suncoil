"""Loans against collateral. Lenders share one pot, which earns interest.
Borrowers lock another token that is worth more than their loan. If its price
falls too far, anybody may repay a part and take collateral for it, with a
bonus. Prices come from the program in oracle.py."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, At, Init, InitIfNeeded, Mint, Mut, Payer, Program, Seed, Signer, TokenAccount, account,
    address_of, create_token_account, discriminator, i64, instruction, invoke, mul_div, mul_div_up, now, readonly,
    require, returned_value, transfer_tokens, u64, u128,
)

ORACLE: Address = Address("7wzPJoUZCdZbCNkgxFrvfHJuzL8pRGFCMGiqEsnjJAJT")  # the address of your oracle program
ONE: u64 = 1_000_000_000  # prices and rates have nine decimals
BORROW_LIMIT: u64 = 75  # percent of the collateral's value
LIQUIDATION_LIMIT: u64 = 80
BONUS: u64 = 5
# A pot that starts with a few shares and one unit that belong to nobody: the
# first lender cannot make shares so expensive that others get none.
FREE_SHARES: u128 = 1_000
FREE_UNITS: u128 = 1


@account
class Pool:
    admin: Address
    loan_mint: Address
    collateral_mint: Address
    pot: Address  # token accounts of the pool
    locked: Address
    feed: Address  # loan units for one collateral unit, times ONE
    rate: u64  # interest per second, times ONE
    updated_at: i64
    cash: u64  # in the pot
    debt: u128  # of all borrowers, with interest
    debt_shares: u128
    shares: u128  # of all lenders

    def seeds(self) -> tuple[Seed, ...]:
        return ("pool", self.admin, self.loan_mint, self.collateral_mint)

    def add_interest(self) -> None:
        passed = u128(now() - self.updated_at)
        self.debt += mul_div_up(a=self.debt, b=u128(self.rate) * passed, divisor=u128(ONE))
        self.updated_at = now()

    def units(self) -> u128:
        """What all lenders own together."""
        return u128(self.cash) + self.debt + FREE_UNITS

    def debt_of(self, shares: u128) -> u64:
        """What a borrower owes, rounded up."""
        return 0 if shares == 0 else u64(mul_div_up(a=shares, b=self.debt, divisor=self.debt_shares))

    def take_back(self, loan_shares: u128, amount: u64) -> u128:
        """Counts a repaid ``amount``. Returns the shares that it pays off."""
        owed = self.debt_of(loan_shares)
        shares = loan_shares if amount == owed else mul_div(a=u128(amount), b=self.debt_shares, divisor=self.debt)
        self.debt_shares -= shares
        # Rounding can leave a unit of debt that nobody owes.
        self.debt = 0 if self.debt_shares == 0 else self.debt - min(self.debt, u128(amount))
        self.cash += amount
        return shares


@account
class Deposit:
    pool: Address
    lender: Address
    shares: u128

    def seeds(self) -> tuple[Seed, ...]:
        return ("deposit", self.pool, self.lender)


@account
class Loan:
    pool: Address
    borrower: Address
    collateral: u64
    debt_shares: u128

    def seeds(self) -> tuple[Seed, ...]:
        return ("loan", self.pool, self.borrower)


def price_of(oracle: Program, feed: AnyAccount, pool: Pool) -> u64:
    require(condition=feed.key == pool.feed, message="wrong price feed")
    invoke(program=oracle, accounts=[readonly(feed)], data=discriminator("global:price"))
    return returned_value(program=oracle, type=u64)


def is_covered(owed: u64, collateral: u64, price: u64, percent: u64) -> bool:
    value = mul_div(a=u128(collateral), b=u128(price), divisor=u128(ONE))
    return u128(owed) * 100 <= value * u128(percent)


@instruction
def create_pool(
    admin: Payer, pool: Init[Pool], loan_mint: Mint, collateral_mint: Mint, pot: Mut[AnyAccount],
    locked: Mut[AnyAccount], feed: Address, rate: u64,
) -> None:
    require(condition=loan_mint.key != collateral_mint.key, message="two different tokens are needed")
    require(condition=rate < ONE // 1_000_000, message="that would be more than 0.0001 % in a second")
    pool.admin = admin.key
    pool.loan_mint = loan_mint.key
    pool.collateral_mint = collateral_mint.key
    pool.pot = pot.key
    pool.locked = locked.key
    pool.feed = feed
    pool.rate = rate
    pool.updated_at = now()
    create_token_account(payer=admin, account=pot, owner=pool, mint=loan_mint)
    create_token_account(payer=admin, account=locked, owner=pool, mint=collateral_mint)


@instruction
def lend(
    lender: Payer, pool: Mut[Pool], deposit: InitIfNeeded[Deposit], pot: Mut[TokenAccount],
    source: Mut[TokenAccount], amount: u64,
) -> None:
    require(condition=pot.key == pool.pot, message="wrong pot")
    pool.add_interest()
    shares = mul_div(a=u128(amount), b=pool.shares + FREE_SHARES, divisor=pool.units())
    require(condition=shares > 0, message="too little")
    deposit.pool = address_of(pool)
    deposit.lender = lender.key
    deposit.shares += shares
    pool.shares += shares
    pool.cash += amount
    transfer_tokens(source=source, target=pot, authority=lender, amount=amount)


@instruction
def withdraw(
    lender: Signer, pool: Mut[Pool], deposit: Mut[Deposit], pot: Mut[TokenAccount], target: Mut[TokenAccount],
    shares: u128,
) -> u64:
    """Returns what the shares were worth."""
    require(condition=deposit.pool == address_of(pool) and deposit.lender == lender.key, message="not your deposit")
    require(condition=pot.key == pool.pot, message="wrong pot")
    pool.add_interest()
    amount = u64(mul_div(a=shares, b=pool.units(), divisor=pool.shares + FREE_SHARES))
    require(condition=amount <= pool.cash, message="too much is lent out; try less, or later")
    deposit.shares -= shares
    pool.shares -= shares
    pool.cash -= amount
    transfer_tokens(source=pot, target=target, authority=pool, amount=amount)
    return amount


@instruction
def lock(
    borrower: Payer, pool: Pool, loan: InitIfNeeded[Loan], locked: Mut[TokenAccount], source: Mut[TokenAccount],
    amount: u64,
) -> None:
    require(condition=locked.key == pool.locked, message="wrong account for collateral")
    loan.pool = address_of(pool)
    loan.borrower = borrower.key
    loan.collateral += amount
    transfer_tokens(source=source, target=locked, authority=borrower, amount=amount)


@instruction
def unlock(
    borrower: Signer, pool: Mut[Pool], loan: Mut[Loan], locked: Mut[TokenAccount], target: Mut[TokenAccount],
    feed: AnyAccount, oracle: Annotated[Program, At(ORACLE)], amount: u64,
) -> None:
    require(condition=loan.pool == address_of(pool) and loan.borrower == borrower.key, message="not your loan")
    require(condition=locked.key == pool.locked, message="wrong account for collateral")
    pool.add_interest()
    loan.collateral -= amount
    owed = pool.debt_of(loan.debt_shares)
    if owed > 0:
        price = price_of(oracle=oracle, feed=feed, pool=pool)
        require(condition=is_covered(owed=owed, collateral=loan.collateral, price=price, percent=BORROW_LIMIT),
                message="the loan needs this collateral")
    transfer_tokens(source=locked, target=target, authority=pool, amount=amount)


@instruction
def borrow(
    borrower: Signer, pool: Mut[Pool], loan: Mut[Loan], pot: Mut[TokenAccount], target: Mut[TokenAccount],
    feed: AnyAccount, oracle: Annotated[Program, At(ORACLE)], amount: u64,
) -> None:
    require(condition=loan.pool == address_of(pool) and loan.borrower == borrower.key, message="not your loan")
    require(condition=pot.key == pool.pot, message="wrong pot")
    require(condition=amount > 0 and amount <= pool.cash, message="the pot does not have that much")
    pool.add_interest()
    shares = u128(amount) if pool.debt == 0 else mul_div_up(a=u128(amount), b=pool.debt_shares, divisor=pool.debt)
    pool.debt += u128(amount)
    pool.debt_shares += shares
    pool.cash -= amount
    loan.debt_shares += shares
    price = price_of(oracle=oracle, feed=feed, pool=pool)
    require(condition=is_covered(owed=pool.debt_of(loan.debt_shares), collateral=loan.collateral, price=price,
                                 percent=BORROW_LIMIT), message="lock more collateral")
    transfer_tokens(source=pot, target=target, authority=pool, amount=amount)


@instruction
def repay(
    payer: Signer, pool: Mut[Pool], loan: Mut[Loan], pot: Mut[TokenAccount], source: Mut[TokenAccount], at_most: u64,
) -> u64:
    """Repays ``at_most``, or all if less is owed. Anybody may pay."""
    require(condition=loan.pool == address_of(pool), message="loan of another pool")
    require(condition=pot.key == pool.pot, message="wrong pot")
    pool.add_interest()
    amount = min(at_most, pool.debt_of(loan.debt_shares))
    loan.debt_shares -= pool.take_back(loan_shares=loan.debt_shares, amount=amount)
    transfer_tokens(source=source, target=pot, authority=payer, amount=amount)
    return amount


@instruction
def liquidate(
    liquidator: Signer, pool: Mut[Pool], loan: Mut[Loan], pot: Mut[TokenAccount], locked: Mut[TokenAccount],
    source: Mut[TokenAccount], target: Mut[TokenAccount], feed: AnyAccount,
    oracle: Annotated[Program, At(ORACLE)], at_most: u64, at_least: u64,
) -> u64:
    """Repays up to half of a loan that is not covered any more, and takes
    collateral of the same value plus a bonus, but no less than ``at_least``.
    Returns the collateral."""
    require(condition=loan.pool == address_of(pool), message="loan of another pool")
    require(condition=pot.key == pool.pot and locked.key == pool.locked, message="wrong token accounts of the pool")
    pool.add_interest()
    price = price_of(oracle=oracle, feed=feed, pool=pool)
    owed = pool.debt_of(loan.debt_shares)
    require(condition=not is_covered(owed=owed, collateral=loan.collateral, price=price, percent=LIQUIDATION_LIMIT),
            message="this loan is covered")

    amount = min(at_most, owed - owed // 2)
    worth = mul_div(a=u128(amount) * u128(100 + BONUS), b=u128(ONE), divisor=u128(price) * 100)
    seized = u64(min(worth, u128(loan.collateral)))
    require(condition=seized >= at_least, message="the price has changed")
    loan.debt_shares -= pool.take_back(loan_shares=loan.debt_shares, amount=amount)
    loan.collateral -= seized
    if loan.collateral == 0 and loan.debt_shares > 0:
        # Nothing is left to pay with. The lenders share the loss at once, or
        # the first ones to leave would leave it to the others.
        lost = pool.debt_of(loan.debt_shares)
        pool.debt_shares -= loan.debt_shares
        pool.debt = 0 if pool.debt_shares == 0 else pool.debt - min(pool.debt, u128(lost))
        loan.debt_shares = 0
    transfer_tokens(source=source, target=pot, authority=liquidator, amount=amount)
    transfer_tokens(source=locked, target=target, authority=pool, amount=seized)
    return seized
