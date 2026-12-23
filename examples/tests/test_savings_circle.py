"""Tests for savings_circle.py: members who stop paying, late rounds, and
random circles against a model."""

import random
from dataclasses import replace
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol

MONTH = 30 * 24 * 3600


class Circle:
    def __init__(self, chain: LocalChain, program: Program, size: int = 3, deposit: int = sol(1), is_full: bool = True) -> None:
        self.chain, self.program, self.deposit = chain, program, deposit
        self.founder = chain.wallet()
        self.members = [chain.wallet() for _ in range(size)]
        program.found(founder=self.founder, id=1, payment=sol(1), deposit=deposit, size=size, days=30)
        self.address: Address = program.Circle.address(founder=self.founder, id=1)
        self.empty = chain.balance(self.address)
        for member in self.members if is_full else []:
            self.join(member)

    def join(self, member: Keypair, payment: int = sol(1)) -> None:
        self.program.join(member=member, circle=self.address, payment=payment, deposit=self.deposit, days=30)
        self.chain.advance(slots=1)

    def pay(self, member: Keypair, payer: Keypair | None = None) -> None:
        self.program.pay(payer=payer or member, circle=self.address, member=member.address)
        self.chain.advance(slots=1)

    def pay_out(self, receiver: Keypair) -> int:
        returned = self.program.pay_out(circle=self.address, receiver=receiver.address).returned
        self.chain.advance(slots=1)
        return int(returned)

    def wait(self) -> None:
        """Until the round is over."""
        self.chain.set_time(max(self.chain.time, self.program.Circle.at(self.address).ends_at))

    def finish(self, members: list[Keypair] | None = None) -> None:
        self.program.finish(circle=self.address, founder=self.founder.address, members=[m.address for m in members or self.members])

    def held(self) -> int:
        return self.chain.balance(self.address) - self.empty


@pytest.fixture
def program(chain: LocalChain) -> Program:
    chain.set_time(1_800_000_000)
    return chain.load(Path(__file__).parents[1] / "savings_circle.py")


def test_everybody_pays(chain: LocalChain, program: Program) -> None:
    circle = Circle(chain=chain, program=program)
    before = [chain.balance(member) for member in circle.members]
    for receiver in circle.members:
        for member in circle.members:
            circle.pay(member)
        assert circle.pay_out(receiver) == sol(3)
    circle.finish()
    assert [chain.balance(member) for member in circle.members] == [balance + sol(1) for balance in before]
    assert chain.account(circle.address) is None


def test_a_member_stops_paying(chain: LocalChain, program: Program) -> None:
    """Gets the first pot, and is gone. The deposit covers one payment."""
    circle = Circle(chain=chain, program=program)
    thief, ann, bob = circle.members
    before = chain.balance(ann)
    for receiver, amount in ((thief, sol(3)), (ann, sol(3)), (bob, sol(2))):
        for member in circle.members:
            if member is not thief or receiver is thief:
                circle.pay(member)
        if receiver is not thief:
            with pytest.raises(expected_exception=TransactionFailed, match="somebody can still pay"):
                circle.pay_out(receiver)
            circle.wait()
        assert circle.pay_out(receiver) == amount
    circle.finish()
    assert chain.balance(ann) == before + sol(1), "nothing lost, as the deposit is back"


def test_debts_are_kept_back(chain: LocalChain, program: Program) -> None:
    """Who did not pay for others gets less when it is their turn."""
    circle = Circle(chain=chain, program=program, deposit=0)
    ann, bob, lazy = circle.members
    for receiver in (ann, bob):
        circle.pay(ann)
        circle.pay(bob)
        circle.wait()
        assert circle.pay_out(receiver) == sol(2)
    circle.pay(ann)
    circle.pay(bob)
    circle.pay(lazy)
    assert circle.pay_out(lazy) == sol(1)
    assert circle.held() == sol(2)
    before = chain.balance(ann)
    circle.finish()
    assert chain.balance(ann) == before + sol(2) // 3


def test_a_late_pay_out_leaves_time_to_pay(chain: LocalChain, program: Program) -> None:
    circle = Circle(chain=chain, program=program)
    ann, bob, _ = circle.members
    chain.advance(seconds=5 * MONTH)  # nobody cared
    circle.pay_out(ann)
    with pytest.raises(expected_exception=TransactionFailed, match="somebody can still pay"):
        circle.pay_out(bob)
    circle.pay(ann)


def test_wrong_actions(chain: LocalChain, program: Program) -> None:
    circle = Circle(chain=chain, program=program, is_full=False)
    ann, bob, cid = circle.members
    mallory = chain.wallet()
    with pytest.raises(expected_exception=TransactionFailed, match="not now"):
        circle.pay(ann)
    circle.join(ann)
    with pytest.raises(expected_exception=TransactionFailed, match="you are in already"):
        circle.join(ann)
    with pytest.raises(expected_exception=TransactionFailed, match="other rules"):
        circle.join(member=bob, payment=5)
    with pytest.raises(expected_exception=TransactionFailed, match="not a member"):
        program.leave(member=mallory, circle=circle.address)
    before = chain.balance(ann)
    program.leave(member=ann, circle=circle.address)
    assert chain.balance(ann) == before + sol(1)
    for member in (bob, ann, cid):
        circle.join(member)
    with pytest.raises(expected_exception=TransactionFailed, match="the circle has started"):
        program.leave(member=ann, circle=circle.address)
    with pytest.raises(expected_exception=TransactionFailed, match="the circle has started"):
        circle.join(mallory)
    with pytest.raises(expected_exception=TransactionFailed, match="not a member"):
        circle.pay(mallory)
    circle.pay(member=ann, payer=mallory)
    with pytest.raises(expected_exception=TransactionFailed, match="paid already"):
        circle.pay(ann)
    with pytest.raises(expected_exception=TransactionFailed, match="somebody else has their turn"):
        circle.pay_out(ann)
    with pytest.raises(expected_exception=TransactionFailed, match="not finished"):
        circle.finish()
    circle.wait()
    with pytest.raises(expected_exception=TransactionFailed, match="this round is over"):
        circle.pay(bob)


def test_finishing_needs_all_members(chain: LocalChain, program: Program) -> None:
    circle = Circle(chain=chain, program=program)
    for receiver in circle.members:
        for member in circle.members:
            circle.pay(member)
        circle.pay_out(receiver)
    ann, bob, cid = circle.members
    with pytest.raises(expected_exception=TransactionFailed, match="pass all members"):
        circle.finish([ann, bob])
    with pytest.raises(expected_exception=TransactionFailed, match="wrong order"):
        circle.finish([ann, cid, bob])
    with pytest.raises(expected_exception=TransactionFailed, match="wrong order"):
        circle.finish([ann, ann, ann])
    with pytest.raises(expected_exception=TransactionFailed, match="not now"):
        circle.pay_out(ann)
    # One who gives away their wallet does not block the others.
    account = chain.account(bob.address)
    assert account is not None
    chain.set_account(address=bob.address, account=replace(account, owner=program.address))
    circle.finish()


@pytest.mark.parametrize(argnames="seed", argvalues=range(6))
def test_random_circles(chain: LocalChain, program: Program, seed: int) -> None:
    rng = random.Random(seed)
    size = rng.randint(a=2, b=12)
    deposit = rng.choice([0, sol(1) // 2, sol(2)])
    circle = Circle(chain=chain, program=program, size=size, deposit=deposit)
    deposits, debts, kept = [deposit] * size, [0] * size, 0
    for turn, receiver in enumerate(circle.members):
        paying = [number for number in range(size) if rng.random() < 0.7]
        for number in rng.sample(population=paying, k=len(paying)):
            circle.pay(circle.members[number])
        if len(paying) < size:
            circle.wait()
        pot = len(paying) * sol(1)
        for number in set(range(size)) - set(paying):
            covered = min(deposits[number], sol(1))
            deposits[number] -= covered
            debts[number] += sol(1) - covered
            pot += covered
        settled = min(debts[turn], pot)
        debts[turn] -= settled
        kept += settled
        assert circle.pay_out(receiver) == pot - settled
        assert circle.held() == sum(deposits) + kept
    before = [chain.balance(member) for member in circle.members]
    circle.finish()
    assert [chain.balance(member) - old for member, old in zip(circle.members, before)] == \
        [left + kept // size for left in deposits]


def test_rules_for_a_circle(chain: LocalChain, program: Program) -> None:
    founder = chain.wallet()

    def found(id: int = 1, payment: int = 1, size: int = 2, days: int = 1) -> None:
        program.found(founder=founder, id=id, payment=payment, deposit=0, size=size, days=days)

    for size in (1, 13):
        with pytest.raises(expected_exception=TransactionFailed, match="two to twelve members"):
            found(size=size)
    for wrong in ({"payment": 0}, {"days": 0}):
        with pytest.raises(expected_exception=TransactionFailed, match="how much, and how often"):
            found(**wrong)
    found(id=2, size=2)
    found(id=12, size=12)
