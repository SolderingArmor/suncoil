"""One account as several parameters, and changes by other programs."""

from __future__ import annotations

import pytest
from helpers import PROGRAMS, fails

from suncoil.client import Address, Keypair, LocalChain, Program


@pytest.fixture
def aliasing(chain: LocalChain) -> Program:
    return chain.load(PROGRAMS / "aliasing.py")


@pytest.fixture
def vault(chain: LocalChain, aliasing: Program) -> Keypair:
    vault = Keypair()
    aliasing.make(payer=chain.wallet(), vault=vault, balance=100)
    return vault


def balance(program: Program, vault: Keypair | Address) -> object:
    return program.Vault.at(vault).balance


def test_fixed_address_of_a_program_account(chain: LocalChain, aliasing: Program, vault: Keypair) -> None:
    with fails(code=2012, message="account `vault`"):
        aliasing.fixed(vault=vault)
    with fails(code=2012, message="account `vault`"):
        aliasing.fixed_change(vault=vault)
    address = Address("US517G5965aydkZ46HS38QLi7UQiSojurfbQfKCELFx")
    account = chain.account(vault.address)
    assert account is not None
    chain.set_account(address=address, account=account)
    assert aliasing.fixed().returned == 100


def test_change_by_a_call_in_a_helper(aliasing: Program, vault: Keypair) -> None:
    assert aliasing.take_in_helper(vault=vault, me=aliasing, amount=30).returned == 71
    assert balance(program=aliasing, vault=vault) == 71


def test_same_account_as_signer(aliasing: Program, vault: Keypair) -> None:
    with fails(code=2040, message="accounts `vault` and `user`"):
        aliasing.take_as_signer(vault=vault, user=vault, me=aliasing, amount=30)


def test_same_account_read_only_and_writable(aliasing: Program, vault: Keypair) -> None:
    with fails(code=2040, message="accounts `vault` and `target`"):
        aliasing.take_as_any(vault=vault, target=vault.address, me=aliasing, amount=30)
    with fails(2040):
        aliasing.take_from_list(vault=vault, me=aliasing, amount=30, others=[vault.address])


def test_same_account_in_a_list_that_is_passed_on(aliasing: Program, vault: Keypair) -> None:
    assert aliasing.take_with_list(vault=vault, me=aliasing, amount=30, others=[vault.address]).returned == 70
    assert balance(program=aliasing, vault=vault) == 70


def test_payer_does_not_become_an_account(chain: LocalChain, aliasing: Program) -> None:
    wallet = chain.wallet()
    with fails(code=2040, message="accounts `payer` and `vault`"):
        aliasing.make(payer=wallet, vault=wallet, balance=1)


def test_names_of_added_accounts(chain: LocalChain, aliasing: Program, vault: Keypair) -> None:
    mint = Keypair()
    # The account from the list has the name `token_program`, and is not called.
    aliasing.mint_with_list(payer=chain.wallet(), mint=mint, others=[aliasing.address])
    assert chain.mint(mint).decimals == 6
    before = chain.balance(vault)
    aliasing.pay_in_helper(source=chain.wallet(), target=vault.address, other=aliasing)
    assert chain.balance(vault) == before + 5


def test_largest_account(chain: LocalChain, aliasing: Program) -> None:
    largest = Keypair()
    aliasing.make_largest(payer=chain.wallet(), largest=largest, first=7)
    assert aliasing.Largest.at(largest).data == b"\x07"
