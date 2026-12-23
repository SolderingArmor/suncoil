"""Tests for transfer_hook.py, with a real Token-2022 mint that uses it. The
functions here show what a wallet has to send."""

from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.addresses import TOKEN_2022_PROGRAM
from suncoil.client import (
    AccountMeta, Address, Instruction, Keypair, LocalChain, Program, TransactionFailed, create_account, token_address,
)

MINT_SIZE = 165 + 1 + 4 + 64  # a mint with the transfer hook extension


@dataclass
class Shares:
    chain: LocalChain
    program: Program
    issuer: Keypair
    mint: Address

    def tokens(self, person: Keypair) -> Address:
        return token_address(owner=person, mint=self.mint, token_program=TOKEN_2022_PROGRAM)

    def allowed(self, person: Keypair, mint: Address | None = None) -> Address:
        address: Address = self.program.Allowed.address(mint=mint or self.mint, person=person)
        return address

    def account_list(self) -> Address:
        return Address.derive(self.program.address, "extra-account-metas", self.mint)

    def allow(self, person: Keypair) -> None:
        self.program.allow(authority=self.issuer, mint=self.mint, person=person.address)

    def person(self) -> Keypair:
        person = self.chain.wallet()
        self.chain.create_token_account(payer=person, owner=person, mint=self.mint)
        return person

    def send(self, source: Keypair, target: Keypair, amount: int, allowed: Address | None = None) -> None:
        """TransferChecked, with the accounts for the hook at the end."""
        accounts = [
            AccountMeta(address=self.tokens(source), writable=True), AccountMeta(self.mint),
            AccountMeta(address=self.tokens(target), writable=True), AccountMeta(address=source.address, signer=True),
            AccountMeta(allowed or self.allowed(target)), AccountMeta(self.program.address),
            AccountMeta(self.account_list()),
        ]
        data = b"\x0c" + amount.to_bytes(length=8, byteorder="little") + b"\x00"
        self.chain.send(Instruction(program=TOKEN_2022_PROGRAM, accounts=accounts, data=data), signers=[source])
        self.chain.advance(slots=1)

    def has(self, person: Keypair) -> int:
        return self.chain.token_balance(mint=self.mint, owner=person)


def create_hooked_mint(chain: LocalChain, issuer: Keypair, hook: Address) -> Address:
    mint = Keypair()
    accounts = [AccountMeta(address=mint.address, writable=True)]
    chain.send(
        create_account(payer=issuer, account=mint, lamports=chain.minimum_balance(MINT_SIZE), size=MINT_SIZE,
                       owner=TOKEN_2022_PROGRAM),
        Instruction(program=TOKEN_2022_PROGRAM, accounts=accounts,
                    data=b"\x24\x00" + bytes(issuer.address) + bytes(hook)),
        Instruction(program=TOKEN_2022_PROGRAM, accounts=accounts, data=b"\x14\x00" + bytes(issuer.address) + b"\x00"),
    )
    return mint.address


@pytest.fixture
def shares(chain: LocalChain) -> Shares:
    program, issuer = chain.load(Path(__file__).parents[1] / "transfer_hook.py"), chain.wallet()
    shares = Shares(chain=chain, program=program, issuer=issuer,
                    mint=create_hooked_mint(chain=chain, issuer=issuer, hook=program.address))
    program.create_account_list(authority=issuer, mint=shares.mint, account_list=shares.account_list())
    return shares


def test_only_some_people(shares: Shares) -> None:
    alice, bob, mallory = shares.person(), shares.person(), shares.person()
    shares.chain.mint_tokens(mint=shares.mint, owner=alice, authority=shares.issuer, amount=100)
    shares.allow(bob)
    shares.send(source=alice, target=bob, amount=30)
    assert (shares.has(alice), shares.has(bob)) == (70, 30)
    with pytest.raises(TransactionFailed):  # nobody has allowed them
        shares.send(source=alice, target=mallory, amount=1)
    with pytest.raises(TransactionFailed):  # with the account of Bob
        shares.send(source=alice, target=mallory, amount=1, allowed=shares.allowed(bob))
    shares.program.forbid(authority=shares.issuer, mint=shares.mint, allowed=shares.allowed(bob))
    shares.chain.advance(slots=1)
    with pytest.raises(TransactionFailed):
        shares.send(source=alice, target=bob, amount=1)
    shares.allow(alice)
    shares.send(source=bob, target=alice, amount=30)
    assert (shares.has(alice), shares.has(bob), shares.has(mallory)) == (100, 0, 0)


def test_the_rule_itself(shares: Shares) -> None:
    """The same call that Token-2022 makes, with all wrong accounts."""
    alice, bob, mallory = shares.person(), shares.person(), shares.person()
    shares.allow(bob)
    other = create_hooked_mint(chain=shares.chain, issuer=mallory, hook=shares.program.address)
    shares.program.allow(authority=mallory, mint=other, person=mallory.address)

    def execute(target: Keypair, allowed: Address) -> None:
        shares.program.execute(source=shares.tokens(alice), mint=shares.mint, target=shares.tokens(target),
                               owner=alice.address, account_list=shares.account_list(), allowed=allowed, amount=1)

    execute(target=bob, allowed=shares.allowed(bob))
    for allowed in (shares.allowed(bob), shares.allowed(person=mallory, mint=other)):
        with pytest.raises(expected_exception=TransactionFailed, match="this person may not have the token"):
            execute(target=mallory, allowed=allowed)


def test_nobody_can_block_the_list(chain: LocalChain) -> None:
    """Mallory knows the address, and sends a lamport to it first."""
    program, issuer = chain.load(Path(__file__).parents[1] / "transfer_hook.py"), chain.wallet()
    shares = Shares(chain=chain, program=program, issuer=issuer,
                    mint=create_hooked_mint(chain=chain, issuer=issuer, hook=program.address))
    chain.airdrop(address=shares.account_list(), lamports=1_000_000)
    program.create_account_list(authority=issuer, mint=shares.mint, account_list=shares.account_list())
    alice, bob = shares.person(), shares.person()
    chain.mint_tokens(mint=shares.mint, owner=alice, authority=issuer, amount=100)
    shares.allow(bob)
    shares.send(source=alice, target=bob, amount=1)
    assert shares.has(bob) == 1


def test_only_the_issuer(shares: Shares) -> None:
    mallory = shares.person()
    with pytest.raises(expected_exception=TransactionFailed, match="only the authority"):
        shares.program.allow(authority=mallory, mint=shares.mint, person=mallory.address)
    shares.allow(mallory)
    with pytest.raises(expected_exception=TransactionFailed, match="only the authority"):
        shares.program.forbid(authority=mallory, mint=shares.mint, allowed=shares.allowed(mallory))
    with pytest.raises(expected_exception=TransactionFailed, match="only the authority"):
        shares.program.create_account_list(authority=mallory, mint=shares.mint, account_list=shares.account_list())
    with pytest.raises(TransactionFailed):  # it exists already
        shares.program.create_account_list(authority=shares.issuer, mint=shares.mint, account_list=shares.account_list())
