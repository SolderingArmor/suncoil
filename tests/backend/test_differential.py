"""The compiled program does what Python does: random programs run as both.

More programs: ``SUNCOIL_FUZZ=100-200 uv run pytest tests/backend/test_differential.py``.
A program that fails is kept, and its path is in the message."""

from __future__ import annotations

import os
import random
from collections import Counter
from pathlib import Path

import pytest
from differential import RANGES, Model, Writer, plain
from differential_money import Coin, Holder, MoneyModel, MoneyWriter, Tokens, Vault

from suncoil.addresses import TOKEN_2022_PROGRAM, TOKEN_PROGRAM
from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed
from suncoil.compiler.diagnostics import CompileError
from suncoil.compiler.frontend import compile_source

FUNCTIONS = 40
CALLS = 12
EXPECTED = {
    "SC0306",  # a constant is out of range
    "SC0308",  # a constant calculation fails
    "SC0415",  # calls a program after lamports were taken out of an account
    "SC0411",  # a change that Python would show elsewhere
    "SC0420",  # changes a list inside of a loop over it
    "SC0422",  # reads a copy whose original has changed
}
"""Reasons to reject a function. Any other error is a mistake in the compiler
or in the writer."""


def seeds() -> range:
    first, _, last = os.environ.get(key="SUNCOIL_FUZZ", default="0-2").partition("-")
    return range(int(first), int(last or first) + 1)


def accepted(source: str) -> tuple[str, Counter[str]]:
    """The program without the functions that the compiler rejects."""
    head, *functions = source.split("\n@instruction\ndef run_")
    rejected: Counter[str] = Counter()
    while True:
        text = "\n@instruction\ndef run_".join([head, *functions])
        try:
            compile_source(text)
            return text, rejected
        except CompileError as error:
            unexpected = [d for d in error.diagnostics if d.code not in EXPECTED]
            assert not unexpected, "\n\n".join(d.render(path="program.py", source=text) for d in unexpected[:5])
            starts = [i for i, line in enumerate(text.splitlines(), start=1) if line.startswith("def run_")]
            broken = {sum(start <= d.span.line for start in starts) - 1 for d in error.diagnostics}
            rejected.update({d.code for d in error.diagnostics})
            functions = [function for i, function in enumerate(functions) if i not in broken]


def argument(rng: random.Random, type_name: str) -> int:
    low, high = RANGES[type_name]
    return rng.choice([low, high, 0, 1, 2, 3, 5, 9, 200, rng.randrange(start=low, stop=high + 1)])


@pytest.mark.parametrize(argnames="seed", argvalues=seeds())
def test_like_python(chain: LocalChain, tmp_path: Path, seed: int) -> None:
    source, _ = accepted(Writer(seed).program(FUNCTIONS))
    path = tmp_path / f"random_{seed}.py"
    path.write_text(data=source, encoding="utf-8")
    program, model, state = chain.load(path), Model(source), Keypair()
    program.create(payer=chain.wallet(), state=state)
    names = [line.removeprefix("def ").partition("(")[0] for line in source.splitlines() if line.startswith("def run_")]
    rng = random.Random(seed)
    results = Counter[str]()
    calls = [name for i, name in enumerate(names * CALLS) for name in (["fill", name] if i % 4 == 0 else [name])]
    for name in calls:
        x, y, z = (argument(rng=rng, type_name=t) for t in ("u64", "i64", "u8"))
        expected = model.run(name=name, x=x, y=y, z=z)
        reason = "worked"
        try:
            found = getattr(program, name)(state=state, x=x, y=y, z=z).returned
        except TransactionFailed as failure:
            assert "the program crashed" not in str(failure), f"{path}: {name}: {failure}"
            found, reason = None, str(failure).partition("\n")[0]
        chain.advance(slots=1)
        if name != "fill":
            results["failed" if found is None else "worked"] += 1
        call = f"{path}: {name}(x={x}, y={y}, z={z}): {reason}"
        assert found == expected, call
        on_chain, in_python = plain(program.State.at(state)), plain(model.state)
        differences = {key: (on_chain[key], in_python[key]) for key in in_python if on_chain[key] != in_python[key]}
        assert not differences, call
        model.separate()
    print(f"{len(names)} functions, {dict(results)}")
    assert results["worked"] > 10, "almost every call fails, so this program tests little"


class Bank:
    """The accounts of a random money program, on the chain and in the model."""

    def __init__(self, chain: LocalChain, path: Path, source: str, token_program: Address) -> None:
        self.chain = chain
        self.program: Program = chain.load(path)
        self.user = chain.wallet()
        safes = [self.program.Safe.address(number=number) for number in range(2)]
        for number in range(2):
            self.program.create(payer=chain.wallet(), number=number)
        minter = chain.wallet()
        mint = chain.create_mint(authority=minter, freeze_authority=minter, token_program=token_program)
        owners: dict[str, Address] = {
            "user": self.user.address, "friend": chain.wallet().address, "safe": safes[0], "other": safes[1]}
        self.names = {address: name for name, address in owners.items()}
        self.addresses = {**owners, "mint": mint}
        for name, owner in (("mine", "user"), ("theirs", "friend"), ("held", "safe"), ("kept", "other")):
            self.addresses[name] = chain.mint_tokens(mint=mint, owner=owners[owner], authority=minter, amount=500)
        self.program.take_over(minter=minter, mint=mint, safe=safes[0])
        self.owner_of = {"mine": "user", "theirs": "friend", "held": "safe", "kept": "other"}
        self.model = MoneyModel(source=source, holders=self.holders())

    def lamports(self, name: str) -> int:
        account = self.chain.account(self.addresses[name])
        return account.lamports if account is not None else 0

    def holders(self) -> dict[str, Holder]:
        found: dict[str, Holder] = {}
        for name in ("user", "friend"):
            found[name] = Holder(key=name, lamports=self.lamports(name))
        for name in ("safe", "other"):
            found[name] = Vault(key=name, lamports=self.lamports(name), rent=self.lamports(name))
        found["mint"] = Coin(key="mint", lamports=self.lamports("mint"), supply=2000)
        for name, owner in self.owner_of.items():
            found[name] = Tokens(key=name, lamports=self.lamports(name), owner=owner, amount=500)
        return found

    def state(self) -> dict[str, dict[str, object]]:
        """The same as ``MoneyModel.state``, from the chain."""
        found: dict[str, dict[str, object]] = {name: {"lamports": self.lamports(name)} for name in self.addresses}
        for name in ("safe", "other"):
            safe = self.program.Safe.at(self.addresses[name])
            found[name].update(count=safe.count, paid=safe.paid, history=list(safe.history))
        info = self.chain.mint(self.addresses["mint"])
        assert info.mint_authority is not None
        found["mint"].update(supply=info.supply, mint_authority=self.names[info.mint_authority])
        for name, owner in self.owner_of.items():
            if found[name]["lamports"] == 0:
                found[name]["is_closed"] = True
                continue
            tokens = self.chain.token_account(self.addresses[name])
            delegate = self.names[tokens.delegate] if tokens.delegate is not None else None
            found[name].update(owner=owner, amount=tokens.amount, delegate=delegate, is_closed=False,
                               delegated_amount=tokens.delegated_amount, is_frozen=tokens.is_frozen)
        return found

    def reopen(self) -> None:
        """Creates closed token accounts again, for the next transaction, and
        gives the user SOL if a program spent the last of it."""
        if self.model.holders["user"].lamports < 10_000:
            self.chain.airdrop(address=self.user, lamports=10**9)
            self.model.holders["user"].lamports = self.lamports("user")
        for name, owner in self.owner_of.items():
            holder = self.model.holders[name]
            assert isinstance(holder, Tokens)
            if holder.is_closed:
                self.chain.create_token_account(payer=self.chain.wallet(), owner=self.addresses[owner],
                                                mint=self.addresses["mint"])
                self.model.holders[name] = Tokens(key=name, lamports=self.lamports(name), owner=owner)


@pytest.mark.parametrize(argnames="seed", argvalues=seeds())
def test_money_like_the_model(chain: LocalChain, tmp_path: Path, seed: int) -> None:
    source, _ = accepted(MoneyWriter(seed).program(FUNCTIONS))
    path = tmp_path / f"money_{seed}.py"
    path.write_text(data=source, encoding="utf-8")
    bank = Bank(chain=chain, path=path, source=source, token_program=TOKEN_2022_PROGRAM if seed % 2 else TOKEN_PROGRAM)
    names = [line.removeprefix("def ").partition("(")[0] for line in source.splitlines() if line.startswith("def run_")]
    parameters = ["user", "friend", "safe", "other", "mint", "mine", "theirs", "held", "kept"]
    rng = random.Random(seed)
    results = Counter[str]()
    for i, name in enumerate(names * CALLS):
        if i % 2 == 0:
            same = {parameter: parameter for parameter in parameters if parameter != "friend"}
            others = {parameter: bank.addresses[parameter] for parameter in same if parameter != "user"}
            assert bank.model.run(name="refresh", accounts=same) == bank.program.refresh(
                user=bank.user, **others).returned
        accounts = {parameter: parameter for parameter in parameters}
        if rng.random() < 0.15:
            accounts["friend"] = "user"
        if rng.random() < 0.15:
            accounts[rng.choice(["theirs", "held"])] = "mine"
        x, y = (rng.choice([0, 1, 3, 20, 400, 10**6, rng.randrange(2**64)]) for _ in range(2))
        expected = bank.model.run(name=name, accounts=accounts, x=x, y=y)
        reason = "worked"
        given = {parameter: bank.addresses[account] for parameter, account in accounts.items() if parameter != "user"}
        try:
            found = getattr(bank.program, name)(user=bank.user, **given, x=x, y=y).returned
        except TransactionFailed as failure:
            assert "the program crashed" not in str(failure), f"{path}: {name}: {failure}"
            found, reason = None, str(failure).partition("\n")[0]
        chain.advance(slots=1)
        results["failed" if found is None else "worked"] += 1
        aliases = {parameter: account for parameter, account in accounts.items() if parameter != account}
        call = f"{path}: {name}(x={x}, y={y}, {aliases}): {reason}"
        assert found == expected, call
        on_chain, in_model = bank.state(), bank.model.state()
        closed = [account for account, values in in_model.items() if values.get("is_closed")]
        differences = {account: (on_chain[account], in_model[account]) for account in in_model
                       if account not in closed and on_chain[account] != in_model[account]}
        assert not differences and all(on_chain[account]["is_closed"] for account in closed), call
        bank.reopen()
    print(f"{len(names)} functions, {dict(results)}")
    assert results["worked"] > 25
