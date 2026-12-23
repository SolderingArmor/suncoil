"""Tests for flash_loan.py: the honest way, and ways to keep the money."""

from pathlib import Path

import pytest

from suncoil.addresses import TOKEN_PROGRAM
from suncoil.client import Address, Instruction, Keypair, LocalChain, Program, TransactionFailed, memo, sol, transfer

LOAN = sol(40)
FEE = LOAN // 1000 + 1


@pytest.fixture
def loans(chain: LocalChain) -> Program:
    return chain.load(Path(__file__).parents[1] / "flash_loan.py")


@pytest.fixture
def pool(chain: LocalChain, loans: Program) -> Address:
    return new_pool(chain=chain, loans=loans)


@pytest.fixture
def alice(chain: LocalChain) -> Keypair:
    return chain.wallet(sol(1))


def new_pool(chain: LocalChain, loans: Program) -> Address:
    """A pool with 50 SOL."""
    owner = chain.wallet()
    loans.create(owner=owner)
    address: Address = loans.Pool.address(owner=owner)
    chain.transfer(source=owner, target=address, lamports=sol(50))
    return address


def test_loan(chain: LocalChain, loans: Program, pool: Address, alice: Keypair) -> None:
    before = chain.balance(pool)
    borrow = loans.borrow.instruction(borrower=alice, pool=pool, amount=LOAN)
    repay = loans.repay.instruction(borrower=alice, pool=pool)
    chain.send(borrow, memo("arbitrage happens here"), repay)
    assert chain.balance(pool) == before + FEE
    assert chain.balance(alice) == sol(1) - FEE


def test_attacks(chain: LocalChain, loans: Program, pool: Address, alice: Keypair) -> None:
    other_pool = new_pool(chain=chain, loans=loans)
    borrow = loans.borrow.instruction(borrower=alice, pool=pool, amount=LOAN)
    small = loans.borrow.instruction(borrower=alice, pool=pool, amount=sol(1))
    repay = loans.repay.instruction(borrower=alice, pool=pool)
    repay_other = loans.repay.instruction(borrower=alice, pool=other_pool)
    # The same data and accounts, but another program.
    fake_repay = Instruction(program=TOKEN_PROGRAM, accounts=repay.accounts, data=repay.data)
    no_accounts = Instruction(program=loans.address, accounts=[], data=repay.data)
    attacks: list[tuple[str, list[Instruction]]] = [
        ("must repay this pool", [borrow]),
        ("must repay this pool", [borrow, repay, memo("last")]),
        ("must repay this pool", [repay, borrow]),
        ("must repay this pool", [borrow, repay_other]),
        ("must repay this pool", [borrow, fake_repay]),
        ("must repay this pool", [borrow, no_accounts]),
        ("repay the first loan first", [small, borrow, repay]),
        ("insufficient lamports", [borrow, transfer(source=alice, target=Keypair(), lamports=sol(10)), repay]),
    ]
    before = chain.balance(pool)
    for reason, instructions in attacks:
        with pytest.raises(expected_exception=TransactionFailed, match=reason):
            chain.send(*instructions)
    assert chain.balance(pool) == before


def test_withdraw(chain: LocalChain, loans: Program) -> None:
    owner = chain.wallet(sol(100))
    loans.create(owner=owner)
    pool: Address = loans.Pool.address(owner=owner)
    chain.transfer(source=owner, target=pool, lamports=sol(50))
    pool_before, owner_before = chain.balance(pool), chain.balance(owner)

    with pytest.raises(expected_exception=TransactionFailed, match="not your pool"):
        loans.withdraw(owner=chain.wallet(), pool=pool, amount=1)
    assert chain.balance(pool) == pool_before

    loans.withdraw(owner=owner, amount=sol(50))
    assert chain.balance(pool) == pool_before - sol(50)
    assert chain.balance(owner) == owner_before + sol(50)


def test_no_withdrawal_during_a_loan(chain: LocalChain, loans: Program) -> None:
    """The owner could take the money that is left, and the fee would be for nobody."""
    owner = chain.wallet(sol(100))
    loans.create(owner=owner)
    pool: Address = loans.Pool.address(owner=owner)
    chain.transfer(source=owner, target=pool, lamports=sol(50))
    pool_before = chain.balance(pool)

    borrow = loans.borrow.instruction(borrower=owner, pool=pool, amount=LOAN)
    withdraw = loans.withdraw.instruction(owner=owner, pool=pool, amount=1)
    repay = loans.repay.instruction(borrower=owner, pool=pool)
    with pytest.raises(expected_exception=TransactionFailed, match="not during a loan"):
        chain.send(borrow, withdraw, repay)
    assert chain.balance(pool) == pool_before
