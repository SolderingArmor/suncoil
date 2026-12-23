"""Optional accounts: with and without them, and with wrong ones."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from helpers import fails, with_account

from suncoil.client import AccountInfo, Keypair, LocalChain, Program

PATH = Path(__file__).parent / "programs/optional.py"


@pytest.fixture
def program(chain: LocalChain) -> Program:
    return chain.load(PATH)


def test_with_and_without_a_referrer(chain: LocalChain, program: Program) -> None:
    ann, bob = chain.wallet(), chain.wallet()
    program.create_profile(owner=ann)
    program.create_profile(owner=bob)
    ann_profile, bob_profile = program.Profile.address(owner=ann), program.Profile.address(owner=bob)

    assert program.buy(buyer=ann, profile=ann_profile, price=100).returned == 0
    assert program.buy(buyer=ann, profile=ann_profile, referrer=None, price=100).returned == 0
    assert program.buy(buyer=ann, profile=ann_profile, referrer=bob_profile, price=100).returned == 10
    assert program.Profile.get(owner=ann).points == 300
    assert program.Profile.get(owner=bob).points == 10


def test_a_given_account_is_checked(chain: LocalChain, program: Program) -> None:
    ann, bob = chain.wallet(), chain.wallet()
    program.create_profile(owner=ann)
    program.create_profile(owner=bob)
    note = Keypair()
    program.write_note(payer=ann, note=note, number=3)
    mine, other = program.Profile.address(owner=ann), program.Profile.address(owner=bob)
    with fails(3007):
        program.buy(buyer=ann, profile=mine, referrer=bob, price=1)  # a wallet
    with fails(3002):
        program.buy(buyer=ann, profile=mine, referrer=note, price=1)  # another type of account
    with fails(2040):
        program.buy(buyer=ann, profile=mine, referrer=mine, price=1)
    good = program.buy.instruction(buyer=ann, profile=mine, referrer=other, price=1)
    with fails(2000):
        chain.send(with_account(i=good, index=2, writable=False))
    with fails(3005):
        chain.send(replace(good, accounts=good.accounts[:2]))
    # A forged profile: right data at an address that is not its PDA.
    forged = Keypair().address
    data = program.Profile.encode(owner=bob, points=0, bump=255)
    chain.set_account(address=forged, account=AccountInfo(lamports=10**9, owner=program.address, data=data))
    with fails(2006):
        program.buy(buyer=ann, profile=mine, referrer=forged, price=1)


def test_new_accounts_can_be_left_out(chain: LocalChain, program: Program) -> None:
    ann, note = chain.wallet(), Keypair()
    profile = program.Profile.address(owner=ann)
    before = chain.balance(ann)
    assert program.write_note(payer=ann, number=1).returned == 0
    assert not program.Profile.exists(owner=ann)
    assert chain.balance(ann) >= before - 10_000, "no rent is paid"

    assert program.write_note(payer=ann, note=note, number=5).returned == 1
    assert program.Note.at(note).number == 5
    assert program.write_note(payer=ann, profile=profile, number=5).returned == 2
    assert program.write_note(payer=ann, profile=profile, note=Keypair(), number=5).returned == 3
    assert program.Profile.get(owner=ann).points == 14
    with fails(3011):
        program.write_note(payer=ann, note=note, number=6)  # exists already

    program.drop_note(author=ann)
    assert chain.account(note) is not None
    program.drop_note(author=ann, note=note)
    assert chain.account(note) is None


def test_wallets_and_signers(chain: LocalChain, program: Program) -> None:
    ann, bob, target, fallback = chain.wallet(), chain.wallet(), chain.wallet().address, chain.wallet().address
    start = chain.balance(target)
    pay = program.pay
    assert pay(payer=ann, target=target, fallback=fallback, helper=bob, amount=1000).returned == 2
    assert pay(payer=ann, target=target, fallback=fallback, helper=ann, amount=1000).returned == 1
    assert pay(payer=ann, target=target, fallback=fallback, amount=1000).returned == 3
    assert pay(payer=ann, fallback=fallback, helper=bob, amount=1000).returned == 4
    assert (chain.balance(target), chain.balance(fallback)) == (start + 2000, start + 2000)
    unsigned = with_account(i=pay.instruction(payer=ann, fallback=fallback, helper=bob.address, amount=1), index=3,
                            signer=False)
    with fails(2002):
        chain.send(unsigned, signers=[ann])


def test_reading_and_calls(chain: LocalChain, program: Program) -> None:
    ann = chain.wallet()
    memo = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"
    mint = chain.create_mint(ann)
    tokens = chain.mint_tokens(mint=mint, owner=ann, authority=ann, amount=500)
    assert program.look().returned == 1
    assert program.look(wallet=ann).returned == 11
    assert program.look(anything=mint).returned == 1 + 82
    assert program.look(wallet=ann, memo=memo, tokens=tokens).returned == 610
    with fails(2012):
        program.look(memo="11111111111111111111111111111111")

    program.create_profile(owner=ann)
    profile = program.Profile.address(owner=ann)
    assert program.call_with(program=memo, data=65).returned == 0
    assert program.call_with(program=memo, profile=profile, data=65).returned == 1
    assert program.call_with(program=memo, profile=profile, data=65).returned == 2
    # Without the optional account, the list may hold the program itself.
    assert program.call_with(program=memo, rest=[ann], data=65).returned == 0


def test_usage(program: Program) -> None:
    assert "[referrer]" in program.buy.usage
    assert "[note]" in program.write_note.usage
