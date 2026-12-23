"""Flash loans: borrow any amount without security, and pay it back in the
same transaction. If it is not paid back, the loan never happened."""

from suncoil import (
    Address, Init, Mut, Payer, Seed, Signer, Transaction, account, address_of, instruction, require, transfer_lamports,
    u64,
)


@account
class Pool:
    owner: Address
    owed: u64  # with the fee; only during a loan

    def seeds(self) -> tuple[Seed, ...]:
        return ("pool", self.owner)


@instruction
def create(owner: Payer, pool: Init[Pool]) -> None:
    """Anybody can add SOL afterwards, with a normal transfer."""
    pool.owner = owner.key


@instruction
def borrow(borrower: Mut[Signer], pool: Mut[Pool], transaction: Transaction, amount: u64) -> None:
    # The last instruction always runs, or the whole transaction is undone.
    last = transaction.instructions[-1]
    require(condition=last.calls(repay, pool=address_of(pool)), message="the last instruction must repay this pool")
    # Without this, one repayment would be enough for two loans.
    require(condition=pool.owed == 0, message="repay the first loan first")
    pool.owed = amount + amount // 1000 + 1  # a fee of 0.1 %
    transfer_lamports(source=pool, target=borrower, amount=amount)


@instruction
def repay(borrower: Mut[Signer], pool: Mut[Pool]) -> None:
    """Takes what is owed. The borrower cannot choose the amount."""
    transfer_lamports(source=borrower, target=pool, amount=pool.owed)
    pool.owed = 0


@instruction
def withdraw(owner: Mut[Signer], pool: Mut[Pool], amount: u64) -> None:
    require(condition=pool.owner == owner.key, message="not your pool")
    require(condition=pool.owed == 0, message="not during a loan")
    transfer_lamports(source=pool, target=owner, amount=amount)
