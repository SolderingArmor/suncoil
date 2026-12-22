"""Token calls, with SPL Token and Token-2022."""

from __future__ import annotations

import pytest
from helpers import PROGRAMS, fails

from suncoil.addresses import TOKEN_2022_PROGRAM, TOKEN_PROGRAM
from suncoil.client import AccountInfo, Address, Keypair, LocalChain, Program, token_address
from suncoil.client.tokens import transfer_tokens


@pytest.fixture
def program(chain: LocalChain) -> Program:
    return chain.load(PROGRAMS / "tokens.py")


@pytest.fixture
def alice(chain: LocalChain) -> Keypair:
    return chain.wallet()


@pytest.mark.parametrize("token_program", [TOKEN_PROGRAM, TOKEN_2022_PROGRAM], ids=["token", "token-2022"])
def test_pool(chain: LocalChain, program: Program, alice: Keypair, token_program: Address) -> None:
    mint = chain.create_mint(alice, decimals=6, token_program=token_program)
    mine = chain.mint_tokens(mint, alice, alice, 1000)
    program.open(owner=alice, mint=mint)
    pool = program.Pool.address(owner=alice)
    theirs = token_address(pool, mint, token_program)
    program.open_account(owner=alice, pool=pool, tokens=theirs, mint=mint)
    program.open_account(owner=alice, pool=pool, tokens=theirs, mint=mint)  # exists already: fine
    program.put(owner=alice, source=mine, target=theirs, amount=600)
    program.take(owner=alice, pool=pool, mint=mint, source=theirs, target=mine, amount=100)
    assert (chain.token_balance(mint, pool), chain.token_balance(mint, alice)) == (500, 500)

    mallory = chain.wallet()
    account = chain.create_token_account(mallory, mallory, mint)
    with fails(6002, "not your pool"):
        program.take(owner=mallory, pool=pool, mint=mint, source=theirs, target=account, amount=1)
    with fails(6003, "wrong account"):
        program.take(owner=alice, pool=pool, mint=mint, source=theirs, target=account, amount=1)
    program.take(owner=alice, pool=pool, mint=mint, source=theirs, target=mine, amount=500)
    program.finish(owner=alice, pool=pool, source=theirs)
    assert chain.account(theirs) is None


def test_coin_minted_by_the_program(chain: LocalChain, program: Program, alice: Keypair) -> None:
    coin = Address.derive(program.address, "coin", alice.address)
    minter = Address.derive(program.address, "minter")
    program.new_coin(payer=alice, coin=coin, minter=minter, decimals=2)
    assert (chain.mint(coin).decimals, chain.mint(coin).mint_authority) == (2, minter)
    mine = token_address(alice, coin)
    program.issue(payer=alice, coin=coin, minter=minter, tokens=mine, amount=50)
    assert program.destroy(owner=alice, coin=coin, tokens=mine, amount=20).returned == 30
    assert chain.token_account(mine).amount == 30


def test_coin_at_a_keypair(chain: LocalChain, program: Program, alice: Keypair) -> None:
    coin = Keypair()
    program.new_coin_at_keypair(payer=alice, coin=coin, decimals=0)
    assert chain.mint(coin).mint_authority == alice.address


def test_forged_token_accounts(chain: LocalChain, program: Program, alice: Keypair) -> None:
    mint = chain.create_mint(alice)
    mine = chain.mint_tokens(mint, alice, alice, 1000)
    real = chain.account(mine)
    assert real is not None
    fake = Keypair().address
    chain.set_account(fake, AccountInfo(real.lamports, Keypair().address, real.data))
    with fails(3007, "account `target`"):
        program.put(owner=alice, source=mine, target=fake, amount=1)
    with fails(3003, "account `target`"):  # a mint is not a token account
        program.put(owner=alice, source=mine, target=mint, amount=1)
    chain.set_account(fake, AccountInfo(real.lamports, real.owner, bytes(165)))
    with fails(3012, "not initialized"):
        program.put(owner=alice, source=mine, target=fake, amount=1)


def test_nft(chain: LocalChain, program: Program, alice: Keypair) -> None:
    program.open(owner=alice, mint=chain.create_mint(alice))
    pool = program.Pool.address(owner=alice)
    nft = Keypair()
    tokens = token_address(alice, nft, TOKEN_2022_PROGRAM)
    program.new_nft(payer=alice, pool=pool, nft=nft, tokens=tokens, number=2**64 - 1, uri="https://cats.example/7.json")
    data = chain.account(nft)
    assert data is not None and data.owner == TOKEN_2022_PROGRAM
    assert b"Cat #18446744073709551615" in data.data and b"https://cats.example/7.json" in data.data

    program.finish_nft(owner=alice, pool=pool, nft=nft, tokens=tokens)
    info = chain.mint(nft)
    assert (info.supply, info.decimals, info.mint_authority, info.freeze_authority) == (1, 0, None, pool)
    with fails(6005, "authorities"):
        program.finish_nft(owner=alice, pool=pool, nft=nft, tokens=tokens)

    bob = chain.wallet()
    program.lock(pool=pool, nft=nft, tokens=tokens, locked=True)
    with fails(17):  # frozen
        chain.transfer_tokens(nft, alice, bob, 1)
    program.lock(pool=pool, nft=nft, tokens=tokens, locked=False)
    chain.transfer_tokens(nft, alice, bob, 1)
    assert chain.token_balance(nft, bob) == 1
    program.give_up_freezing(pool=pool, nft=nft)
    with fails(16):  # this mint cannot freeze
        program.lock(pool=pool, nft=nft, tokens=tokens, locked=True)


def test_delegate(chain: LocalChain, program: Program, alice: Keypair) -> None:
    mint = chain.create_mint(alice)
    tokens = chain.mint_tokens(mint, alice, alice, 100)
    bob = chain.wallet()
    theirs = chain.create_token_account(bob, bob, mint)
    program.allow(owner=alice, tokens=tokens, friend=bob, amount=30)
    allowed = chain.token_account(tokens)
    assert (allowed.delegate, allowed.delegated_amount, allowed.is_frozen) == (bob.address, 30, False)
    chain.send(transfer_tokens(tokens, theirs, bob, 20))
    with fails(1):  # more than allowed
        chain.send(transfer_tokens(tokens, theirs, bob, 20))
    program.forbid(owner=alice, tokens=tokens)
    with fails(4):  # not the owner
        chain.send(transfer_tokens(tokens, theirs, bob, 1))


def test_badge_is_frozen_at_once(chain: LocalChain, program: Program, alice: Keypair) -> None:
    program.open(owner=alice, mint=chain.create_mint(alice))
    pool, badge = program.Pool.address(owner=alice), Keypair()
    tokens = token_address(alice, badge)
    program.award_badge(payer=alice, pool=pool, badge=badge, tokens=tokens)
    account = chain.token_account(tokens)
    assert account.amount == 1 and account.is_frozen


@pytest.mark.parametrize("name", ["mint_any", "freeze_any"])
def test_the_pool_signs_only_for_token_programs(chain: LocalChain, program: Program, alice: Keypair, name: str) -> None:
    """The owner of an `AnyAccount` gets the call. A program of an attacker
    could use the signature of the pool for something else."""
    program.open(owner=alice, mint=chain.create_mint(alice))
    pool, forged = program.Pool.address(owner=alice), Keypair().address
    chain.set_account(forged, AccountInfo(lamports=10**9, data=bytes(200), owner=program.address))
    with fails(3007):
        getattr(program, name)(pool=pool, coin=forged, tokens=forged)
