"""Tests for dao.py: a payment that the members decide, and unfair votes."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from suncoil.addresses import SYSTEM_PROGRAM
from suncoil.client import (
    AccountMeta, Address, Instruction, Keypair, LocalChain, Program, TransactionFailed, sol, token_address, transfer,
)

DAY = 24 * 3600


@dataclass
class Club:
    chain: LocalChain
    program: Program
    creator: Keypair
    mint: Address
    dao: Address
    safe: Address
    treasury: Address

    def member(self, tokens: int) -> Keypair:
        person = self.chain.wallet()
        self.chain.mint_tokens(self.mint, person, self.creator, tokens)
        self.program.join(owner=person, dao=self.dao, safe=self.safe, source=token_address(person, self.mint),
                          amount=tokens)
        return person

    def membership(self, person: Keypair) -> Address:
        address: Address = self.program.Member.address(dao=self.dao, owner=person)
        return address

    def propose(self, person: Keypair, call: Instruction) -> Address:
        number = self.program.Dao.at(self.dao).proposals
        proposal: Address = self.program.Proposal.address(dao=self.dao, number=number)
        self.program.propose(owner=person, dao=self.dao, member=self.membership(person), proposal=proposal,
                             link="https://example.com", program=call.program,
                             accounts=[meta.address for meta in call.accounts], data=call.data)
        return proposal

    def vote(self, person: Keypair, proposal: Address, is_yes: bool, member: Address | None = None) -> None:
        self.program.vote(owner=person, member=member or self.membership(person), proposal=proposal, is_yes=is_yes)

    def leave(self, person: Keypair, amount: int) -> None:
        self.program.leave(owner=person, dao=self.dao, member=self.membership(person), safe=self.safe,
                           target=token_address(person, self.mint), amount=amount)

    def execute(self, proposal: Address, accounts: Sequence[AccountMeta], program: Address = SYSTEM_PROGRAM) -> None:
        # The treasury signs inside the program, not in the transaction.
        self.program.execute(dao=self.dao, proposal=proposal, treasury=self.treasury, program=program,
                             accounts=[replace(meta, signer=False) for meta in accounts])


@pytest.fixture
def club(chain: LocalChain) -> Club:
    chain.set_time(1_800_000_000)
    program = chain.load(Path(__file__).parents[1] / "dao.py")
    creator = chain.wallet()
    mint = chain.create_mint(creator)
    dao = program.Dao.address(creator=creator, id=1)
    safe = token_address(dao, mint)
    program.create_dao(creator=creator, mint=mint, safe=safe, id=1, voting_time=3 * DAY, delay=DAY, quorum=100,
                       needed_to_propose=10)
    treasury = Address.derive(program.address, "treasury", dao)
    chain.airdrop(treasury, sol(5))
    return Club(chain, program, creator, mint, dao, safe, treasury)


def test_the_members_send_sol(club: Club) -> None:
    alice, bob, carol = club.member(80), club.member(60), club.member(50)
    receiver = Keypair().address
    payment = transfer(club.treasury, receiver, sol(5))
    proposal = club.propose(alice, payment)
    club.vote(alice, proposal, True)
    club.vote(bob, proposal, True)
    club.vote(carol, proposal, False)
    with pytest.raises(TransactionFailed, match="too early"):
        club.execute(proposal, payment.accounts)
    club.chain.advance(seconds=3 * DAY, slots=1)
    with pytest.raises(TransactionFailed, match="the vote is over"):
        club.vote(club.member(1000), proposal, False)
    with pytest.raises(TransactionFailed, match="too early"):  # the delay
        club.execute(proposal, payment.accounts)
    club.chain.advance(seconds=DAY, slots=1)
    other = AccountMeta(Keypair().address, writable=True)
    with pytest.raises(TransactionFailed, match="wrong account"):
        club.execute(proposal, [payment.accounts[0], other])
    with pytest.raises(TransactionFailed, match="wrong program"):
        club.execute(proposal, payment.accounts, program=club.program.address)
    club.execute(proposal, payment.accounts)
    assert club.chain.balance(receiver) == sol(5)
    club.chain.airdrop(club.treasury, sol(5))
    club.chain.advance(slots=1)
    with pytest.raises(TransactionFailed, match="done already"):
        club.execute(proposal, payment.accounts)


def test_tokens_vote_only_once(club: Club) -> None:
    alice, bob = club.member(80), club.member(10)
    proposal = club.propose(alice, transfer(club.treasury, alice.address, sol(5)))
    with pytest.raises(TransactionFailed, match="not your membership"):
        club.vote(bob, proposal, True, member=club.membership(alice))
    club.vote(alice, proposal, True)
    club.chain.advance(slots=1)
    with pytest.raises(TransactionFailed):  # the ballot exists
        club.vote(alice, proposal, True)
    with pytest.raises(TransactionFailed, match="your tokens vote until then"):
        club.leave(alice, 80)
    club.chain.advance(seconds=4 * DAY, slots=1)
    with pytest.raises(TransactionFailed, match="not accepted"):  # 80 of the needed 100
        club.execute(proposal, transfer(club.treasury, alice.address, sol(5)).accounts)
    with pytest.raises(TransactionFailed):
        club.leave(alice, 81)
    club.leave(alice, 80)
    assert club.chain.token_balance(club.mint, alice) == 80


def test_members_of_another_dao(club: Club) -> None:
    """Anybody can create a DAO with the same token, but not vote here."""
    mallory = club.member(5)
    with pytest.raises(TransactionFailed, match="not enough tokens"):
        club.propose(mallory, transfer(club.treasury, mallory.address, sol(5)))
    alice = club.member(80)
    proposal = club.propose(alice, transfer(club.treasury, alice.address, sol(5)))
    fake = club.program.Dao.address(creator=mallory, id=1)
    safe = token_address(fake, club.mint)
    club.program.create_dao(creator=mallory, mint=club.mint, safe=safe, id=1, voting_time=1, delay=0, quorum=1,
                            needed_to_propose=0)
    club.chain.mint_tokens(club.mint, mallory, club.creator, 500)
    club.program.join(owner=mallory, dao=fake, safe=safe, source=token_address(mallory, club.mint), amount=500)
    outsider = club.program.Member.address(dao=fake, owner=mallory)
    with pytest.raises(TransactionFailed, match="proposal of another DAO"):
        club.vote(mallory, proposal, True, member=outsider)
    with pytest.raises(TransactionFailed, match="wrong safe"):
        club.program.join(owner=alice, dao=club.dao, safe=safe, source=token_address(alice, club.mint), amount=0)


def test_a_decision_of_another_dao(club: Club) -> None:
    """Mallory decides alone in a DAO of their own, about money of the club."""
    chain, program, mallory = club.chain, club.program, club.chain.wallet()
    own = program.Dao.address(creator=mallory, id=1)
    safe = token_address(own, club.mint)
    program.create_dao(creator=mallory, mint=club.mint, safe=safe, id=1, voting_time=DAY, delay=0, quorum=1, needed_to_propose=1)
    chain.mint_tokens(club.mint, mallory, club.creator, 1)
    program.join(owner=mallory, dao=own, safe=safe, source=token_address(mallory, club.mint), amount=1)
    payment = transfer(club.treasury, mallory, sol(5))
    theirs = Club(chain, program, mallory, club.mint, own, safe, club.treasury)
    proposal = theirs.propose(mallory, payment)
    theirs.vote(mallory, proposal, True)
    chain.advance(seconds=2 * DAY, slots=1)
    with pytest.raises(TransactionFailed, match="proposal of another DAO"):
        club.execute(proposal, payment.accounts)
    with pytest.raises(TransactionFailed, match="wrong number of accounts"):
        theirs.execute(proposal, payment.accounts[:1])
    with pytest.raises(TransactionFailed):  # the treasury of the club does not sign for them
        theirs.execute(proposal, payment.accounts)
    assert chain.balance(club.treasury) == sol(5)


def test_wrong_rules(club: Club) -> None:
    dao: Address = club.program.Dao.address(creator=club.creator, id=2)

    def create(voting_time: int = 1, delay: int = 0, quorum: int = 1) -> None:
        club.program.create_dao(creator=club.creator, mint=club.mint, safe=token_address(owner=dao, mint=club.mint),
                                id=2, voting_time=voting_time, delay=delay, quorum=quorum, needed_to_propose=0)

    with pytest.raises(TransactionFailed, match="wrong rules"):
        create(voting_time=0)
    with pytest.raises(TransactionFailed, match="wrong rules"):
        create(delay=-1)
    with pytest.raises(TransactionFailed, match="wrong rules"):
        create(quorum=0)
    create()
