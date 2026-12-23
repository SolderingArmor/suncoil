"""Moving lamports, closing accounts and PDAs without data."""

from __future__ import annotations

import pytest
from helpers import PROGRAMS, fails

from suncoil.client import Address, Keypair, LocalChain, Program, sol, token_address


@pytest.fixture
def bank(chain: LocalChain) -> Program:
    return chain.load(PROGRAMS / "lamports.py")


@pytest.fixture
def alice(chain: LocalChain) -> Keypair:
    return chain.wallet(sol(100))


def test_deposit_and_withdraw(chain: LocalChain, bank: Program, alice: Keypair) -> None:
    rent = chain.minimum_balance(49)
    bank.open(owner=alice, amount=sol(2))
    vault = bank.Vault.address(owner=alice)
    assert chain.balance(vault) == rent + sol(2), "a deposit made at creation does not pay the rent"
    bank.deposit(owner=alice, amount=sol(1))
    bank.withdraw(owner=alice, amount=sol(3))
    assert (chain.balance(vault), chain.balance(alice)) == (rent, sol(100) - rent)
    assert bank.Vault.get(owner=alice).deposited == 0


def test_a_method_sends_lamports(chain: LocalChain, bank: Program, alice: Keypair) -> None:
    bank.open(owner=alice, amount=sol(2))
    before = chain.balance(alice)
    bank.send(owner=alice, amount=sol(1))
    assert chain.balance(alice) == before + sol(1)
    assert bank.Vault.get(owner=alice).deposited == sol(1)
    with fails(code=None, message="arithmetic overflow"):
        bank.send(owner=alice, amount=sol(1) + 1)


def test_withdraw_too_much(bank: Program, alice: Keypair) -> None:
    bank.open(owner=alice, amount=5)
    with fails(code=None, message="arithmetic overflow"):
        bank.withdraw(owner=alice, amount=6)
    with fails(code=2005, message="rent-exempt minimum"):
        bank.drain(owner=alice)


def test_strangers_cannot_withdraw(chain: LocalChain, bank: Program, alice: Keypair) -> None:
    bank.open(owner=alice, amount=5)
    with fails(code=6000, message="not your vault"):
        bank.withdraw(owner=chain.wallet(), vault=bank.Vault.address(owner=alice), amount=1)


def test_close_and_reopen(chain: LocalChain, bank: Program, alice: Keypair) -> None:
    bank.open(owner=alice, amount=5)
    vault = bank.Vault.address(owner=alice)
    bank.close(owner=alice, really=False)
    assert bank.Vault.get(owner=alice).deposited == 0
    bank.close(owner=alice, really=True)
    assert not bank.Vault.exists(owner=alice)
    assert (chain.balance(vault), chain.balance(alice)) == (0, sol(100))
    bank.open(owner=alice, amount=1)
    assert bank.Vault.get(owner=alice).deposited == 1


def test_closed_account_cannot_be_revived(chain: LocalChain, bank: Program, alice: Keypair) -> None:
    """Refunding the rent in the same transaction must not bring the data back."""
    from suncoil.client.instructions import transfer

    bank.open(owner=alice, amount=5)
    vault = bank.Vault.address(owner=alice)
    chain.send(bank.close.instruction(owner=alice, really=True), transfer(source=alice, target=vault, lamports=sol(1)),
               signers=[alice])
    account = chain.account(vault)
    assert account is not None and account.data == b"" and account.owner == bytes(32)
    with fails(3007):
        bank.withdraw(owner=alice, amount=0)


def test_pda_without_data(chain: LocalChain, bank: Program, alice: Keypair) -> None:
    pot = Address.derive(bank.address, "pot", alice.address)
    bank.pot_in(player=alice, pot=pot, amount=sol(1))
    bank.pot_out(player=alice, pot=pot, amount=sol(1))
    assert (chain.balance(pot), chain.balance(alice)) == (0, sol(100))
    thief = chain.wallet()
    bank.pot_in(player=alice, pot=pot, amount=sol(1))
    with fails(code=2006, message="account `pot`"):
        bank.pot_out(player=thief, pot=pot, amount=sol(1))


def test_account_facts(bank: Program, alice: Keypair) -> None:
    bank.open(owner=alice, amount=0)
    bank.facts(vault=bank.Vault.address(owner=alice), other=Keypair().address, who=alice)


def test_address_of_another_program(bank: Program) -> None:
    for _ in range(5):  # with different bumps
        owner, mint = Keypair().address, Keypair().address
        assert bank.tokens_of(owner=owner, mint=mint).returned == token_address(owner=owner, mint=mint)


def test_accounts_without_a_class(chain: LocalChain, bank: Program, alice: Keypair) -> None:
    new = Keypair()
    bank.create_raw(payer=alice, data=new, size=100)
    account = chain.account(new)
    assert account is not None
    assert (account.data, account.owner, account.lamports) == (bytes(100), bank.address, chain.minimum_balance(100))
    with fails(code=3011, message="the account already exists"):
        bank.create_raw(payer=alice, data=new, size=200)

    raw = Address.derive(bank.address, "raw", (7).to_bytes(length=8, byteorder="little"))
    chain.airdrop(address=raw, lamports=5)  # sent by somebody to block it
    bank.create_raw_pda(payer=alice, data=raw, size=10_000, number=7)
    account = chain.account(raw)
    assert account is not None and account.lamports == chain.minimum_balance(10_000)
    assert account.data == bytes(9992) + (7).to_bytes(length=8, byteorder="little")
    with fails(code=3011, message="the account already exists"):
        bank.create_raw_pda(payer=alice, data=raw, size=10_000, number=7)
    with fails(2006):  # another address than the one of the seeds
        bank.create_raw_pda(payer=alice, data=raw, size=10_000, number=8)
    with fails(code=None):  # it needs more lamports for more bytes
        bank.grow(data=raw, size=10_001)
    chain.airdrop(address=raw, lamports=sol(1))
    bank.grow(data=raw, size=20_000)
    chain.advance(slots=1)
    with fails(code=None):  # at most 10 KB in one instruction
        bank.grow(data=raw, size=20_000 + 10_241)
    account = chain.account(raw)
    assert account is not None and account.data[10_000:] == bytes(10_000), "new bytes are zero"


def test_list_of_accounts(chain: LocalChain, bank: Program, alice: Keypair) -> None:
    people = [chain.wallet(sol(1)).address for _ in range(5)]
    bank.share(source=alice, amount=5_000_003, targets=people)
    assert [chain.balance(p) - sol(1) for p in people] == [1_000_003, *[1_000_000] * 4]
    with fails(code=None, message="division by zero"):
        bank.share(source=alice, amount=5, targets=[])


def test_take_out_and_create(chain: LocalChain, bank: Program, alice: Keypair) -> None:
    """Solana compares balances at each call, so the ones changed before an
    account is created must be known to it."""
    bank.open(owner=alice, amount=sol(5))
    old = bank.Vault.address(owner=alice)
    rent = chain.balance(old) - sol(5)
    bob, others = chain.wallet(sol(1)), [chain.wallet(sol(1)).address for _ in range(3)]
    new = bank.Vault.address(owner=bob)
    before = chain.balance(alice)
    bank.move(owner=alice, payer=bob, old=old, new=new, amount=sol(1), others=others)
    assert chain.balance(old) == 0
    assert chain.balance(new) == rent + sol(1)
    assert bank.Vault.get(owner=bob).deposited == sol(1)
    assert [chain.balance(other) for other in others] == [sol(2)] * 3
    assert chain.balance(alice) == before + rent + sol(1)


@pytest.mark.parametrize(argnames="is_program", argvalues=[False, True], ids=["wallet", "program"])
def test_paying_somebody_who_became_a_program(chain: LocalChain, bank: Program, alice: Keypair,
                                              is_program: bool) -> None:
    bank.open(owner=alice, amount=sol(2))
    bob = chain.wallet(sol(3))
    if is_program:
        chain.become_program(bob)
    receipt = bank.pay_from_both(payer=alice, vault=bank.Vault.address(owner=alice), target=bob.address, amount=sol(1))
    assert receipt.returned == sol(3)
    assert chain.balance(bob) == sol(6)
