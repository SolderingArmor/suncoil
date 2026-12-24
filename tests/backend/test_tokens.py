"""Token calls, with SPL Token and Token-2022."""

from __future__ import annotations

import pytest
from helpers import PROGRAMS, fails

from suncoil.addresses import TOKEN_2022_PROGRAM, TOKEN_PROGRAM
from suncoil.client import AccountInfo, Address, Keypair, LocalChain, Program, TransactionFailed, token_address
from suncoil.client.tokens import transfer_tokens


@pytest.fixture
def program(chain: LocalChain) -> Program:
    return chain.load(PROGRAMS / "tokens.py")


@pytest.fixture
def alice(chain: LocalChain) -> Keypair:
    return chain.wallet()


@pytest.mark.parametrize(argnames="token_program", argvalues=[TOKEN_PROGRAM, TOKEN_2022_PROGRAM],
                         ids=["token", "token-2022"])
def test_pool(chain: LocalChain, program: Program, alice: Keypair, token_program: Address) -> None:
    mint = chain.create_mint(authority=alice, decimals=6, token_program=token_program)
    mine = chain.mint_tokens(mint=mint, owner=alice, authority=alice, amount=1000)
    program.open(owner=alice, mint=mint)
    pool = program.Pool.address(owner=alice)
    theirs = token_address(owner=pool, mint=mint, token_program=token_program)
    program.open_account(owner=alice, pool=pool, tokens=theirs, mint=mint)
    program.open_account(owner=alice, pool=pool, tokens=theirs, mint=mint)  # exists already: fine
    program.put(owner=alice, source=mine, target=theirs, amount=600)
    program.take(owner=alice, pool=pool, mint=mint, source=theirs, target=mine, amount=100)
    assert (chain.token_balance(mint=mint, owner=pool), chain.token_balance(mint=mint, owner=alice)) == (500, 500)

    mallory = chain.wallet()
    account = chain.create_token_account(payer=mallory, owner=mallory, mint=mint)
    with fails(code=6002, message="not your pool"):
        program.take(owner=mallory, pool=pool, mint=mint, source=theirs, target=account, amount=1)
    with fails(code=6003, message="wrong account"):
        program.take(owner=alice, pool=pool, mint=mint, source=theirs, target=account, amount=1)
    program.take(owner=alice, pool=pool, mint=mint, source=theirs, target=mine, amount=500)
    program.finish(owner=alice, pool=pool, source=theirs)
    assert chain.account(theirs) is None


def test_coin_minted_by_the_program(chain: LocalChain, program: Program, alice: Keypair) -> None:
    coin = Address.derive(program.address, "coin", alice.address)
    minter = Address.derive(program.address, "minter")
    program.new_coin(payer=alice, coin=coin, minter=minter, decimals=2)
    assert (chain.mint(coin).decimals, chain.mint(coin).mint_authority) == (2, minter)
    mine = token_address(owner=alice, mint=coin)
    program.issue(payer=alice, coin=coin, minter=minter, tokens=mine, amount=50)
    assert program.destroy(owner=alice, coin=coin, tokens=mine, amount=20).returned == 30
    assert chain.token_account(mine).amount == 30


def test_coin_at_a_keypair(chain: LocalChain, program: Program, alice: Keypair) -> None:
    coin = Keypair()
    program.new_coin_at_keypair(payer=alice, coin=coin, decimals=0)
    assert chain.mint(coin).mint_authority == alice.address


def test_forged_token_accounts(chain: LocalChain, program: Program, alice: Keypair) -> None:
    mint = chain.create_mint(alice)
    mine = chain.mint_tokens(mint=mint, owner=alice, authority=alice, amount=1000)
    real = chain.account(mine)
    assert real is not None
    fake = Keypair().address
    chain.set_account(address=fake,
                      account=AccountInfo(lamports=real.lamports, owner=Keypair().address, data=real.data))
    with fails(code=3007, message="account `target`"):
        program.put(owner=alice, source=mine, target=fake, amount=1)
    with fails(code=3003, message="account `target`"):  # a mint is not a token account
        program.put(owner=alice, source=mine, target=mint, amount=1)
    chain.set_account(address=fake, account=AccountInfo(lamports=real.lamports, owner=real.owner, data=bytes(165)))
    with fails(code=3012, message="not initialized"):
        program.put(owner=alice, source=mine, target=fake, amount=1)


def test_nft(chain: LocalChain, program: Program, alice: Keypair) -> None:
    program.open(owner=alice, mint=chain.create_mint(alice))
    pool = program.Pool.address(owner=alice)
    nft = Keypair()
    tokens = token_address(owner=alice, mint=nft, token_program=TOKEN_2022_PROGRAM)
    program.new_nft(payer=alice, pool=pool, nft=nft, tokens=tokens, number=2**64 - 1, uri="https://cats.example/7.json")
    data = chain.account(nft)
    assert data is not None and data.owner == TOKEN_2022_PROGRAM
    assert b"Cat #18446744073709551615" in data.data and b"https://cats.example/7.json" in data.data

    program.finish_nft(owner=alice, pool=pool, nft=nft, tokens=tokens)
    info = chain.mint(nft)
    assert (info.supply, info.decimals, info.mint_authority, info.freeze_authority) == (1, 0, None, pool)
    with fails(code=6005, message="authorities"):
        program.finish_nft(owner=alice, pool=pool, nft=nft, tokens=tokens)

    bob = chain.wallet()
    program.lock(pool=pool, nft=nft, tokens=tokens, locked=True)
    with fails(17):  # frozen
        chain.transfer_tokens(mint=nft, source=alice, target=bob, amount=1)
    program.lock(pool=pool, nft=nft, tokens=tokens, locked=False)
    chain.transfer_tokens(mint=nft, source=alice, target=bob, amount=1)
    assert chain.token_balance(mint=nft, owner=bob) == 1
    program.give_up_freezing(pool=pool, nft=nft)
    with fails(16):  # this mint cannot freeze
        program.lock(pool=pool, nft=nft, tokens=tokens, locked=True)


def test_delegate(chain: LocalChain, program: Program, alice: Keypair) -> None:
    mint = chain.create_mint(alice)
    tokens = chain.mint_tokens(mint=mint, owner=alice, authority=alice, amount=100)
    bob = chain.wallet()
    theirs = chain.create_token_account(payer=bob, owner=bob, mint=mint)
    program.allow(owner=alice, tokens=tokens, friend=bob, amount=30)
    allowed = chain.token_account(tokens)
    assert (allowed.delegate, allowed.delegated_amount, allowed.is_frozen) == (bob.address, 30, False)
    chain.send(transfer_tokens(source=tokens, target=theirs, authority=bob, amount=20))
    with fails(1):  # more than allowed
        chain.send(transfer_tokens(source=tokens, target=theirs, authority=bob, amount=20))
    program.forbid(owner=alice, tokens=tokens)
    with fails(4):  # not the owner
        chain.send(transfer_tokens(source=tokens, target=theirs, authority=bob, amount=1))


def test_badge_is_frozen_at_once(chain: LocalChain, program: Program, alice: Keypair) -> None:
    program.open(owner=alice, mint=chain.create_mint(alice))
    pool, badge = program.Pool.address(owner=alice), Keypair()
    tokens = token_address(owner=alice, mint=badge)
    program.award_badge(payer=alice, pool=pool, badge=badge, tokens=tokens)
    account = chain.token_account(tokens)
    assert account.amount == 1 and account.is_frozen


@pytest.mark.parametrize(argnames="name", argvalues=["mint_any", "freeze_any"])
def test_the_pool_signs_only_for_token_programs(chain: LocalChain, program: Program, alice: Keypair, name: str) -> None:
    """The owner of an `AnyAccount` gets the call. A program of an attacker
    could use the signature of the pool for something else."""
    program.open(owner=alice, mint=chain.create_mint(alice))
    pool, forged = program.Pool.address(owner=alice), Keypair().address
    chain.set_account(address=forged, account=AccountInfo(lamports=10**9, data=bytes(200), owner=program.address))
    with fails(3007):
        getattr(program, name)(pool=pool, coin=forged, tokens=forged)


@pytest.mark.parametrize(argnames="token_program", argvalues=[TOKEN_PROGRAM, TOKEN_2022_PROGRAM],
                         ids=["token", "token-2022"])
@pytest.mark.parametrize(argnames="is_program", argvalues=[False, True], ids=["wallet", "program"])
def test_closing_for_somebody_who_became_a_program(chain: LocalChain, program: Program, alice: Keypair,
                                                   is_program: bool, token_program: Address) -> None:
    mint = chain.create_mint(authority=alice, decimals=6, token_program=token_program)
    program.open(owner=alice, mint=mint)
    pool = program.Pool.address(owner=alice)
    safe = token_address(owner=pool, mint=mint, token_program=token_program)
    program.open_account(owner=alice, pool=pool, tokens=safe, mint=mint)
    if is_program:
        chain.become_program(alice)
    before, rent, pool_rent = chain.balance(alice), chain.balance(safe), chain.balance(pool)
    assert program.finish_for(owner=alice.address, pool=pool, source=safe).returned == rent
    assert chain.balance(alice) == before + rent + pool_rent
    assert chain.account(safe) is None and chain.account(pool) is None


def freeze(chain: LocalChain, tokens: Address) -> None:
    """What the freeze authority of the mint can do at any time."""
    info = chain.account(tokens)
    assert info is not None
    data = bytearray(info.data)
    data[108] = 2  # the state of a token account: frozen
    chain.set_account(address=tokens, account=AccountInfo(lamports=info.lamports, owner=info.owner, data=bytes(data)))
    assert chain.token_account(tokens).is_frozen


@pytest.mark.parametrize(argnames="token_program", argvalues=[TOKEN_PROGRAM, TOKEN_2022_PROGRAM],
                         ids=["token", "token-2022"])
@pytest.mark.parametrize(argnames="how", argvalues=["empty_and_finish", "burn_and_finish"])
@pytest.mark.parametrize(argnames="amount", argvalues=[0, 5])
def test_closing_a_frozen_account(chain: LocalChain, program: Program, alice: Keypair, token_program: Address,
                                  how: str, amount: int) -> None:
    """An empty one can be closed, tokens in a frozen one stay."""
    mint = chain.create_mint(authority=alice, decimals=6, token_program=token_program)
    mine = chain.mint_tokens(mint=mint, owner=alice, authority=alice, amount=100)
    program.open(owner=alice, mint=mint)
    pool = program.Pool.address(owner=alice)
    safe = token_address(owner=pool, mint=mint, token_program=token_program)
    program.open_account(owner=alice, pool=pool, tokens=safe, mint=mint)
    program.put(owner=alice, source=mine, target=safe, amount=amount)
    freeze(chain=chain, tokens=safe)
    other = {"target": mine} if how == "empty_and_finish" else {"mint": mint}
    if amount == 0:
        getattr(program, how)(owner=alice, pool=pool, source=safe, **other)
        assert chain.account(safe) is None
    else:
        with fails(17):  # frozen
            getattr(program, how)(owner=alice, pool=pool, source=safe, **other)
        assert chain.token_account(safe).amount == amount


@pytest.mark.parametrize(argnames="amount", argvalues=[0, 1])
def test_a_transfer_of_nothing_is_checked_too(chain: LocalChain, program: Program, alice: Keypair, amount: int) -> None:
    """The same errors with an amount of 0 as with any other one."""
    mint, other_mint = chain.create_mint(alice), chain.create_mint(alice)
    mine = chain.mint_tokens(mint=mint, owner=alice, authority=alice, amount=10)
    others = chain.mint_tokens(mint=other_mint, owner=alice, authority=alice, amount=10)
    mallory = chain.wallet()
    theirs = chain.create_token_account(payer=mallory, owner=mallory, mint=mint)
    with fails(4):  # not the owner
        program.move_any(owner=mallory, source=mine, target=theirs, amount=amount)
    with fails(4):
        program.burn_any(owner=mallory, mint=mint, source=mine, amount=amount)
    with fails(3):  # another mint
        program.move_any(owner=alice, source=mine, target=others, amount=amount)
    with fails(3):
        program.move_checked(owner=alice, mint=other_mint, source=mine, target=theirs, amount=amount)
    with fails(3):
        program.burn_any(owner=alice, mint=other_mint, source=mine, amount=amount)

    real = chain.account(mine)
    assert real is not None
    forged, new = Keypair().address, Keypair().address
    chain.set_account(address=forged,
                      account=AccountInfo(lamports=real.lamports, owner=program.address, data=real.data))
    chain.set_account(address=new,
                      account=AccountInfo(lamports=real.lamports, owner=real.owner, data=bytes(165)))
    with fails(3007):  # does not belong to a token program
        program.move_any(owner=alice, source=forged, target=theirs, amount=amount)
    for target in (forged, new):
        with pytest.raises(TransactionFailed):
            program.move_any(owner=alice, source=mine, target=target, amount=amount)
    program.move_any(owner=alice, source=mine, target=theirs, amount=amount)
    program.move_checked(owner=alice, mint=mint, source=mine, target=theirs, amount=amount)
    program.burn_any(owner=alice, mint=mint, source=mine, amount=amount)
    assert chain.token_account(mine).amount == 10 - 3 * amount


def test_a_delegate_can_transfer_nothing(chain: LocalChain, program: Program, alice: Keypair) -> None:
    mint, bob = chain.create_mint(alice), chain.wallet()
    mine = chain.mint_tokens(mint=mint, owner=alice, authority=alice, amount=10)
    theirs = chain.create_token_account(payer=bob, owner=bob, mint=mint)
    program.allow(owner=alice, tokens=mine, friend=bob, amount=5)
    freeze(chain=chain, tokens=mine)
    program.move_any(owner=bob, source=mine, target=theirs, amount=0)
    with fails(17):
        program.move_any(owner=bob, source=mine, target=theirs, amount=1)


def test_a_delegate_who_may_transfer_nothing_is_removed(chain: LocalChain, program: Program, alice: Keypair) -> None:
    """The token program does this, so a transfer of 0 is not always nothing."""
    mint, bob = chain.create_mint(alice), chain.wallet()
    mine = chain.mint_tokens(mint=mint, owner=alice, authority=alice, amount=10)
    theirs = chain.create_token_account(payer=bob, owner=bob, mint=mint)
    program.allow(owner=alice, tokens=mine, friend=bob, amount=0)
    assert chain.token_account(mine).delegate == bob.address
    program.move_any(owner=bob, source=mine, target=theirs, amount=0)
    assert chain.token_account(mine).delegate is None
