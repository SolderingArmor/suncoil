"""Tests for liquidity_book.py: compared with exact fractions."""

import random
from fractions import Fraction
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, compute_unit_limit, token_address

STEP, FEE, BINS = 20, 30, 64


class Book:
    """One pool with bins from -128 to 127, and short ways to use it."""

    def __init__(self, chain: LocalChain) -> None:
        self.chain = chain
        self.program: Program = chain.load(Path(__file__).parents[1] / "liquidity_book.py")
        self.bank = chain.wallet()
        self.x, self.y = sorted(chain.create_mint(self.bank) for _ in range(2))
        self.address = self.program.Pool.address(mint_x=self.x, mint_y=self.y, step=STEP, fee=FEE)
        self.vaults = {mint: token_address(owner=self.address, mint=mint) for mint in (self.x, self.y)}
        self.program.create_pool(payer=self.bank, pool=self.address, mint_x=self.x, mint_y=self.y,
                                 vault_x=self.vaults[self.x], vault_y=self.vaults[self.y], step=STEP, fee=FEE, active=0)
        for index in range(-2, 2):
            self.program.create_bins(payer=self.bank, pool=self.address, index=index)

    def array(self, index: int) -> Address:
        address: Address = self.program.BinArray.address(pool=self.address, index=index)
        return address

    def position(self, person: Keypair, index: int) -> Address:
        address: Address = self.program.Position.address(pool=self.address, owner=person, index=index)
        return address

    def person(self) -> Keypair:
        person = self.chain.wallet()
        for mint in (self.x, self.y):
            self.chain.mint_tokens(mint=mint, owner=person, authority=self.bank, amount=10**13)
        return person

    def accounts(self, person: Keypair, bin_id: int) -> dict[str, object]:
        return {"owner": person, "pool": self.address, "array": self.array(bin_id // BINS),
                "position": self.position(person=person, index=bin_id // BINS), "vault_x": self.vaults[self.x],
                "vault_y": self.vaults[self.y], "user_x": token_address(owner=person, mint=self.x),
                "user_y": token_address(owner=person, mint=self.y)}

    def add(self, person: Keypair, bin_id: int, x: int, y: int) -> int:
        returned = self.program.add(**self.accounts(person=person, bin_id=bin_id), bin_id=bin_id, most_x=x,
                                    most_y=y).returned
        assert isinstance(returned, int)
        return returned

    def remove(self, person: Keypair, bin_id: int, shares: int) -> None:
        self.program.remove(**self.accounts(person=person, bin_id=bin_id), bin_id=bin_id, shares=shares)

    def swap(self, person: Keypair, is_x_in: bool, amount: int, arrays: list[int] | None = None,
             at_least: int = 0) -> int:
        mint_in, mint_out = (self.x, self.y) if is_x_in else (self.y, self.x)
        first = self.program.Pool.at(self.address).active // BINS
        arrays = arrays if arrays is not None else (list(range(first, -3, -1)) if is_x_in else list(range(first, 2)))
        swap = self.program.swap.instruction(
            user=person, pool=self.address, vault_in=self.vaults[mint_in], vault_out=self.vaults[mint_out],
            source=token_address(owner=person, mint=mint_in), target=token_address(owner=person, mint=mint_out),
            arrays=[self.array(index) for index in arrays], amount=amount, at_least=at_least)
        before = self.chain.token_balance(mint=mint_out, owner=person)
        self.chain.send(compute_unit_limit(1_400_000), swap)
        return self.chain.token_balance(mint=mint_out, owner=person) - before

    def bins(self) -> dict[int, tuple[int, int, int]]:
        found = {}
        for index in range(-2, 2):
            for i, item in enumerate(self.program.BinArray.at(self.array(index)).bins):
                if item.shares:
                    found[index * BINS + i] = (item.x, item.y, item.shares)
        return found


def price(bin_id: int) -> Fraction:
    return Fraction(numerator=10_000 + STEP, denominator=10_000) ** bin_id


def exact_swap(book: Book, is_x_in: bool, amount: int) -> Fraction | None:
    """What a swap gives without any rounding. None: there is not enough."""
    bins, active = book.bins(), book.program.Pool.at(book.address).active
    left, received = Fraction(amount), Fraction(0)
    while left > 0:
        if not -128 <= active < 128:
            return None
        x, y, _ = bins.get(active, (0, 0, 0))
        rate = price(active) if is_x_in else 1 / price(active)
        available = y if is_x_in else x
        most = available / rate / Fraction(numerator=10_000 - FEE, denominator=10_000)
        taken = min(left, most)
        received += taken * Fraction(numerator=10_000 - FEE, denominator=10_000) * rate
        left -= taken
        if left > 0:
            active += -1 if is_x_in else 1
    return received


@pytest.fixture
def book(chain: LocalChain) -> Book:
    return Book(chain)


@pytest.mark.parametrize(argnames="seed", argvalues=range(3))
def test_random_use(book: Book, seed: int) -> None:
    rng = random.Random(seed)
    people = [book.person() for _ in range(2)]
    shares: dict[tuple[int, int], int] = {}
    for _ in range(70):
        book.chain.advance(slots=1)
        who, bins = rng.randrange(2), book.bins()
        active = book.program.Pool.at(book.address).active
        action = rng.random()
        if action < 0.45 or not bins:
            bin_id = max(-128, min(127, active + rng.randrange(start=-70, stop=71)))
            amount = rng.choice([rng.randrange(start=1, stop=100), rng.randrange(start=1, stop=10**9)])
            x, y = amount if bin_id >= active else 0, amount if bin_id <= active else 0
            try:
                got = book.add(person=people[who], bin_id=bin_id, x=x, y=y)
            except TransactionFailed as failure:
                assert "too little" in str(failure)
                continue
            shares[who, bin_id] = shares.get((who, bin_id), 0) + got
        elif action < 0.6 and any(shares.values()):
            key = rng.choice([key for key, held in shares.items() if held])
            amount = rng.randrange(start=1, stop=shares[key] + 1)
            book.remove(person=people[key[0]], bin_id=key[1], shares=amount)
            shares[key] -= amount
        else:
            is_x_in, amount = (rng.random() < 0.5,
                               rng.choice([rng.randrange(start=1, stop=1000), rng.randrange(start=1, stop=2 * 10**9)]))
            exact = exact_swap(book=book, is_x_in=is_x_in, amount=amount)
            try:
                received = book.swap(person=people[who], is_x_in=is_x_in, amount=amount)
            except TransactionFailed as failure:
                assert "not enough in these bins" in str(failure) or "the price has changed" in str(failure)
                assert exact is None or exact < 2 or "not enough" in str(failure)
                continue
            assert exact is not None and exact - 200 <= received <= exact
        for bin_id, (x, y, total) in book.bins().items():
            assert total == sum(held for (_, other), held in shares.items() if other == bin_id)
            if bin_id in bins:  # a share is never worth less than before
                old_x, old_y, old_total = bins[bin_id]
                worth, old_worth = price(bin_id) * x + y, price(bin_id) * old_x + old_y
                assert worth * old_total * (1 + Fraction(numerator=1, denominator=2**50)) >= old_worth * total
        for mint, column in ((book.x, 0), (book.y, 1)):
            assert book.chain.token_balance(mint=mint,
                                            owner=book.address) == sum(item[column] for item in book.bins().values())
    for (who, bin_id), held in shares.items():
        if held:
            book.remove(person=people[who], bin_id=bin_id, shares=held)
    assert book.bins() == {}
    assert book.chain.token_balance(mint=book.x, owner=book.address) == book.chain.token_balance(
        mint=book.y, owner=book.address) == 0


def test_price_stays_inside_of_a_bin(book: Book) -> None:
    person = book.person()
    book.add(person=person, bin_id=0, x=10**9, y=10**9)
    assert [book.swap(person=person, is_x_in=True,
                      amount=10**6 + i) for i in range(3)] == [(10**6 + i) * 9970 // 10_000 for i in range(3)]


def test_a_long_way(book: Book) -> None:
    """Over 100 empty bins in one transaction."""
    person = book.person()
    book.add(person=person, bin_id=0, x=0, y=1000)
    book.add(person=person, bin_id=-100, x=0, y=10**9)
    assert book.swap(person=person, is_x_in=True, amount=10**6) > 0
    assert book.program.Pool.at(book.address).active == -100


def test_wrong_bins(book: Book) -> None:
    person = book.person()
    book.add(person=person, bin_id=0, x=1000, y=1000)
    book.add(person=person, bin_id=-1, x=0, y=1000)
    with pytest.raises(expected_exception=TransactionFailed, match="not enough in these bins"):
        book.swap(person=person, is_x_in=True, amount=1500, arrays=[-1])  # tries to skip the active bin
    with pytest.raises(expected_exception=TransactionFailed, match="not enough in these bins"):
        book.swap(person=person, is_x_in=True, amount=1500, arrays=[0, 0])
    assert book.swap(person=person, is_x_in=True, amount=1500, arrays=[0, 0, -1, -1]) > 1400
    with pytest.raises(expected_exception=TransactionFailed, match="above the price are only x"):
        book.add(person=person, bin_id=5, x=0, y=1000)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong bins"):
        book.program.add(**{**book.accounts(person=person, bin_id=0), "array": book.array(1)}, bin_id=0, most_x=1,
                         most_y=1)


def test_only_own_shares(book: Book) -> None:
    alice, mallory = book.person(), book.person()
    shares = book.add(person=alice, bin_id=0, x=1000, y=1000)
    with pytest.raises(expected_exception=TransactionFailed, match="not your position"):
        book.program.remove(**{**book.accounts(person=mallory, bin_id=0),
                               "position": book.position(person=alice, index=0)}, bin_id=0, shares=shares)
    with pytest.raises(TransactionFailed):
        book.remove(person=alice, bin_id=0, shares=shares + 1)


def test_settings_of_a_pool(book: Book) -> None:
    def create(mint_x: Address, mint_y: Address, step: int = STEP, fee: int = 0, active: int = 0) -> None:
        pool: Address = book.program.Pool.address(mint_x=mint_x, mint_y=mint_y, step=step, fee=fee)
        book.program.create_pool(payer=book.bank, pool=pool, mint_x=mint_x, mint_y=mint_y,
                                 vault_x=token_address(owner=pool, mint=mint_x),
                                 vault_y=token_address(owner=pool, mint=mint_y), step=step, fee=fee, active=active)

    with pytest.raises(expected_exception=TransactionFailed, match="pass the mint with the smaller address first"):
        create(mint_x=book.y, mint_y=book.x)
    wrong_settings: list[dict[str, int]] = [
        {"step": 0}, {"step": 101}, {"fee": 1000}, {"active": 4001}, {"active": -4001},
    ]
    for wrong in wrong_settings:
        with pytest.raises(expected_exception=TransactionFailed, match="wrong settings"):
            create(mint_x=book.x, mint_y=book.y, **wrong)
    create(mint_x=book.x, mint_y=book.y, step=100, fee=999, active=4000)
    create(mint_x=book.x, mint_y=book.y, step=1, fee=999, active=-4000)


def test_prices_that_are_too_far_away(book: Book) -> None:
    person = book.person()
    for farthest, too_far, x, y in ((4000, 4001, 1000, 0), (-4000, -4001, 0, 1000)):
        book.program.create_bins(payer=book.bank, pool=book.address, index=farthest // BINS)
        with pytest.raises(expected_exception=TransactionFailed, match="this price is too far away"):
            book.add(person=person, bin_id=too_far, x=x, y=y)
        book.add(person=person, bin_id=farthest, x=x, y=y)


def test_wrong_amounts(book: Book) -> None:
    person = book.person()
    with pytest.raises(expected_exception=TransactionFailed, match="below the price are only y"):
        book.add(person=person, bin_id=-1, x=1000, y=1000)
    with pytest.raises(expected_exception=TransactionFailed, match="too little"):
        book.add(person=person, bin_id=0, x=0, y=0)
    book.add(person=person, bin_id=0, x=1000, y=1000)
    with pytest.raises(expected_exception=TransactionFailed, match="too little"):
        book.add(person=person, bin_id=0, x=1000, y=0)  # the bin has both tokens
    with pytest.raises(expected_exception=TransactionFailed, match="nothing to remove"):
        book.remove(person=person, bin_id=0, shares=0)


def test_a_swap_gives_enough_or_nothing(book: Book) -> None:
    person = book.person()
    book.add(person=person, bin_id=0, x=10**6, y=10**6)
    with pytest.raises(expected_exception=TransactionFailed, match="the price has changed"):
        book.swap(person=person, is_x_in=True, amount=1000, at_least=998)
    assert book.swap(person=person, is_x_in=True, amount=1000, at_least=997) == 997
    with pytest.raises(expected_exception=TransactionFailed, match="the price has changed"):
        book.swap(person=person, is_x_in=True, amount=1)  # the fee takes all of it
