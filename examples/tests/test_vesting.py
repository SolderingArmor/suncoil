"""Tests for vesting.py: 1000 tokens over 100 seconds."""

from pathlib import Path

import pytest

from suncoil.client import LocalChain, TransactionFailed, token_address

START = 1_800_000_000


def test_release_over_time(chain: LocalChain) -> None:
    vesting = chain.load(Path(__file__).parents[1] / "vesting.py")
    company, alice, mallory = chain.wallet(), chain.wallet(), chain.wallet()
    mint = chain.create_mint(company)
    source = chain.mint_tokens(mint=mint, owner=company, authority=company, amount=1000)
    target = chain.create_token_account(payer=alice, owner=alice, mint=mint)
    schedule = vesting.Schedule.address(funder=company, receiver=alice, mint=mint)
    safe = token_address(owner=schedule, mint=mint)
    chain.set_time(START - 10)
    vesting.create(funder=company, receiver=alice, mint=mint, source=source, safe=safe, total=1000,
                   starts_at=START, ends_at=START + 100)

    with pytest.raises(expected_exception=TransactionFailed, match="nothing to claim yet"):
        vesting.claim(receiver=alice, schedule=schedule, safe=safe, target=target)
    chain.set_time(START + 25)
    assert vesting.claim(receiver=alice, schedule=schedule, safe=safe, target=target).returned == 250
    chain.set_time(START + 40)
    assert vesting.claim(receiver=alice, schedule=schedule, safe=safe, target=target).returned == 150
    with pytest.raises(expected_exception=TransactionFailed, match="not your tokens"):
        vesting.claim(receiver=mallory, schedule=schedule, safe=safe, target=target)
    chain.set_time(START + 5000)
    vesting.claim(receiver=alice, schedule=schedule, safe=safe, target=target)
    assert chain.token_balance(mint=mint, owner=alice) == 1000


def test_wrong_times_and_safes(chain: LocalChain) -> None:
    vesting = chain.load(Path(__file__).parents[1] / "vesting.py")
    company, alice = chain.wallet(), chain.wallet()
    mint = chain.create_mint(company)
    source = chain.mint_tokens(mint=mint, owner=company, authority=company, amount=1000)
    target = chain.create_token_account(payer=alice, owner=alice, mint=mint)
    schedule = vesting.Schedule.address(funder=company, receiver=alice, mint=mint)
    safe = token_address(owner=schedule, mint=mint)

    def create(ends_at: int) -> None:
        vesting.create(funder=company, receiver=alice, mint=mint, source=source, safe=safe, total=1000,
                       starts_at=START, ends_at=ends_at)

    for wrong_end in (START - 1, START):
        with pytest.raises(expected_exception=TransactionFailed, match="the end must be after the start"):
            create(ends_at=wrong_end)
    create(ends_at=START + 1)

    chain.set_time(START + 1)
    # Other tokens that somebody sent to the schedule, and an account that is not of the schedule.
    other_mint = chain.create_mint(company)
    other_safe = chain.mint_tokens(mint=other_mint, owner=schedule, authority=company, amount=1000)
    other_target = chain.create_token_account(payer=alice, owner=alice, mint=other_mint)
    for wrong_safe, wrong_target in ((other_safe, other_target), (source, target)):
        with pytest.raises(expected_exception=TransactionFailed, match="wrong safe"):
            vesting.claim(receiver=alice, schedule=schedule, safe=wrong_safe, target=wrong_target)
