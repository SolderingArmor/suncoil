"""Tests for vault.py. Run them with ``suncoil test`` or ``pytest``."""

from pathlib import Path

import pytest

from suncoil.client import Keypair, LocalChain, Program, TransactionFailed, sol


@pytest.fixture
def vault(chain: LocalChain) -> Program:
    return chain.load(Path(__file__).parents[1] / "vault.py")


def test_deposit_withdraw_close(chain: LocalChain, vault: Program) -> None:
    alice: Keypair = chain.wallet(sol(10))
    vault.open(owner=alice)
    vault.deposit(owner=alice, amount=sol(3))
    vault.withdraw(owner=alice, amount=sol(1))
    assert vault.Vault.get(owner=alice).balance == sol(2)
    vault.close(owner=alice)
    assert chain.balance(alice) == sol(10)


def test_only_the_owner_withdraws(chain: LocalChain, vault: Program) -> None:
    alice, mallory = chain.wallet(), chain.wallet()
    vault.open(owner=alice)
    vault.deposit(owner=alice, amount=sol(1))
    with pytest.raises(expected_exception=TransactionFailed, match="not your vault"):
        vault.withdraw(owner=mallory, vault=vault.Vault.address(owner=alice), amount=1)
    with pytest.raises(expected_exception=TransactionFailed, match="not enough in the vault"):
        vault.withdraw(owner=alice, amount=sol(2))
