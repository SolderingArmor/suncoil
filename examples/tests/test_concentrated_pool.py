"""Tests for concentrated_pool.py: compared with a model that calculates with
80 digits and pays the fees to each position directly."""

import random
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal, localcontext
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, compute_unit_limit, token_address

FEE = 3000  # of 1,000,000


class Pool:
    """One pool, and short ways to use it."""

    def __init__(self, chain: LocalChain, first_tick: int = 0) -> None:
        self.chain = chain
        self.program: Program = chain.load(Path(__file__).parents[1] / "concentrated_pool.py")
        self.bank = chain.wallet()
        self.a, self.b = sorted(chain.create_mint(self.bank) for _ in range(2))
        self.address = self.program.Pool.address(mint_a=self.a, mint_b=self.b, fee=FEE)
        self.vaults = {mint: token_address(self.address, mint) for mint in (self.a, self.b)}
        self.program.create_pool(payer=self.bank, pool=self.address, mint_a=self.a, mint_b=self.b,
                                 vault_a=self.vaults[self.a], vault_b=self.vaults[self.b], fee=FEE, first_tick=first_tick)

    def person(self) -> Keypair:
        person = self.chain.wallet()
        for mint in (self.a, self.b):
            self.chain.mint_tokens(mint, person, self.bank, 10**18)
        return person

    def accounts(self, person: Keypair, lower: int, upper: int) -> dict[str, object]:
        position = self.program.Position.address(pool=self.address, owner=person, lower=lower, upper=upper)
        return {"owner": person, "pool": self.address, "position": position, "vault_a": self.vaults[self.a],
                "vault_b": self.vaults[self.b], "user_a": token_address(person, self.a),
                "user_b": token_address(person, self.b)}

    def holds(self, owner: Keypair | Address) -> tuple[int, int]:
        return self.chain.token_balance(self.a, owner), self.chain.token_balance(self.b, owner)

    def add(self, person: Keypair, lower: int, upper: int, liquidity: int) -> tuple[int, int]:
        before = self.holds(person)
        self.program.add(**self.accounts(person, lower, upper), lower=lower, upper=upper, liquidity=liquidity,
                         most_a=2**63, most_b=2**63)
        after = self.holds(person)
        return before[0] - after[0], before[1] - after[1]

    def remove(self, person: Keypair, lower: int, upper: int, liquidity: int) -> tuple[int, int]:
        before = self.holds(person)
        self.program.remove(**self.accounts(person, lower, upper), liquidity=liquidity, least_a=0, least_b=0)
        after = self.holds(person)
        return after[0] - before[0], after[1] - before[1]

    def swap(self, person: Keypair, is_b_in: bool, amount: int, at_least: int = 0) -> int:
        mint_in, mint_out = (self.b, self.a) if is_b_in else (self.a, self.b)
        swap = self.program.swap.instruction(
            user=person, pool=self.address, vault_in=self.vaults[mint_in], vault_out=self.vaults[mint_out],
            source=token_address(person, mint_in), target=token_address(person, mint_out), amount=amount,
            at_least=at_least)
        before = self.chain.token_balance(mint_out, person)
        self.chain.send(compute_unit_limit(1_400_000), swap)
        return self.chain.token_balance(mint_out, person) - before


@dataclass
class Position:
    lower: int
    upper: int
    liquidity: int = 0
    fees_a: Decimal = Decimal(0)
    fees_b: Decimal = Decimal(0)


def root(tick: int) -> Decimal:
    return (Decimal("1.0001") ** tick).sqrt()


class Model:
    """Exact, and slow: it asks every position at each step."""

    def __init__(self, first_tick: int = 0) -> None:
        self.price = root(first_tick)
        self.positions: dict[tuple[int, int, int], Position] = {}

    def swap(self, is_b_in: bool, amount: int) -> Decimal | None:
        left, received = Decimal(amount), Decimal(0)
        keep = 1 - Decimal(FEE) / 1_000_000
        price, fees = self.price, []
        while left > 0:
            ends = {root(t) for p in self.positions.values() if p.liquidity for t in (p.lower, p.upper)}
            ahead = [e for e in ends if (e > price if is_b_in else e < price)]
            if not ahead:
                return None
            end = min(ahead) if is_b_in else max(ahead)
            low, high = min(price, end), max(price, end)
            active = [p for p in self.positions.values() if p.liquidity and root(p.lower) <= low and high <= root(p.upper)]
            liquidity = sum(p.liquidity for p in active)
            if liquidity == 0:
                price = end
                continue
            needed = liquidity * (high - low if is_b_in else 1 / low - 1 / high) / keep
            taken = min(left, needed)
            if taken == needed:
                reached = end
            elif is_b_in:
                reached = price + taken * keep / liquidity
            else:
                reached = 1 / (1 / price + taken * keep / liquidity)
            received += liquidity * abs(1 / price - 1 / reached if is_b_in else price - reached)
            fees += [(p, is_b_in, taken * (1 - keep) * p.liquidity / liquidity) for p in active]
            left -= taken
            price = reached
        self.price = price
        for position, is_b, fee in fees:
            if is_b:
                position.fees_b += fee
            else:
                position.fees_a += fee
        return received

    def amounts(self, lower: int, upper: int, liquidity: int) -> tuple[Decimal, Decimal]:
        middle = min(max(self.price, root(lower)), root(upper))
        return liquidity * (1 / middle - 1 / root(upper)), liquidity * (middle - root(lower))


def is_close(found: int, exact: Decimal, steps: int = 1, rate: Decimal = Decimal(1)) -> bool:
    """Each step may round one unit away, of either token. ``rate`` is what a
    unit of the other token is worth."""
    return abs(found - exact) <= 5 * steps * (1 + rate) + abs(exact) / 10**9


@pytest.mark.parametrize("seed, first_tick", [(1, 0), (2, 5000), (3, -30_000), (4, 90_000)])
def test_like_the_model(chain: LocalChain, seed: int, first_tick: int) -> None:
    rng = random.Random(seed)
    pool, model = Pool(chain, first_tick), Model(first_tick)
    people = [pool.person() for _ in range(2)]
    swaps = 0
    with localcontext() as context:
        context.prec = 80
        model.price = root(first_tick)
        for _ in range(90):
            chain.advance(slots=1)
            who, action = rng.randrange(2), rng.random()
            held = [key for key, p in model.positions.items() if p.liquidity]
            if action < 0.3 or not held:
                lower = first_tick + rng.randrange(-20, 20) * 100
                upper = lower + rng.randrange(1, 20) * 100
                liquidity = rng.randrange(10**6, 10**12)
                exact = model.amounts(lower, upper, liquidity)
                paid = pool.add(people[who], lower, upper, liquidity)
                rate = model.price**2
                assert is_close(paid[0], exact[0], swaps + 1, 1 / rate) and is_close(paid[1], exact[1], swaps + 1, rate)
                model.positions.setdefault((who, lower, upper), Position(lower, upper)).liquidity += liquidity
            elif action < 0.5:
                key = rng.choice(held)
                position = model.positions[key]
                liquidity = rng.choice([0, position.liquidity, rng.randrange(position.liquidity)])
                a, b = model.amounts(position.lower, position.upper, liquidity)
                got = pool.remove(people[key[0]], position.lower, position.upper, liquidity)
                rate = model.price**2
                assert is_close(got[0], a + position.fees_a, swaps + 1, 1 / rate)
                assert is_close(got[1], b + position.fees_b, swaps + 1, rate)
                position.fees_a = position.fees_b = Decimal(0)
                position.liquidity -= liquidity
            else:
                is_b_in, amount = rng.random() < 0.5, rng.choice([rng.randrange(1, 100), rng.randrange(1, 10**11)])
                before, untouched = model.price, deepcopy(model)
                rate = 1 / before**2 if is_b_in else before**2
                expected = model.swap(is_b_in, amount)
                try:
                    received = pool.swap(people[who], is_b_in, amount)
                except TransactionFailed as failure:
                    if "the price has changed" in str(failure):  # nothing would come out
                        assert expected is not None and expected < 1 + rate
                    else:
                        assert "not enough liquidity" in str(failure) and expected is None
                    model = untouched
                    continue
                assert expected is not None and is_close(received, expected, 20, rate)
                assert received <= expected + 1  # rounding is never for the trader
                swaps += 1
        for (who, lower, upper), position in model.positions.items():
            if position.liquidity:
                pool.remove(people[who], lower, upper, position.liquidity)
    state = pool.program.Pool.at(pool.address)
    assert (state.liquidity, state.below, state.ticks) == (0, 0, [])
    left_a, left_b = pool.holds(pool.address)  # everybody got everything but rounding
    assert left_a < 5000 * (1 + 1 / model.price**2) and left_b < 5000 * (1 + model.price**2)


def test_nobody_wins_by_swapping_back(chain: LocalChain) -> None:
    pool = Pool(chain)
    owner, trader = pool.person(), pool.person()
    pool.add(owner, -1000, 1000, 10**9)
    pool.add(owner, -100, 100, 10**10)
    rng = random.Random(8)
    for _ in range(40):
        chain.advance(slots=1)
        amount = rng.randrange(2, 10**7)
        bought = pool.swap(trader, True, amount)
        assert pool.swap(trader, False, bought) < amount


def test_a_far_tick_does_not_block_swaps(chain: LocalChain) -> None:
    """The way to the next tick needs more tokens than a u64 can count."""
    pool = Pool(chain)
    owner = pool.person()
    pool.add(owner, -200_000, 200_000, 2**58)
    assert 990 <= pool.swap(owner, True, 1000) <= 997
    assert 990 <= pool.swap(owner, False, 1000) <= 997


def test_attacks(chain: LocalChain) -> None:
    pool = Pool(chain)
    alice, mallory = pool.person(), pool.person()
    pool.add(alice, -100, 100, 10**10)
    pool.swap(mallory, True, 10**6)
    accounts = {**pool.accounts(alice, -100, 100), "owner": mallory, "user_a": token_address(mallory, pool.a),
                "user_b": token_address(mallory, pool.b)}
    with pytest.raises(TransactionFailed, match="not your position"):
        pool.program.remove(**accounts, liquidity=1, least_a=0, least_b=0)
    # A position that is opened after a swap gets nothing of its fees.
    paid = pool.add(mallory, -100, 100, 10**10)
    got = pool.remove(mallory, -100, 100, 10**10)
    assert got[0] <= paid[0] and got[1] <= paid[1]
    with pytest.raises(TransactionFailed, match="not enough"):
        pool.remove(alice, -100, 100, 10**10 + 1)
    with pytest.raises(TransactionFailed, match="the price has changed"):
        pool.swap(mallory, True, 1000, at_least=1000)
    assert pool.remove(alice, -100, 100, 0)[1] in (2999, 3000)  # 0.3 % of the swap
    assert pool.remove(alice, -100, 100, 0) == (0, 0)


def test_limits_when_the_price_moves(chain: LocalChain) -> None:
    pool = Pool(chain)
    alice = pool.person()
    accounts = pool.accounts(alice, -100, 100)
    with pytest.raises(TransactionFailed, match="the price has changed"):
        pool.program.add(**accounts, lower=-100, upper=100, liquidity=10**9, most_a=1, most_b=2**63)
    pool.add(alice, -100, 100, 10**9)
    with pytest.raises(TransactionFailed, match="the price has changed"):
        pool.program.remove(**accounts, liquidity=10**9, least_a=0, least_b=10**9)


def test_settings_of_a_pool(chain: LocalChain) -> None:
    pool = Pool(chain)

    def create(mint_a: Address, mint_b: Address, fee: int = 0, first_tick: int = 0) -> None:
        address: Address = pool.program.Pool.address(mint_a=mint_a, mint_b=mint_b, fee=fee)
        pool.program.create_pool(payer=pool.bank, pool=address, mint_a=mint_a, mint_b=mint_b,
                                 vault_a=token_address(owner=address, mint=mint_a),
                                 vault_b=token_address(owner=address, mint=mint_b), fee=fee, first_tick=first_tick)

    with pytest.raises(TransactionFailed, match="pass the mint with the smaller address first"):
        create(mint_a=pool.b, mint_b=pool.a)
    wrong_settings: list[dict[str, int]] = [{"fee": 100_000}, {"first_tick": 200_000}, {"first_tick": -200_000}]
    for wrong in wrong_settings:
        with pytest.raises(TransactionFailed, match="wrong settings"):
            create(mint_a=pool.a, mint_b=pool.b, **wrong)
    create(mint_a=pool.a, mint_b=pool.b, fee=99_999, first_tick=199_999)
    create(mint_a=pool.a, mint_b=pool.b, fee=99_998, first_tick=-199_999)


def test_wrong_positions(chain: LocalChain) -> None:
    pool = Pool(chain)
    alice = pool.person()
    for lower, upper in ((100, 100), (100, -100), (-200_001, 100), (-100, 200_001)):
        with pytest.raises(TransactionFailed, match="wrong range"):
            pool.add(person=alice, lower=lower, upper=upper, liquidity=1000)
    with pytest.raises(TransactionFailed, match="nothing to add"):
        pool.add(person=alice, lower=-100, upper=100, liquidity=0)
    pool.add(person=alice, lower=-200_000, upper=200_000, liquidity=1)
