"""PDA accounts (ADR 0003): tests/backend/programs/pdas.py on a local chain."""

from __future__ import annotations

from dataclasses import replace

import pytest
from helpers import PROGRAMS, fails, tamper

from suncoil.client import Address, Keypair, LocalChain, Program


@pytest.fixture
def pdas(chain: LocalChain) -> Program:
    return chain.load(PROGRAMS / "pdas.py")


@pytest.fixture
def alice(chain: LocalChain) -> Keypair:
    return chain.wallet()


def test_open_vault_at_pda(chain: LocalChain, pdas: Program, alice: Keypair) -> None:
    receipt = pdas.open_vault(owner=alice, id=7)  # the client finds the address
    print(f"open_vault: {receipt.units} CU")
    address, bump = Address.derive_with_bump(pdas.address, "vault", alice.address,
                                             (7).to_bytes(length=8, byteorder="little"))
    assert pdas.Vault.address(owner=alice, id=7) == address
    assert pdas.Vault.at(address) == {"owner": alice.address, "id": 7, "balance": 0, "bump": bump}
    account = chain.account(address)
    assert account is not None and account.lamports == chain.minimum_balance(len(account.data))
    receipt = pdas.deposit(owner=alice, vault=address, amount=5)
    print(f"deposit: {receipt.units} CU")
    pdas.deposit(owner=alice, vault=address, amount=6)
    assert pdas.Vault.get(owner=alice, id=7).balance == 11


def test_open_vault_at_wrong_address(chain: LocalChain, pdas: Program, alice: Keypair) -> None:
    for wrong in (pdas.Vault.address(owner=alice, id=8), chain.wallet().address):
        with fails(code=2006, message="account `vault`: the address does not match"):
            pdas.open_vault(owner=alice, id=7, vault=wrong)


def test_open_vault_twice(pdas: Program, alice: Keypair) -> None:
    pdas.open_vault(owner=alice, id=7)
    with fails(3011):
        pdas.open_vault(owner=alice, id=7)


def test_open_prefunded_vault(chain: LocalChain, pdas: Program, alice: Keypair) -> None:
    chain.transfer(source=alice, target=pdas.Vault.address(owner=alice, id=7), lamports=chain.minimum_balance(0))
    pdas.open_vault(owner=alice, id=7)
    assert pdas.Vault.get(owner=alice, id=7).owner == alice.address


def test_deposit_requires_owner(chain: LocalChain, pdas: Program, alice: Keypair) -> None:
    pdas.open_vault(owner=alice, id=7)
    with fails(code=6000, message="not your vault"):
        pdas.deposit(owner=chain.wallet(), vault=pdas.Vault.address(owner=alice, id=7), amount=1)


def test_load_rechecks_address(chain: LocalChain, pdas: Program, alice: Keypair) -> None:
    pdas.open_vault(owner=alice, id=7)
    address = pdas.Vault.address(owner=alice, id=7)
    # Valid data at an address that is not its PDA.
    fake = Keypair().address
    tamper(chain=chain, address=address, change=lambda data: data, target=fake)
    with fails(2006):
        pdas.deposit(owner=alice, vault=fake, amount=1)
    # The right address with a wrong stored bump.
    tamper(chain=chain, address=address, change=lambda data: data[:-1] + bytes([(data[-1] - 1) % 256]))
    with fails(2006):
        pdas.deposit(owner=alice, vault=address, amount=1)


@pytest.mark.parametrize(argnames="flag", argvalues=[False, True])
def test_constant_and_bool_seeds(pdas: Program, alice: Keypair, flag: bool) -> None:
    # seeds: (b"config\x00", u8(1), self.flag); with flag False the body returns early.
    address, bump = Address.derive_with_bump(pdas.address, b"config\x00", b"\x01", bytes([flag]))
    pdas.init_config(payer=alice, flag=flag, value=9)
    assert pdas.Config.at(address) == {"flag": flag, "value": 9 if flag else 0, "bump": bump}
    pdas.open_vault(owner=alice, id=7)
    vault = pdas.Vault.address(owner=alice, id=7)
    pdas.deposit(owner=alice, vault=vault, amount=42)
    pdas.mirror(vault=vault, config=address)
    assert pdas.Config.at(address).value == 42


def test_config_seed_mismatch(pdas: Program, alice: Keypair) -> None:
    # The address for flag=True, while the body writes flag=False.
    with fails(2006):
        pdas.init_config(payer=alice, flag=False, value=0, config=pdas.Config.address(flag=True))


def test_init_if_needed(chain: LocalChain, pdas: Program, alice: Keypair) -> None:
    address = pdas.Stats.address(user=alice)
    pdas.visit(payer=alice, user=alice, gift=5)
    pdas.visit(payer=chain.wallet(), user=alice, gift=1)
    assert pdas.Stats.at(address) == {"user": alice.address, "visits": 2, "bump": pdas.Stats.at(address).bump}
    size = len(pdas.Stats.encode(user=alice, visits=0, bump=0))
    assert chain.balance(address) == chain.minimum_balance(size) + 6


def test_init_if_needed_checks_what_exists(chain: LocalChain, pdas: Program, alice: Keypair) -> None:
    pdas.visit(payer=alice, user=alice, gift=0)
    address = pdas.Stats.address(user=alice)
    bob = chain.wallet()
    with fails(code=2006, message="account `stats`"):  # the stats of someone else
        pdas.visit(payer=bob, user=bob, stats=address, gift=0)
    with fails(code=2006, message="account `stats`"):  # a new account at a wrong address
        pdas.visit(payer=bob, user=bob, stats=pdas.Stats.address(user=Keypair()), gift=0)
    pdas.open_vault(owner=alice, id=7)
    with fails(code=3002, message="different type"):
        pdas.visit(payer=alice, user=alice, stats=pdas.Vault.address(owner=alice, id=7), gift=0)
    account = chain.account(address)
    assert account is not None
    chain.set_account(address=address, account=replace(account, owner=Keypair().address))
    with fails(code=3007, message="belongs to another program"):
        pdas.visit(payer=alice, user=alice, gift=0)
