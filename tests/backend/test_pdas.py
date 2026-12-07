"""PDA accounts (ADR 0003): tests/backend/programs/pdas.py in LiteSVM."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from solders.pubkey import Pubkey
from solders.system_program import TransferParams, transfer
from svm import Env, Program, custom_error, ok

PROGRAM = Path(__file__).resolve().parent / "programs/pdas.py"


class Pdas(Env):
    def vault(self, owner: Pubkey | None = None, id: int = 7) -> tuple[Pubkey, int]:
        return self.p.pda("Vault", owner=owner or self.payer.pubkey(), id=id)

    def open_vault(self, id: int = 7, address: Pubkey | None = None):
        vault = address or self.vault(id=id)[0]
        return self.send(self.p.ix("open_vault", {"owner": self.payer.pubkey(), "vault": vault}, id=id))

    def deposit(self, amount: int, vault: Pubkey | None = None, signer=None):
        signer = signer or self.payer
        ix = self.p.ix("deposit", {"owner": signer.pubkey(), "vault": vault or self.vault()[0]}, amount=amount)
        return self.send(ix, signer)


@pytest.fixture
def env(compiled: Callable[[Path], Program]) -> Pdas:
    return Pdas(compiled(PROGRAM))


def test_open_vault_at_pda(env: Pdas) -> None:
    address, bump = env.vault()
    r = ok(env.open_vault())
    print(f"open_vault: {r.compute_units_consumed()} CU")
    assert env.state("Vault", address) == {"owner": env.payer.pubkey(), "id": 7, "balance": 0, "bump": bump}
    acc = env.svm.get_account(address)
    assert acc is not None
    assert acc.lamports == env.svm.minimum_balance_for_rent_exemption(env.p.account_def("Vault").size)

    r = ok(env.deposit(5))
    print(f"deposit: {r.compute_units_consumed()} CU")
    ok(env.deposit(6))
    assert env.state("Vault", address)["balance"] == 11


def test_open_vault_at_wrong_address(env: Pdas) -> None:
    # The PDA of other seeds (id 8), passed for id 7.
    assert custom_error(env.open_vault(id=7, address=env.vault(id=8)[0])) == 2006
    # Not a PDA at all.
    assert custom_error(env.open_vault(address=env.funded().pubkey())) == 2006


def test_open_vault_twice(env: Pdas) -> None:
    ok(env.open_vault())
    assert custom_error(env.open_vault()) == 3011  # no longer system-owned


def test_open_prefunded_vault(env: Pdas) -> None:
    address, _ = env.vault()
    ok(env.send(transfer(TransferParams(from_pubkey=env.payer.pubkey(), to_pubkey=address,
                                                  lamports=env.svm.minimum_balance_for_rent_exemption(0)))))
    ok(env.open_vault())
    assert env.state("Vault", address)["owner"] == env.payer.pubkey()


def test_deposit_requires_owner(env: Pdas) -> None:
    ok(env.open_vault())
    other = env.funded()
    assert custom_error(env.deposit(1, signer=other)) == 6000


def test_load_rechecks_address(env: Pdas) -> None:
    address, bump = env.vault()
    owner = env.payer.pubkey()
    # Valid data at an address that is not its PDA.
    fake = env.funded().pubkey()
    env.plant(fake, env.p.program_id, env.p.raw("Vault", owner=owner, id=7, bump=bump))
    assert custom_error(env.deposit(1, vault=fake)) == 2006
    # The right address with a wrong stored bump.
    env.plant(address, env.p.program_id, env.p.raw("Vault", owner=owner, id=7, bump=(bump - 1) % 256))
    assert custom_error(env.deposit(1, vault=address)) == 2006
    # Correct data passes.
    env.plant(address, env.p.program_id, env.p.raw("Vault", owner=owner, id=7, bump=bump))
    ok(env.deposit(1, vault=address))


@pytest.mark.parametrize("flag", [False, True])
def test_constant_and_bool_seeds(env: Pdas, flag: bool) -> None:
    # seeds: (b"config\x00", u8(1), self.flag); with flag False the body returns early.
    address, bump = env.p.pda("Config", flag=flag)
    assert address == Pubkey.find_program_address([b"config\x00", b"\x01", bytes([flag])], env.p.program_id)[0]
    ok(env.send(env.p.ix("init_config", {"payer": env.payer.pubkey(), "config": address}, flag=flag, value=9)))
    assert env.state("Config", address) == {"flag": flag, "value": 9 if flag else 0, "bump": bump}

    ok(env.open_vault())
    ok(env.deposit(42))
    ok(env.send(env.p.ix("mirror", {"vault": env.vault()[0], "config": address})))
    assert env.state("Config", address)["value"] == 42


def test_config_seed_mismatch(env: Pdas) -> None:
    # The address for flag=True, while the body writes flag=False.
    address, _ = env.p.pda("Config", flag=True)
    ix = env.p.ix("init_config", {"payer": env.payer.pubkey(), "config": address}, flag=False, value=0)
    assert custom_error(env.send(ix)) == 2006
