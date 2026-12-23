"""Tests for batch_auction.py: the price against a search of all prices, and
random batches in which nobody may lose."""

import random
from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, compute_unit_limit, token_address

NOW = 1_800_000_000
UNIT = 10**6
RICH = 10**15


@dataclass
class Order:
    owner: Keypair
    side: str
    amount: int
    limit: int


def cost(amount: int, price: int) -> int:
    return -(-amount * price // UNIT)


class Batch:
    def __init__(self, chain: LocalChain, program: Program, smallest: int = 1) -> None:
        self.chain, self.program, self.creator = chain, program, chain.wallet()
        self.token, self.money = (chain.create_mint(authority=self.creator, decimals=6),
                                  chain.create_mint(authority=self.creator, decimals=6))
        self.address: Address = program.Batch.address(creator=self.creator, id=1)
        self.token_safe, self.money_safe = (token_address(owner=self.address, mint=mint)
                                            for mint in (self.token, self.money))
        program.create(creator=self.creator, token=self.token, money=self.money, token_safe=self.token_safe,
                       money_safe=self.money_safe, id=1, ends_at=chain.time + 60, smallest=smallest)
        self.orders: list[Order] = []

    def person(self) -> Keypair:
        person = self.chain.wallet()
        for mint in (self.token, self.money):
            self.chain.mint_tokens(mint=mint, owner=person, authority=self.creator, amount=RICH)
        return person

    def order(self, owner: Keypair, side: str, amount: int, limit: int) -> int:
        mint, safe = (self.money, self.money_safe) if side == "BUY" else (self.token, self.token_safe)
        number = self.program.order(owner=owner, batch=self.address, source=token_address(owner=owner, mint=mint),
                                    safe=safe,
                                    side=self.program.Side[side], amount=amount, limit=limit).returned
        self.chain.advance(slots=1)
        self.orders.append(Order(owner=owner, side=side, amount=amount, limit=limit))
        return int(number)

    def match(self) -> int:
        self.chain.set_time(self.program.Batch.at(self.address).ends_at)
        receipt = self.chain.send(compute_unit_limit(1_400_000), self.program.match_orders.instruction(batch=self.address))
        self.chain.advance(slots=1)
        assert receipt.units < 1_000_000
        price: int = self.program.Batch.at(self.address).price
        return price

    def settle(self, number: int, owner: Keypair | None = None) -> None:
        owner = owner or self.orders[number].owner
        self.program.settle(batch=self.address, token_safe=self.token_safe, money_safe=self.money_safe, number=number,
                            tokens_to=token_address(owner=owner, mint=self.token),
                            money_to=token_address(owner=owner, mint=self.money))
        self.chain.advance(slots=1)

    def close(self, creator: Keypair | None = None) -> None:
        creator = creator or self.creator
        for mint in (self.token, self.money):
            self.chain.create_token_account(payer=creator, owner=creator, mint=mint)
        self.program.close(creator=creator, batch=self.address, token_safe=self.token_safe, money_safe=self.money_safe,
                           tokens_to=token_address(owner=creator, mint=self.token),
                           money_to=token_address(owner=creator, mint=self.money))

    def held(self, person: Keypair) -> tuple[int, int]:
        return (self.chain.token_balance(mint=self.token, owner=person),
                self.chain.token_balance(mint=self.money, owner=person))


@pytest.fixture
def program(chain: LocalChain) -> Program:
    chain.set_time(NOW)
    return chain.load(Path(__file__).parents[1] / "batch_auction.py")


def test_one_price_for_all(chain: LocalChain, program: Program) -> None:
    batch = Batch(chain=chain, program=program)
    ann, bob, cid = batch.person(), batch.person(), batch.person()
    batch.order(owner=ann, side="BUY", amount=100 * UNIT, limit=12 * UNIT)
    batch.order(owner=bob, side="BUY", amount=100 * UNIT, limit=10 * UNIT)
    batch.order(owner=cid, side="SELL", amount=150 * UNIT, limit=9 * UNIT)
    assert batch.match() == 10 * UNIT, "both buyers accept it, so 150 are traded"
    for number in range(3):
        batch.settle(number)
    assert batch.held(ann) == (RICH + 100 * UNIT, RICH - 1000 * UNIT)
    assert batch.held(bob) == (RICH + 50 * UNIT, RICH - 500 * UNIT)
    assert batch.held(cid) == (RICH - 150 * UNIT, RICH + 1500 * UNIT)
    batch.close()
    assert chain.account(batch.address) is None and chain.account(batch.money_safe) is None


def test_no_trade(chain: LocalChain, program: Program) -> None:
    batch = Batch(chain=chain, program=program)
    ann, bob = batch.person(), batch.person()
    batch.order(owner=ann, side="BUY", amount=5, limit=7 * UNIT)
    batch.order(owner=bob, side="SELL", amount=5, limit=8 * UNIT)
    batch.match()
    batch.settle(1)
    batch.settle(0)
    assert batch.held(ann) == batch.held(bob) == (RICH, RICH)
    batch.close()


def test_an_empty_batch(chain: LocalChain, program: Program) -> None:
    batch = Batch(chain=chain, program=program)
    with pytest.raises(expected_exception=TransactionFailed, match="settle all orders first"):
        batch.close()
    assert batch.match() == 0
    batch.close()


@pytest.mark.parametrize(argnames="seed", argvalues=range(10))
def test_random_batches(chain: LocalChain, program: Program, seed: int) -> None:
    rng = random.Random(seed)
    batch = Batch(chain=chain, program=program)
    people = [batch.person() for _ in range(4)]
    for _ in range(rng.choice([2, 10, 32])):
        limit = rng.choice([rng.randint(a=1, b=3 * UNIT), rng.randint(a=8, b=12) * UNIT // 10])
        batch.order(owner=rng.choice(people), side=rng.choice(["BUY", "SELL"]),
                    amount=rng.randint(a=1, b=10**rng.randint(a=1, b=9)), limit=limit)

    def volume(price: int) -> int:
        bought = sum(order.amount for order in batch.orders if order.side == "BUY" and order.limit >= price)
        return min(bought, sum(order.amount for order in batch.orders if order.side == "SELL" and order.limit <= price))

    price = batch.match()
    best = max(volume(order.limit + change) for order in batch.orders for change in (-1, 0, 1))
    state = program.Batch.at(batch.address)
    assert volume(price) == best == state.traded
    for order, stored in zip(batch.orders, state.orders):
        accepts = order.limit >= price if order.side == "BUY" else order.limit <= price
        assert stored.filled <= (order.amount if accepts else 0)
        better = [other for other in state.orders if other.side == stored.side
                  and (other.limit > stored.limit if order.side == "BUY" else other.limit < stored.limit)]
        assert stored.filled == 0 or all(other.filled == other.amount for other in better), "better prices first"
    for side in ("BUY", "SELL"):
        assert sum(stored.filled for order, stored in zip(batch.orders, state.orders) if order.side == side) == best

    expected = {person.address: [RICH, RICH] for person in people}
    for order, stored in zip(batch.orders, state.orders):
        own = expected[order.owner.address]
        if order.side == "BUY":
            own[0] += stored.filled
            own[1] -= cost(amount=stored.filled, price=price)
        else:
            own[0] -= stored.filled
            own[1] += stored.filled * price // UNIT
    for number in rng.sample(population=range(len(batch.orders)), k=len(batch.orders)):
        batch.settle(number)
    assert {person.address: list(batch.held(person)) for person in people} == expected
    assert chain.token_balance(mint=batch.token, owner=batch.address) == 0
    assert chain.token_balance(mint=batch.money, owner=batch.address) <= len(batch.orders), "only rounding is left"
    batch.close()


def test_the_largest_orders(chain: LocalChain, program: Program) -> None:
    """They cannot stop the others with an overflow."""
    batch = Batch(chain=chain, program=program)
    whale = chain.wallet()
    for mint in (batch.token, batch.money):
        chain.mint_tokens(mint=mint, owner=whale, authority=batch.creator, amount=2**63)
    for number in range(32):
        batch.order(owner=whale, side="SELL" if number % 2 else "BUY", amount=2**58, limit=1)
    batch.match()
    for number in range(32):
        batch.settle(number)
    other = Batch(chain=chain, program=program)
    with pytest.raises(expected_exception=TransactionFailed, match="an amount and a price are needed"):
        other.order(owner=other.person(), side="SELL", amount=2**58 + 1, limit=1)


def test_wrong_actions(chain: LocalChain, program: Program) -> None:
    batch = Batch(chain=chain, program=program, smallest=100)
    ann, mallory = batch.person(), batch.person()
    with pytest.raises(expected_exception=TransactionFailed, match="too small"):
        batch.order(owner=mallory, side="SELL", amount=99, limit=1)
    for amount, limit in ((0, 1), (100, 0)):
        with pytest.raises(expected_exception=TransactionFailed, match="an amount and a price are needed"):
            batch.order(owner=mallory, side="SELL", amount=amount, limit=limit)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong safe"):  # to an account of their own
        program.order(owner=mallory, batch=batch.address, source=token_address(owner=mallory, mint=batch.token),
                      safe=token_address(owner=ann, mint=batch.token), side=program.Side.SELL, amount=100, limit=1)
    batch.order(owner=ann, side="SELL", amount=100, limit=UNIT)
    with pytest.raises(expected_exception=TransactionFailed, match="not now"):
        program.match_orders(batch=batch.address)
    with pytest.raises(expected_exception=TransactionFailed, match="match the orders first"):
        batch.settle(0)
    batch.match()
    with pytest.raises(expected_exception=TransactionFailed, match="not now"):
        batch.match()
    with pytest.raises(expected_exception=TransactionFailed, match="too late"):
        batch.order(owner=ann, side="SELL", amount=100, limit=UNIT)
    with pytest.raises(expected_exception=TransactionFailed, match="not the owner's accounts"):
        batch.settle(number=0, owner=mallory)
    with pytest.raises(expected_exception=TransactionFailed, match="settle all orders first"):
        batch.close()
    batch.settle(0)
    with pytest.raises(expected_exception=TransactionFailed, match="settled already"):
        batch.settle(0)
    with pytest.raises(expected_exception=TransactionFailed, match="not your batch"):
        batch.close(mallory)
    # Tokens that somebody sends do not block the end.
    chain.transfer_tokens(mint=batch.token, source=mallory, target=batch.address, amount=5)
    batch.close()
    assert chain.token_balance(mint=batch.token, owner=batch.creator) == 5


def test_wrong_batches(chain: LocalChain, program: Program) -> None:
    creator = chain.wallet()
    token, money = chain.create_mint(creator), chain.create_mint(creator)
    batch: Address = program.Batch.address(creator=creator, id=1)

    def create(money: Address, ends_at: int) -> None:
        program.create(creator=creator, token=token, money=money, token_safe=token_address(owner=batch, mint=token),
                       money_safe=token_address(owner=batch, mint=money), id=1, ends_at=ends_at, smallest=1)

    with pytest.raises(expected_exception=TransactionFailed, match="already over"):
        create(money=money, ends_at=NOW)
    with pytest.raises(expected_exception=TransactionFailed, match="two different tokens"):
        create(money=token, ends_at=NOW + 1)
    create(money=money, ends_at=NOW + 1)
