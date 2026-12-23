"""Tests for liquidity_pool.py: random use by several people, and attacks."""

import random
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, token_address


class Pool:
    """One pool, and short ways to use it."""

    def __init__(self, chain: LocalChain, fee: int = 30) -> None:
        self.chain = chain
        self.program: Program = chain.load(Path(__file__).parents[1] / "liquidity_pool.py")
        self.bank = chain.wallet()
        self.a, self.b = sorted(chain.create_mint(self.bank) for _ in range(2))
        self.address = self.program.Pool.address(mint_a=self.a, mint_b=self.b, fee=fee)
        self.vault_a, self.vault_b = (token_address(owner=self.address, mint=mint) for mint in (self.a, self.b))
        shares = Keypair()
        self.shares = shares.address
        self.program.create_pool(payer=self.bank, pool=self.address, mint_a=self.a, mint_b=self.b, share_mint=shares,
                                 vault_a=self.vault_a, vault_b=self.vault_b, fee=fee)

    def person(self, a: int = 10**12, b: int = 10**12) -> Keypair:
        person = self.chain.wallet()
        self.chain.mint_tokens(mint=self.a, owner=person, authority=self.bank, amount=a)
        self.chain.mint_tokens(mint=self.b, owner=person, authority=self.bank, amount=b)
        self.chain.create_token_account(payer=person, owner=person, mint=self.shares)
        return person

    def accounts(self, person: Keypair) -> dict[str, object]:
        return {"user": person, "pool": self.address, "share_mint": self.shares, "vault_a": self.vault_a,
                "vault_b": self.vault_b, "user_a": token_address(owner=person, mint=self.a),
                "user_b": token_address(owner=person, mint=self.b),
                "user_shares": token_address(owner=person, mint=self.shares)}

    def add(self, person: Keypair, a: int, b: int, at_least: int = 0) -> int:
        returned = self.program.add(**self.accounts(person), most_a=a, most_b=b, at_least=at_least).returned
        assert isinstance(returned, int)
        return returned

    def remove(self, person: Keypair, shares: int, least_a: int = 0, least_b: int = 0) -> None:
        self.program.remove(**self.accounts(person), shares=shares, least_a=least_a, least_b=least_b)

    def swap(self, person: Keypair, is_a_in: bool, amount: int, at_least: int = 0, **changes: Address) -> int:
        mints, vaults = [self.a, self.b], [self.vault_a, self.vault_b]
        if not is_a_in:
            mints, vaults = mints[::-1], vaults[::-1]
        accounts = {"vault_in": vaults[0], "vault_out": vaults[1], "source": token_address(owner=person, mint=mints[0]),
                    "target": token_address(owner=person, mint=mints[1]), **changes}
        returned = self.program.swap(user=person, pool=self.address, amount=amount, at_least=at_least, **accounts).returned
        assert isinstance(returned, int)
        return returned

    def reserves(self) -> tuple[int, int]:
        return (self.chain.token_balance(mint=self.a, owner=self.address),
                self.chain.token_balance(mint=self.b, owner=self.address))

    def holds(self, person: Keypair) -> tuple[int, int, int]:
        a, b, shares = (self.chain.token_balance(mint=mint, owner=person) for mint in (self.a, self.b, self.shares))
        return a, b, shares


@pytest.fixture
def pool(chain: LocalChain) -> Pool:
    return Pool(chain)


def test_a_share_never_loses_value(pool: Pool) -> None:
    rng = random.Random(3)
    people = [pool.person() for _ in range(3)]
    pool.add(person=people[0], a=5 * 10**8, b=2 * 10**9)
    for _ in range(150):
        person = rng.choice(people)
        a, b = pool.reserves()
        shares = pool.program.Pool.at(pool.address).shares
        action = rng.random()
        try:
            if action < 0.3:
                pool.add(person=person, a=rng.randrange(start=1, stop=10**9), b=rng.randrange(start=1, stop=10**9))
            elif action < 0.5:
                held = pool.holds(person)[2]
                pool.remove(person=person, shares=rng.randrange(start=1, stop=held + 1) if held else 0)
            else:
                pool.swap(person=person, is_a_in=rng.random() < 0.5,
                          amount=rng.choice([1, 50, rng.randrange(start=1, stop=10**9)]))
        except TransactionFailed as failure:
            assert "too few shares" in str(failure) or "the price has changed" in str(failure)
            continue
        new_a, new_b = pool.reserves()
        new_shares = pool.program.Pool.at(pool.address).shares
        assert new_a * new_b * shares**2 >= a * b * new_shares**2
        assert new_shares == 1000 + sum(pool.holds(person)[2] for person in people)
    for person in people:
        pool.remove(person=person, shares=pool.holds(person)[2])
    assert pool.program.Pool.at(pool.address).shares == 1000
    assert all(amount > 0 for amount in pool.reserves())


def test_swap_matches_the_formula(pool: Pool) -> None:
    person = pool.person()
    pool.add(person=person, a=10**9, b=4 * 10**9)
    for is_a_in, amount in [(True, 10**6), (False, 12345), (True, 10**9), (False, 10**11)]:
        a, b = pool.reserves()
        reserve_in, reserve_out = (a, b) if is_a_in else (b, a)
        after_fee = amount * 9970
        assert pool.swap(person=person, is_a_in=is_a_in,
                         amount=amount) == reserve_out * after_fee // (reserve_in * 10_000 + after_fee)


def test_first_shares_cannot_be_made_expensive(pool: Pool) -> None:
    """The classic attack: own the only share, then send tokens to the pool so
    that the next person's deposit is worth less than one share."""
    mallory, alice = pool.person(), pool.person()
    with pytest.raises(expected_exception=TransactionFailed, match="add more"):
        pool.add(person=mallory, a=1, b=1)
    pool.add(person=mallory, a=1001, b=1001)
    pool.chain.mint_tokens(mint=pool.a, owner=pool.address, authority=pool.bank, amount=10**9)
    pool.chain.mint_tokens(mint=pool.b, owner=pool.address, authority=pool.bank, amount=10**9)
    before = pool.holds(alice)
    shares = pool.add(person=alice, a=10**9, b=10**9)
    pool.remove(person=alice, shares=shares)
    after = pool.holds(alice)
    assert before[0] - after[0] < 10**9 // 500  # rounding costs less than 0.2 %
    mine = pool.holds(mallory)[2]
    pool.remove(person=mallory, shares=mine)
    assert pool.reserves()[0] > 9 * 10**8  # the attack is paid by the attacker


def test_limits(pool: Pool) -> None:
    person = pool.person()
    shares = pool.add(person=person, a=10**6, b=10**6)
    with pytest.raises(expected_exception=TransactionFailed, match="too few shares"):
        pool.add(person=person, a=10**6, b=10**6, at_least=shares * 2)
    with pytest.raises(expected_exception=TransactionFailed, match="the pool has changed"):
        pool.remove(person=person, shares=1000, least_a=1001)
    with pytest.raises(expected_exception=TransactionFailed, match="the price has changed"):
        pool.swap(person=person, is_a_in=True, amount=1000, at_least=1000)
    with pytest.raises(TransactionFailed):
        pool.remove(person=person, shares=shares + 1)


def test_wrong_accounts(pool: Pool) -> None:
    person = pool.person()
    pool.add(person=person, a=10**6, b=10**6)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong vaults"):
        pool.swap(person=person, is_a_in=True, amount=1000, vault_out=pool.vault_a)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong vaults"):
        pool.swap(person=person, is_a_in=True, amount=1000, vault_in=token_address(owner=person, mint=pool.a))
    decoy = Pool(pool.chain)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong vaults"):
        pool.swap(person=person, is_a_in=True, amount=1000, vault_in=decoy.vault_a)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong shares"):
        pool.program.remove(**{**pool.accounts(person), "share_mint": decoy.shares}, shares=1, least_a=0, least_b=0)


def test_settings_of_a_pool(pool: Pool) -> None:
    def create(mint_a: Address, mint_b: Address, fee: int) -> None:
        address: Address = pool.program.Pool.address(mint_a=mint_a, mint_b=mint_b, fee=fee)
        pool.program.create_pool(payer=pool.bank, pool=address, mint_a=mint_a, mint_b=mint_b, share_mint=Keypair(),
                                 vault_a=token_address(owner=address, mint=mint_a),
                                 vault_b=token_address(owner=address, mint=mint_b), fee=fee)

    with pytest.raises(expected_exception=TransactionFailed, match="pass the mint with the smaller address first"):
        create(mint_a=pool.b, mint_b=pool.a, fee=30)
    with pytest.raises(expected_exception=TransactionFailed, match="the fee is too high"):
        create(mint_a=pool.a, mint_b=pool.b, fee=1000)
    create(mint_a=pool.a, mint_b=pool.b, fee=999)
