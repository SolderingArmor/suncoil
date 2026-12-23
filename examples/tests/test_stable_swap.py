"""Tests for stable_swap.py: the curve against exact numbers, and random
trades that must never take value out of the pool."""

import random
from fractions import Fraction
from math import prod
from pathlib import Path

import pytest

from suncoil.client import Address, Instruction, Keypair, LocalChain, Program, TransactionFailed, compute_unit_limit, token_address

UNIT = 10**6


def value_of(amounts: list[int], strength: int) -> Fraction:
    """The value D of the curve, by halving an interval: slow, but simple.
    strength * 27 * sum + D = strength * 27 * D + D ** 4 / (27 * product)"""
    def is_too_large(value: Fraction) -> bool:
        return strength * 27 * value + value**4 / (27 * prod(amounts)) > strength * 27 * sum(amounts) + value

    low, high = Fraction(0), Fraction(sum(amounts))
    while high - low > Fraction(1, 100):
        middle = Fraction(int((low + high) / 2 * 1000), 1000)
        low, high = (low, middle) if is_too_large(middle) else (middle, high)
    return low


class Pool:
    def __init__(self, chain: LocalChain, program: Program, strength: int = 100, fee: int = 4) -> None:
        self.chain, self.program, self.creator, self.strength = chain, program, chain.wallet(), strength
        self.share = Keypair()
        self.mints = [chain.create_mint(self.creator, 6) for _ in range(3)]
        self.address: Address = program.Pool.address(creator=self.creator, id=1)
        self.create(self.mints, self.share, 1, strength, fee)

    def create(self, mints: list[Address], share: Keypair, id: int, strength: int, fee: int) -> None:
        address = self.program.Pool.address(creator=self.creator, id=id)
        a, b, c = mints
        self.program.create_pool(
            creator=self.creator, share=share, mint_a=a, mint_b=b, mint_c=c, safe_a=token_address(address, a),
            safe_b=token_address(address, b), safe_c=token_address(address, c), id=id, strength=strength, fee=fee)
        self.chain.advance(slots=1)

    def person(self, amount: int = 10**15) -> Keypair:
        person = self.chain.wallet()
        for mint in self.mints:
            self.chain.mint_tokens(mint, person, self.creator, amount)
        self.chain.create_token_account(person, person, self.share.address)
        return person

    def accounts(self, person: Keypair) -> list[Address]:
        return [token_address(owner, mint) for owner in (person.address, self.address) for mint in self.mints]

    def add(self, person: Keypair, amounts: list[int], at_least: int = 0, accounts: list[Address] | None = None) -> int:
        adding = self.program.add.instruction(user=person, pool=self.address, share=self.share.address, amounts=amounts, at_least=at_least,
                                   shares_to=token_address(person, self.share.address), accounts=accounts or self.accounts(person))
        before = self.chain.token_balance(self.share.address, person)
        self.send(adding, person)
        return self.chain.token_balance(self.share.address, person) - before

    def send(self, instruction: Instruction, person: Keypair) -> None:
        receipt = self.chain.send(compute_unit_limit(1_400_000), instruction, signers=[person])
        self.chain.advance(slots=1)
        assert receipt.units < 600_000

    def remove(self, person: Keypair, shares: int, at_least: list[int] | None = None, accounts: list[Address] | None = None) -> None:
        self.program.remove(user=person, pool=self.address, share=self.share.address, shares=shares, at_least=at_least or [0, 0, 0],
                            shares_from=token_address(person, self.share.address), accounts=accounts or self.accounts(person))
        self.chain.advance(slots=1)

    def swap(self, person: Keypair, coin_in: int, coin_out: int, amount: int, at_least: int = 0) -> int:
        own, safes = self.accounts(person)[:3], self.accounts(person)[3:]
        before = self.held(person)[coin_out]
        swap = self.program.swap.instruction(user=person, pool=self.address, source=own[coin_in], safe_in=safes[coin_in],
                                    safe_out=safes[coin_out], target=own[coin_out], amount=amount, at_least=at_least)
        self.send(swap, person)
        return self.held(person)[coin_out] - before

    def amounts(self) -> list[int]:
        """As stored, which must be what is there."""
        amounts = [int(amount) for amount in self.program.Pool.at(self.address).amounts]
        assert amounts == [self.chain.token_balance(mint, self.address) for mint in self.mints]
        return amounts

    def shares(self) -> int:
        shares = int(self.program.Pool.at(self.address).shares)
        assert shares == self.chain.mint(self.share.address).supply
        return shares

    def held(self, person: Keypair) -> list[int]:
        return [self.chain.token_balance(mint, person) for mint in self.mints]


@pytest.fixture
def program(chain: LocalChain) -> Program:
    return chain.load(Path(__file__).parents[1] / "stable_swap.py")


def test_the_price_stays_close_to_one(chain: LocalChain, program: Program) -> None:
    pool = Pool(chain, program)
    ann = pool.person()
    assert pool.add(ann, [10**6 * UNIT] * 3) == 3 * 10**6 * UNIT
    received = pool.swap(ann, 0, 1, 10**5 * UNIT)
    assert 0.998 < received / (10**5 * UNIT) < 0.9996, "a tenth of the pool, and a fee of 0.04 %"
    for _ in range(12):
        pool.swap(ann, 0, 1, 10**5 * UNIT)
    assert pool.swap(ann, 0, 1, 10**5 * UNIT) < 0.5 * 10**5 * UNIT, "nearly empty"


@pytest.mark.parametrize("strength", [1, 100, 10_000])
@pytest.mark.parametrize("seed", range(3))
def test_the_curve(chain: LocalChain, program: Program, strength: int, seed: int) -> None:
    """Without a fee, a swap gives what the exact curve allows, or a bit less."""
    rng = random.Random(seed * 7 + strength)
    pool = Pool(chain, program, strength, fee=0)
    ann = pool.person()
    amounts = [rng.randint(1, 1000) * 10 ** rng.randint(4, 9) for _ in range(3)]
    shares = pool.add(ann, amounts)
    assert abs(shares - value_of(amounts, strength)) <= 2
    for _ in range(4):
        coin_in, coin_out = rng.sample(range(3), 2)
        amount = rng.randint(1000, 2 * pool.amounts()[coin_in] + 1000)
        before = pool.amounts()
        received = pool.swap(ann, coin_in, coin_out, amount)
        after = pool.amounts()
        assert after[coin_out] == before[coin_out] - received
        value = value_of(before, strength)
        assert value_of(after, strength) >= value - 1, "nothing was lost"
        after[coin_out] -= 5
        slack = max(3, value // 10**9)
        assert after[coin_out] < 1 or value_of(after, strength) <= value + slack + 5 * strength, "and nothing kept"


@pytest.mark.parametrize("seed", range(6))
def test_random_trades(chain: LocalChain, program: Program, seed: int) -> None:
    """A share never loses value, whatever people do."""
    rng = random.Random(seed)
    pool = Pool(chain, program, rng.choice([1, 50, 2000]), rng.choice([0, 4, 100]))
    people = [pool.person() for _ in range(3)]
    pool.add(people[0], [rng.randint(10**6, 10**12) for _ in range(3)])
    worth = value_of(pool.amounts(), pool.strength) / pool.shares()
    for _ in range(25):
        person, action, amounts = rng.choice(people), rng.random(), pool.amounts()
        own = chain.token_balance(pool.share.address, person)
        try:
            if action < 0.5:
                coin_in, coin_out = rng.sample(range(3), 2)
                pool.swap(person, coin_in, coin_out, rng.randint(1, amounts[coin_in]))
            elif action < 0.75:
                pool.add(person, [rng.choice([0, 1, rng.randint(0, 2 * amount)]) for amount in amounts])
            elif own > 1:
                pool.remove(person, rng.randint(1, own if person is not people[0] else own // 2))
        except TransactionFailed as failure:
            assert "too few shares" in str(failure) or "add something" in str(failure) or "the price has changed" in str(failure) \
                or "arithmetic overflow" in str(failure), failure
        now = value_of(pool.amounts(), pool.strength) / pool.shares()
        assert now >= worth * (1 - Fraction(3, 10**6)), "rounding, at most"
        worth = max(now, worth)


def test_going_in_and_out(chain: LocalChain, program: Program) -> None:
    """Adding one coin and taking all three is a swap, and pays for it."""
    pool = Pool(chain, program, fee=30)
    ann, mallory = pool.person(), pool.person()
    pool.add(ann, [10**12] * 3)
    before = sum(pool.held(mallory))
    shares = pool.add(mallory, [10**11, 0, 0])
    pool.remove(mallory, shares)
    lost = before - sum(pool.held(mallory))
    assert 10**11 * 0.001 < lost < 10**11 * 0.004


def test_the_last_one_out(chain: LocalChain, program: Program) -> None:
    pool = Pool(chain, program)
    ann = pool.person()
    before = pool.held(ann)
    shares = pool.add(ann, [10**9, 2 * 10**9, 3 * 10**9])
    pool.remove(ann, shares)
    assert pool.held(ann) == before and pool.amounts() == [0, 0, 0]
    with pytest.raises(TransactionFailed, match="begin with all three coins"):
        pool.add(ann, [10**9, 0, 10**9])
    pool.add(ann, [10**9, 1, 10**9])


def test_wrong_accounts(chain: LocalChain, program: Program) -> None:
    pool = Pool(chain, program)
    ann, mallory = pool.person(), pool.person()
    pool.add(ann, [10**9] * 3)
    own, safes = pool.accounts(mallory)[:3], pool.accounts(mallory)[3:]
    with pytest.raises(TransactionFailed, match="wrong safe"):
        pool.add(mallory, [10**6] * 3, accounts=[*own, *pool.accounts(ann)[:3]])
    with pytest.raises(TransactionFailed, match="wrong safe"):
        pool.add(mallory, [10**6] * 3, accounts=[*own, safes[0], safes[0], safes[2]])
    with pytest.raises(TransactionFailed, match="wrong accounts"):
        pool.add(mallory, [10**6] * 3, accounts=own)
    with pytest.raises(TransactionFailed):  # the coins of ann
        pool.add(mallory, [10**6] * 3, accounts=pool.accounts(ann))
    with pytest.raises(TransactionFailed):  # the shares of ann
        program.remove(user=mallory, pool=pool.address, share=pool.share.address, shares=1, at_least=[0, 0, 0],
                       shares_from=token_address(ann, pool.share.address), accounts=pool.accounts(mallory))
    with pytest.raises(TransactionFailed, match="wrong safes"):
        program.swap(user=mallory, pool=pool.address, source=own[0], safe_in=own[0], safe_out=safes[1], target=own[1],
                     amount=5000, at_least=0)
    with pytest.raises(TransactionFailed, match="swap two different coins"):
        program.swap(user=mallory, pool=pool.address, source=own[0], safe_in=safes[0], safe_out=safes[0], target=own[0],
                     amount=5000, at_least=0)
    with pytest.raises(TransactionFailed, match="the price has changed"):
        pool.swap(mallory, 0, 1, 10**6, at_least=10**6)
    with pytest.raises(TransactionFailed, match="the pool has changed"):
        pool.remove(ann, 3 * 10**6, at_least=[10**6 + 1, 0, 0])
    fake = chain.create_mint(mallory, 6)
    with pytest.raises(TransactionFailed, match="wrong accounts"):
        program.add(user=mallory, pool=pool.address, share=fake, shares_to=chain.create_token_account(mallory, mallory, fake),
                    amounts=[1, 1, 1], at_least=0, accounts=pool.accounts(mallory))


def test_wrong_pools(chain: LocalChain, program: Program) -> None:
    pool = Pool(chain, program)
    a, b, c = pool.mints
    with pytest.raises(TransactionFailed, match="three different coins"):
        pool.create([a, b, b], Keypair(), 2, 100, 4)
    with pytest.raises(TransactionFailed, match="the same decimals"):
        pool.create([a, b, chain.create_mint(pool.creator, 9)], Keypair(), 2, 100, 4)
    for strength, fee in ((0, 4), (10_001, 4), (100, 101)):
        with pytest.raises(TransactionFailed, match="a strength up to"):
            pool.create([a, b, c], Keypair(), 2, strength, fee)


def test_a_gift_changes_nothing(chain: LocalChain, program: Program) -> None:
    """Coins sent directly to a safe do not change the price of a share."""
    pool = Pool(chain, program)
    ann, bob = pool.person(), pool.person()
    pool.add(ann, [2, 2, 2])
    chain.transfer_tokens(pool.mints[0], ann, pool.address, 10**12)
    assert pool.add(bob, [10**6] * 3) >= 3 * 10**6 - 10


def test_too_few_shares(chain: LocalChain, program: Program) -> None:
    pool = Pool(chain, program)
    ann = pool.person()
    pool.add(person=ann, amounts=[10**9] * 3)
    with pytest.raises(TransactionFailed, match="add something"):
        pool.add(person=ann, amounts=[0, 0, 0])
    with pytest.raises(TransactionFailed, match="too few shares"):
        pool.add(person=ann, amounts=[10**6] * 3, at_least=3 * 10**6 + 1)
    assert pool.add(person=ann, amounts=[10**6] * 3, at_least=3 * 10**6) == 3 * 10**6


def test_nothing_is_left_after_the_fee(chain: LocalChain, program: Program) -> None:
    """The first coin is worth little here, because there is so much of it."""
    pool = Pool(chain, program)
    ann = pool.person()
    pool.add(person=ann, amounts=[10**12, 10**6, 10**6])
    for amounts in ([1, 1, 0], [2, 0, 0]):  # a loss, and a gain of less than one share
        with pytest.raises(TransactionFailed, match="too few shares"):
            pool.add(person=ann, amounts=amounts)
