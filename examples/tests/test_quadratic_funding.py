"""Tests for quadratic_funding.py: 10,000 coins for two or three projects."""

import random
from dataclasses import dataclass, field
from math import isqrt
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, token_address

NOW = 1_800_000_000
DAY = 24 * 3600


@dataclass
class Fund:
    chain: LocalChain
    program: Program
    sponsor: Keypair
    verifier: Keypair
    mint: Address
    round: Address
    safe: Address
    owners: dict[str, Keypair] = field(default_factory=dict)

    def add(self, name: str) -> None:
        self.owners[name] = self.chain.wallet()
        self.chain.create_token_account(self.owners[name], self.owners[name], self.mint)
        self.program.add_project(sponsor=self.sponsor, round=self.round, owner=self.owners[name].address, name=name)

    def project(self, name: str) -> Address:
        address: Address = self.program.Project.address(round=self.round, name=name)
        return address

    def donor(self, amount: int = 10**6) -> Keypair:
        donor = self.chain.wallet()
        self.chain.mint_tokens(self.mint, donor, self.sponsor, amount)
        return donor

    def donate(self, donor: Keypair, name: str, amount: int, verifier: Keypair | None = None) -> None:
        self.program.donate(donor=donor, verifier=verifier or self.verifier, round=self.round, project=self.project(name),
                            safe=self.safe, source=token_address(donor, self.mint), amount=amount)
        self.chain.advance(slots=1)

    def pay(self, name: str, target: Keypair | None = None) -> int:
        returned = self.program.pay(round=self.round, project=self.project(name), safe=self.safe,
                                    target=token_address(target or self.owners[name], self.mint)).returned
        self.chain.advance(slots=1)
        assert isinstance(returned, int)
        return returned

    def take_rest(self, sponsor: Keypair | None = None) -> None:
        sponsor = sponsor or self.sponsor
        self.program.take_rest(sponsor=sponsor, round=self.round, safe=self.safe, target=token_address(sponsor, self.mint))


@pytest.fixture
def fund(chain: LocalChain) -> Fund:
    chain.set_time(NOW)
    program = chain.load(Path(__file__).parents[1] / "quadratic_funding.py")
    sponsor, verifier = chain.wallet(), chain.wallet()
    mint = chain.create_mint(sponsor)
    source = chain.mint_tokens(mint, sponsor, sponsor, 10_000)
    address = program.Round.address(sponsor=sponsor, number=1)
    safe = token_address(address, mint)
    program.create_round(sponsor=sponsor, mint=mint, safe=safe, source=source, number=1, verifier=verifier.address,
                         ends_at=NOW + DAY, pool=10_000)
    fund = Fund(chain, program, sponsor, verifier, mint, address, safe)
    fund.add("park")
    fund.add("museum")
    return fund


def test_many_small_donations_count_more(fund: Fund) -> None:
    for _ in range(10):
        fund.donate(fund.donor(), "park", 100)
    for _ in range(2):
        fund.donate(fund.donor(), "museum", 500)
    fund.chain.set_time(NOW + DAY)
    # Both got 1000. Weights: (10 * 10)² - 1000 = 9000, and (2 * 22.36)² - 1000 = 1000.
    assert abs(fund.pay("park") - 10_000) <= 1
    assert abs(fund.pay("museum") - 2_000) <= 1
    with pytest.raises(TransactionFailed, match="paid already"):
        fund.pay("park")
    fund.take_rest()
    assert fund.chain.token_account(fund.safe).amount == 0


def test_splitting_does_not_help(fund: Fund) -> None:
    alice, bob, carol = fund.donor(), fund.donor(), fund.donor()
    for _ in range(9):
        fund.donate(alice, "park", 100)
    fund.donate(bob, "museum", 900)
    fund.donate(carol, "museum", 1)
    assert fund.program.Project.at(fund.project("park")).roots == isqrt(900 * 10**6)
    fund.chain.set_time(NOW + DAY)
    assert fund.pay("park") == 900  # one person has no weight
    assert fund.pay("museum") == 10_901


def test_nobody_donates(fund: Fund) -> None:
    fund.chain.set_time(NOW + DAY)
    with pytest.raises(TransactionFailed, match="pay all projects first"):
        fund.take_rest()
    assert (fund.pay("park"), fund.pay("museum")) == (0, 0)
    fund.take_rest()
    assert fund.chain.token_balance(fund.mint, fund.sponsor) == 10_000


def test_attacks(fund: Fund) -> None:
    mallory = fund.donor()
    with pytest.raises(TransactionFailed, match="the verifier has to sign"):
        fund.donate(mallory, "park", 1, verifier=mallory)
    with pytest.raises(TransactionFailed, match="this round has not ended"):
        fund.pay("park")
    with pytest.raises(TransactionFailed, match="only the sponsor"):
        fund.program.add_project(sponsor=mallory, round=fund.round, owner=mallory.address, name="mine")
    fund.chain.set_time(NOW + DAY)
    with pytest.raises(TransactionFailed, match="this round has ended"):
        fund.donate(mallory, "park", 1)
    with pytest.raises(TransactionFailed, match="belongs to the owner"):
        fund.pay("park", target=mallory)
    with pytest.raises(TransactionFailed, match="not your round"):
        fund.take_rest(mallory)
    # A round of their own, with a project that got millions.
    safe = token_address(fund.program.Round.address(sponsor=mallory, number=1), fund.mint)
    fund.program.create_round(sponsor=mallory, mint=fund.mint, safe=safe, source=token_address(mallory, fund.mint),
                              number=1, verifier=mallory.address, ends_at=NOW + 2 * DAY, pool=0)
    theirs = fund.program.Round.address(sponsor=mallory, number=1)
    fund.program.add_project(sponsor=mallory, round=theirs, owner=mallory.address, name="mine")
    project = fund.program.Project.address(round=theirs, name="mine")
    for round, safe in [(fund.round, fund.safe), (theirs, fund.safe)]:
        with pytest.raises(TransactionFailed, match="accounts of another round"):
            fund.program.pay(round=round, project=project, safe=safe, target=token_address(mallory, fund.mint))


@pytest.mark.parametrize("seed", range(4))
def test_random_rounds(fund: Fund, seed: int) -> None:
    """The safe always has enough to pay everybody."""
    rng = random.Random(seed)
    fund.add("school")
    donors, given = [fund.donor(10**12) for _ in range(6)], 0
    for _ in range(40):
        amount = int(10 ** rng.uniform(0, 10))
        fund.donate(rng.choice(donors), rng.choice(list(fund.owners)), amount)
        given += amount
    projects = [fund.program.Project.at(fund.project(name)) for name in fund.owners]
    weights = [max(0, p.roots**2 // 10**6 - p.donated) for p in projects]
    assert fund.program.Round.at(fund.round).weight == sum(weights)
    fund.chain.set_time(NOW + DAY)
    paid = [fund.pay(name) for name in fund.owners]
    assert paid == [p.donated + 10_000 * w // sum(weights) for p, w in zip(projects, weights)]
    assert given + 10_000 - 3 <= sum(paid) <= given + 10_000
    fund.take_rest()


def test_a_round_ends_in_the_future(fund: Fund) -> None:
    safe = token_address(owner=fund.program.Round.address(sponsor=fund.sponsor, number=2), mint=fund.mint)
    arguments = {"sponsor": fund.sponsor, "mint": fund.mint, "safe": safe, "number": 2, "pool": 0,
                 "source": token_address(owner=fund.sponsor, mint=fund.mint), "verifier": fund.verifier.address}
    with pytest.raises(TransactionFailed, match="that is in the past"):
        fund.program.create_round(ends_at=NOW, **arguments)
    fund.program.create_round(ends_at=NOW + 1, **arguments)


def test_no_new_project_after_the_end(fund: Fund) -> None:
    fund.chain.set_time(NOW + DAY - 1)
    fund.add("school")
    fund.chain.set_time(NOW + DAY)
    with pytest.raises(TransactionFailed, match="this round has ended"):
        fund.add("late")
