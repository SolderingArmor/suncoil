"""Tests for swap.py: a pool with 1,000,000 gold and 4,000,000 silver."""

from pathlib import Path

import pytest

from suncoil.client import LocalChain, TransactionFailed, token_address


def test_swap(chain: LocalChain) -> None:
    program = chain.load(Path(__file__).parents[1] / "swap.py")
    owner, alice = chain.wallet(), chain.wallet()
    gold, silver = chain.create_mint(owner), chain.create_mint(owner)
    pool = program.Pool.address(owner=owner, mint_a=gold, mint_b=silver)
    gold_vault, silver_vault = token_address(owner=pool, mint=gold), token_address(owner=pool, mint=silver)
    program.create_pool(owner=owner, mint_a=gold, mint_b=silver, vault_a=gold_vault, vault_b=silver_vault)
    chain.mint_tokens(mint=gold, owner=pool, authority=owner, amount=1_000_000)
    chain.mint_tokens(mint=silver, owner=pool, authority=owner, amount=4_000_000)
    alice_gold = chain.mint_tokens(mint=gold, owner=alice, authority=owner, amount=10_000)
    alice_silver = chain.create_token_account(payer=alice, owner=alice, mint=silver)

    to_silver = {"trader": alice, "pool": pool, "vault_in": gold_vault, "vault_out": silver_vault,
                 "source": alice_gold, "target": alice_silver}
    with pytest.raises(expected_exception=TransactionFailed, match="the price has changed"):
        program.swap(**to_silver, amount=10_000, at_least=40_000)
    received = program.swap(**to_silver, amount=10_000, at_least=39_000).returned
    assert received == 39_486  # a bit less than 40,000: the fee, and the price that the swap itself moves
    back = program.swap(trader=alice, pool=pool, vault_in=silver_vault, vault_out=gold_vault, source=alice_silver,
                        target=alice_gold, amount=received, at_least=0).returned
    assert back < 10_000  # the pool earned the fee twice

    with pytest.raises(expected_exception=TransactionFailed, match="wrong vaults"):
        program.swap(**{**to_silver, "vault_in": alice_gold}, amount=1, at_least=0)
    with pytest.raises(expected_exception=TransactionFailed, match="not your pool"):
        program.withdraw(owner=alice, pool=pool, vault=silver_vault, target=alice_silver, amount=1)
    owner_silver = chain.create_token_account(payer=owner, owner=owner, mint=silver)
    program.withdraw(owner=owner, pool=pool, vault=silver_vault, target=owner_silver, amount=500)
    assert chain.token_balance(mint=silver, owner=owner) == 500


def test_a_pool_needs_two_tokens(chain: LocalChain) -> None:
    program = chain.load(Path(__file__).parents[1] / "swap.py")
    owner = chain.wallet()
    gold = chain.create_mint(owner)
    vault = token_address(owner=program.Pool.address(owner=owner, mint_a=gold, mint_b=gold), mint=gold)
    with pytest.raises(expected_exception=TransactionFailed, match="a pool needs two different tokens"):
        program.create_pool(owner=owner, mint_a=gold, mint_b=gold, vault_a=vault, vault_b=vault)
