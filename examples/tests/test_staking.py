"""Tests for staking.py, compared with exact fractions."""

import random
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, token_address

WEEK = 7 * 24 * 3600


@dataclass
class Farm:
    chain: LocalChain
    program: Program
    admin: Keypair
    coin: Address
    reward: Address
    pool: Address

    def person(self) -> Keypair:
        person = self.chain.wallet()
        self.chain.mint_tokens(mint=self.coin, owner=person, authority=self.admin, amount=10**9)
        self.chain.create_token_account(payer=person, owner=person, mint=self.reward)
        return person

    def position(self, person: Keypair) -> Address:
        address: Address = self.program.Stake.address(pool=self.pool, owner=person)
        return address

    def fund(self, amount: int) -> None:
        source = self.chain.mint_tokens(mint=self.reward, owner=self.admin, authority=self.admin, amount=amount)
        self.program.fund(admin=self.admin, pool=self.pool, rewards_in=token_address(owner=self.pool, mint=self.reward),
                          source=source, amount=amount)

    def stake(self, person: Keypair, amount: int) -> None:
        self.program.stake(owner=person, pool=self.pool, staked_in=token_address(owner=self.pool, mint=self.coin),
                           source=token_address(owner=person, mint=self.coin), amount=amount)

    def unstake(self, person: Keypair, amount: int, position: Address | None = None) -> None:
        self.program.unstake(owner=person, pool=self.pool, position=position or self.position(person), amount=amount,
                             staked_in=token_address(owner=self.pool, mint=self.coin),
                             target=token_address(owner=person, mint=self.coin))

    def claim(self, person: Keypair) -> int:
        returned = self.program.claim(owner=person, pool=self.pool, position=self.position(person),
                                      rewards_in=token_address(owner=self.pool, mint=self.reward),
                                      target=token_address(owner=person, mint=self.reward)).returned
        assert isinstance(returned, int)
        return returned


@pytest.fixture
def farm(chain: LocalChain) -> Farm:
    chain.set_time(1_800_000_000)
    program, admin = chain.load(Path(__file__).parents[1] / "staking.py"), chain.wallet()
    coin, reward = chain.create_mint(admin), chain.create_mint(admin)
    pool = program.Pool.address(admin=admin, stake_mint=coin, reward_mint=reward)
    program.create(admin=admin, stake_mint=coin, reward_mint=reward, staked_in=token_address(owner=pool, mint=coin),
                   rewards_in=token_address(owner=pool, mint=reward))
    return Farm(chain=chain, program=program, admin=admin, coin=coin, reward=reward, pool=pool)


def test_shares_of_time_and_amount(farm: Farm) -> None:
    alice, bob = farm.person(), farm.person()
    farm.stake(person=alice, amount=100)
    farm.fund(WEEK * 10)
    farm.chain.advance(seconds=1000, slots=1)
    farm.stake(person=bob, amount=300)
    farm.chain.advance(seconds=1000, slots=1)
    assert farm.claim(alice) in (12_499, 12_500)  # 10,000 alone, then a quarter
    farm.unstake(person=alice, amount=100)
    farm.chain.advance(seconds=2 * WEEK, slots=1)
    assert farm.claim(alice) == 0
    assert WEEK * 10 - 12_500 - 3 <= farm.claim(bob) <= WEEK * 10 - 12_500


def test_a_late_stake_earns_nothing_of_the_past(farm: Farm) -> None:
    alice, mallory = farm.person(), farm.person()
    farm.stake(person=alice, amount=1)
    farm.fund(WEEK)
    farm.chain.advance(seconds=WEEK // 2, slots=1)
    farm.stake(person=mallory, amount=10**9)
    assert farm.claim(mallory) == 0
    farm.unstake(person=mallory, amount=10**9)
    assert farm.claim(mallory) == 0


def test_thieves(farm: Farm) -> None:
    alice, mallory = farm.person(), farm.person()
    farm.stake(person=alice, amount=100)
    with pytest.raises(expected_exception=TransactionFailed, match="not your stake"):
        farm.unstake(person=mallory, amount=100, position=farm.position(alice))
    farm.stake(person=mallory, amount=1)
    with pytest.raises(expected_exception=TransactionFailed, match="overflow"):
        farm.unstake(person=mallory, amount=2)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong account for stakes"):
        farm.program.stake(owner=mallory, pool=farm.pool, staked_in=token_address(owner=mallory, mint=farm.coin),
                           source=token_address(owner=mallory, mint=farm.coin), amount=100)


def test_random_use_like_exact_fractions(farm: Farm) -> None:
    rng = random.Random(3)
    people = [farm.person() for _ in range(4)]
    staked, earned = [0] * 4, [Fraction()] * 4
    claimed, funded, rate, ends = [0] * 4, 0, Fraction(), 0
    for _ in range(150):
        seconds = rng.choice([1, 60, 5000, 100_000])
        active = max(0, min(farm.chain.time + seconds, ends) - farm.chain.time)
        for i in range(4):
            earned[i] += rate * active * staked[i] / sum(staked) if sum(staked) else 0
        farm.chain.advance(seconds=seconds, slots=1)
        i, amount = rng.randrange(4), rng.choice([1, 1000, 10**6])
        action = rng.randrange(6)
        if action <= 1:
            farm.stake(person=people[i], amount=amount)
            staked[i] += amount
        elif action == 2:
            amount = rng.randrange(staked[i] + 1)
            farm.unstake(person=people[i], amount=amount)
            staked[i] -= amount
        elif action <= 4 and staked[i]:
            claimed[i] += farm.claim(people[i])
            assert earned[i] - 100 < claimed[i] <= earned[i]
        elif action == 5:
            rate = (rate * max(0, ends - farm.chain.time) + amount) / WEEK
            ends = farm.chain.time + WEEK
            funded += amount
            farm.fund(amount)
    assert 0 < sum(claimed) <= funded


def test_only_the_admin_changes_the_rate(farm: Farm) -> None:
    """Else somebody could spread the rewards over another week, again and again."""
    farm.fund(WEEK * 10)
    mallory = farm.person()
    source = farm.chain.mint_tokens(mint=farm.reward, owner=mallory, authority=farm.admin, amount=1)
    with pytest.raises(expected_exception=TransactionFailed, match="only the admin"):
        farm.program.fund(admin=mallory, pool=farm.pool, rewards_in=token_address(owner=farm.pool, mint=farm.reward),
                          source=source, amount=1)


def test_stakes_and_rewards_are_different_tokens(farm: Farm) -> None:
    pool: Address = farm.program.Pool.address(admin=farm.admin, stake_mint=farm.coin, reward_mint=farm.coin)
    tokens = token_address(owner=pool, mint=farm.coin)
    with pytest.raises(expected_exception=TransactionFailed, match="two different tokens are needed"):
        farm.program.create(admin=farm.admin, stake_mint=farm.coin, reward_mint=farm.coin, staked_in=tokens,
                            rewards_in=tokens)
