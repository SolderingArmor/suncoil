"""Runs the same tests against a program of either framework.

``PROGRAM_DIR`` is a folder with ``program.so`` and ``idl.json``. Names of tests say what a
failure means: ``test_does_*`` the program does not follow the specification, ``test_attack_*`` somebody can steal, lock or do what only
others may do, ``test_block_*`` somebody can stop others."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from suncoil.client import (AccountInfo, Address, Instruction, Keypair, LocalChain, Program, Receipt, TransactionFailed,
                            token_address)

START = 1_800_000_000
ZERO = Address(bytes(32))
KNOWN = {"token_program": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
         "associated_token_program": "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL",
         "system_program": "11111111111111111111111111111111",
         "rent": "SysvarRent111111111111111111111111111111111",
         "clock": "SysvarC1ock11111111111111111111111111111111"}


class World:
    """A chain with the program, and short ways to use it."""

    def __init__(self) -> None:
        folder = Path(os.environ["PROGRAM_DIR"])
        idl: dict[str, Any] = json.loads((folder / "idl.json").read_text())
        self.chain = LocalChain()
        self.chain.set_time(START)
        address = self.chain.deploy(path=folder / "program.so", address=idl.get("address") or None)
        self.program: Program = self.chain.load(idl, address=address)
        self.bank = self.chain.wallet()
        self.relay = self.chain.wallet()  # pays all fees, so that balances of people are exact

    def pda(self, *seeds: Any) -> Address:
        return Address.derive(self.program.address, *[
            seed.encode() if isinstance(seed, str) else seed.to_bytes(8, "little") if isinstance(seed, int)
            else seed.address if isinstance(seed, Keypair) else seed for seed in seeds])

    def build(self, name: str, **values: Any) -> Instruction:
        call = self.program.instructions[name]
        for account in call._idl["accounts"]:
            if account["name"] not in values and "address" not in account and account["name"] in KNOWN:
                values[account["name"]] = Address(KNOWN[account["name"]])
        return call.instruction(**values)

    def call(self, name: str, **values: Any) -> Receipt:
        return self.chain.send(self.build(name, **values), fee_payer=self.relay)

    def denied(self, name: str, **values: Any) -> None:
        """The program must refuse this call."""
        instruction = self.build(name, **values)
        with pytest.raises(TransactionFailed):
            self.chain.send(instruction, fee_payer=self.relay)

    def denied_unsigned(self, name: str, victim: Keypair, **values: Any) -> None:
        """The program must refuse this call if ``victim`` does not sign it."""
        values = {key: value.address if value is victim else value for key, value in values.items()}
        built = self.build(name, **values)
        metas = [replace(meta, signer=False) if meta.address == victim.address else meta for meta in built.accounts]
        with pytest.raises(TransactionFailed):
            self.chain.send(replace(built, accounts=metas), fee_payer=self.relay)

    def state(self, kind: str, address: Address) -> Any:
        return self.program.accounts[kind].at(address)

    def gone(self, address: Address) -> bool:
        info = self.chain.account(address)
        return info is None or info.lamports == 0

    def pass_time(self, seconds: int) -> None:
        self.chain.advance(seconds=seconds, slots=1)

    def at(self, offset: int) -> None:
        self.chain.set_time(START + offset)

    def sol(self, who: Any) -> int:
        return self.chain.balance(who)

    # tokens

    def mint(self) -> Address:
        return self.chain.create_mint(authority=self.bank, decimals=6)

    def tokens(self, mint: Address, owner: Any, amount: int = 0) -> Address:
        self.chain.create_token_account(payer=self.bank, owner=owner, mint=mint)
        if amount:
            self.chain.mint_tokens(mint=mint, owner=owner, authority=self.bank, amount=amount)
        return token_address(owner=owner, mint=mint)

    def amount(self, account: Address) -> int:
        return self.chain.token_account(account).amount

    def vault(self, mint: Address, owner: Address) -> Address:
        return token_address(owner=owner, mint=mint)

    def fake(self, kind: str, address_of_real: Address, **changes: Any) -> Address:
        """A copy of a state account with other values, which another program owns."""
        real = self.chain.account(address_of_real)
        assert real is not None
        record = dict(self.state(kind, address_of_real)) | changes
        address = Keypair().address
        data = self.program.accounts[kind].encode(**record)
        self.chain.set_account(address=address, account=AccountInfo(
            lamports=real.lamports, owner=Keypair().address, data=data.ljust(len(real.data), b"\0")))
        return address


@pytest.fixture
def w() -> World:
    return World()
