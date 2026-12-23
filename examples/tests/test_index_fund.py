"""Tests for index_fund.py: a share holds 2 gold, 0.5 silver and 0.000003 iron."""

import random
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, token_address

SHARE = 10**6
AMOUNTS = [2 * 10**9, 5 * 10**8, 3]


class Fund:
    def __init__(self, chain: LocalChain, program: Program, is_open: bool = True) -> None:
        self.chain, self.program, self.manager = chain, program, chain.wallet()
        self.share = Keypair()
        program.create_fund(manager=self.manager, share=self.share, id=1)
        self.address: Address = program.Fund.address(manager=self.manager, id=1)
        self.mints = [chain.create_mint(self.manager) for _ in AMOUNTS]
        for mint, amount in zip(self.mints, AMOUNTS):
            self.add(mint=mint, amount=amount)
        if is_open:
            program.open_fund(manager=self.manager, fund=self.address)

    def add(self, mint: Address, amount: int, manager: Keypair | None = None) -> None:
        self.program.add_token(manager=manager or self.manager, fund=self.address, mint=mint, safe=self.safe(mint), amount=amount)
        self.chain.advance(slots=1)

    def safe(self, mint: Address) -> Address:
        return token_address(owner=self.address, mint=mint)

    def person(self, amount: int = 10**13) -> Keypair:
        person = self.chain.wallet()
        for mint in self.mints:
            self.chain.mint_tokens(mint=mint, owner=person, authority=self.manager, amount=amount)
        self.chain.create_token_account(payer=person, owner=person, mint=self.share.address)
        return person

    def pairs(self, person: Keypair, is_buy: bool, mints: list[Address] | None = None) -> list[Address]:
        found: list[Address] = []
        for mint in self.mints if mints is None else mints:
            pair = [token_address(owner=person, mint=mint), self.safe(mint)]
            found += pair if is_buy else reversed(pair)
        return found

    def buy(self, person: Keypair, shares: int, accounts: list[Address] | None = None) -> None:
        self.program.buy(user=person, fund=self.address, share=self.share,
                         shares_to=token_address(owner=person, mint=self.share.address),
                         shares=shares,
                         accounts=accounts if accounts is not None else self.pairs(person=person, is_buy=True))
        self.chain.advance(slots=1)

    def sell(self, person: Keypair, shares: int, accounts: list[Address] | None = None) -> None:
        self.program.sell(user=person, fund=self.address, share=self.share,
                          shares_from=token_address(owner=person, mint=self.share.address),
                          shares=shares,
                          accounts=accounts if accounts is not None else self.pairs(person=person, is_buy=False))
        self.chain.advance(slots=1)

    def held(self) -> list[int]:
        return [self.chain.token_balance(mint=mint, owner=self.address) for mint in self.mints]


@pytest.fixture
def fund(chain: LocalChain) -> Fund:
    return Fund(chain=chain, program=chain.load(Path(__file__).parents[1] / "index_fund.py"))


def test_buy_and_sell(fund: Fund) -> None:
    ann = fund.person()
    fund.buy(person=ann, shares=3 * SHARE)
    assert fund.held() == [3 * amount for amount in AMOUNTS]
    assert fund.chain.token_balance(mint=fund.share.address, owner=ann) == 3 * SHARE
    fund.sell(person=ann, shares=SHARE)
    assert fund.held() == [2 * amount for amount in AMOUNTS]
    with pytest.raises(TransactionFailed):  # more than she has
        fund.sell(person=ann, shares=2 * SHARE + 1)


def test_no_token_is_left_out(fund: Fund) -> None:
    ann = fund.person()
    gold, silver, iron = fund.mints
    with pytest.raises(expected_exception=TransactionFailed, match="two accounts for each token"):
        fund.buy(person=ann, shares=SHARE, accounts=fund.pairs(person=ann, is_buy=True, mints=[gold, silver]))
    with pytest.raises(TransactionFailed):  # the cheap one twice, instead of the gold
        fund.buy(person=ann, shares=SHARE, accounts=fund.pairs(person=ann, is_buy=True, mints=[silver, iron, iron]))
    with pytest.raises(expected_exception=TransactionFailed, match="in the basket, or there twice"):
        fund.buy(person=ann, shares=SHARE)
        fund.sell(person=ann, shares=SHARE, accounts=fund.pairs(person=ann, is_buy=False, mints=[gold, gold]))


def test_wrong_accounts(fund: Fund) -> None:
    ann, mallory = fund.person(), fund.person()
    own = fund.pairs(person=ann, is_buy=True)
    own[1] = token_address(owner=mallory, mint=fund.mints[0])  # "the safe"
    with pytest.raises(expected_exception=TransactionFailed, match="wrong safe"):
        fund.buy(person=ann, shares=SHARE, accounts=own)
    fund.buy(person=ann, shares=SHARE)
    fake = fund.chain.create_mint(mallory)
    fund.chain.mint_tokens(mint=fake, owner=mallory, authority=mallory, amount=10**9)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong share"):
        fund.program.sell(user=mallory, fund=fund.address, share=fake,
                          shares_from=token_address(owner=mallory, mint=fake),
                          shares=SHARE, accounts=fund.pairs(person=mallory, is_buy=False))
    with pytest.raises(TransactionFailed):  # the shares of somebody else
        fund.program.sell(user=mallory, fund=fund.address, share=fund.share, shares=SHARE,
                          shares_from=token_address(owner=ann, mint=fund.share.address),
                          accounts=fund.pairs(person=mallory, is_buy=False))


def test_leaving_a_token_behind(fund: Fund) -> None:
    ann = fund.person()
    fund.buy(person=ann, shares=SHARE)
    fund.sell(person=ann, shares=SHARE, accounts=fund.pairs(person=ann, is_buy=False, mints=fund.mints[:2]))
    assert fund.held() == [0, 0, 3]


def test_the_basket_is_fixed(chain: LocalChain, fund: Fund) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="never changes after opening"):
        fund.add(mint=chain.create_mint(fund.manager), amount=5)
    new = Fund(chain=chain, program=fund.program, is_open=False)
    with pytest.raises(expected_exception=TransactionFailed, match="not open yet"):
        new.buy(person=new.person(), shares=SHARE)
    with pytest.raises(expected_exception=TransactionFailed, match="only the manager"):
        new.add(mint=chain.create_mint(new.manager), amount=5, manager=chain.wallet())
    with pytest.raises(TransactionFailed):
        new.add(mint=new.mints[0], amount=5)


def test_a_basket_needs_two_tokens(chain: LocalChain, fund: Fund) -> None:
    manager = chain.wallet()
    fund.program.create_fund(manager=manager, share=Keypair(), id=1)
    address: Address = fund.program.Fund.address(manager=manager, id=1)

    def add(mint: Address, amount: int) -> None:
        safe = token_address(owner=address, mint=mint)
        fund.program.add_token(manager=manager, fund=address, mint=mint, safe=safe, amount=amount)

    gold, silver = fund.mints[:2]
    with pytest.raises(expected_exception=TransactionFailed, match=r"how much of it\?"):
        add(mint=gold, amount=0)
    add(mint=gold, amount=1)
    with pytest.raises(expected_exception=TransactionFailed, match="a basket needs two tokens"):
        fund.program.open_fund(manager=manager, fund=address)
    add(mint=silver, amount=1)
    chain.advance(slots=1)
    fund.program.open_fund(manager=manager, fund=address)
    assert fund.program.Fund.at(address).is_open


def test_no_shares_and_half_a_pair(fund: Fund) -> None:
    ann = fund.person()
    with pytest.raises(expected_exception=TransactionFailed, match="buy something"):
        fund.buy(person=ann, shares=0)
    fund.buy(person=ann, shares=SHARE)
    with pytest.raises(expected_exception=TransactionFailed, match="pass two accounts for each token"):
        fund.sell(person=ann, shares=0)
    with pytest.raises(expected_exception=TransactionFailed, match="pass two accounts for each token"):
        fund.sell(person=ann, shares=SHARE, accounts=fund.pairs(person=ann, is_buy=False)[:-1])


@pytest.mark.parametrize(argnames="seed", argvalues=range(3))
def test_random_trades(fund: Fund, seed: int) -> None:
    """Small amounts are rounded, and never at the cost of the fund."""
    rng = random.Random(seed)
    people = [fund.person() for _ in range(3)]
    shares = [0, 0, 0]
    for _ in range(25):
        i = rng.randrange(3)
        amount = rng.choice([1, 7, 333_333, rng.randint(a=1, b=5 * SHARE)])
        if rng.random() < 0.5 and shares[i] > 0:
            amount = min(amount, shares[i])
            fund.sell(person=people[i], shares=amount)
            shares[i] -= amount
        else:
            fund.buy(person=people[i], shares=amount)
            shares[i] += amount
        for held, part in zip(fund.held(), AMOUNTS):
            assert held * SHARE >= sum(shares) * part
    for person, amount in zip(people, shares):
        if amount > 0:
            fund.sell(person=person, shares=amount)
    assert all(held < 60 for held in fund.held())
