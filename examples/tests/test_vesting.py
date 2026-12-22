"""Tests for vesting.py: 1000 tokens over 100 seconds."""

from pathlib import Path

import pytest

from suncoil.client import LocalChain, TransactionFailed, token_address

START = 1_800_000_000


def test_release_over_time(chain: LocalChain) -> None:
    vesting = chain.load(Path(__file__).parents[1] / "vesting.py")
    company, alice, mallory = chain.wallet(), chain.wallet(), chain.wallet()
    mint = chain.create_mint(company)
    source = chain.mint_tokens(mint, company, company, 1000)
    target = chain.create_token_account(alice, alice, mint)
    schedule = vesting.Schedule.address(funder=company, receiver=alice, mint=mint)
    safe = token_address(schedule, mint)
    chain.set_time(START - 10)
    vesting.create(funder=company, receiver=alice, mint=mint, source=source, safe=safe, total=1000,
                   starts_at=START, ends_at=START + 100)

    with pytest.raises(TransactionFailed, match="nothing to claim yet"):
        vesting.claim(receiver=alice, schedule=schedule, safe=safe, target=target)
    chain.set_time(START + 25)
    assert vesting.claim(receiver=alice, schedule=schedule, safe=safe, target=target).returned == 250
    chain.set_time(START + 40)
    assert vesting.claim(receiver=alice, schedule=schedule, safe=safe, target=target).returned == 150
    with pytest.raises(TransactionFailed, match="not your tokens"):
        vesting.claim(receiver=mallory, schedule=schedule, safe=safe, target=target)
    chain.set_time(START + 5000)
    vesting.claim(receiver=alice, schedule=schedule, safe=safe, target=target)
    assert chain.token_balance(mint, alice) == 1000
