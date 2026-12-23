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
        self.chain.mint_tokens(mint=self.mint, owner=person, authority=self.creator, amount=tokens)
        self.program.join(owner=person, dao=self.dao, safe=self.safe,
                          source=token_address(owner=person, mint=self.mint),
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
                           target=token_address(owner=person, mint=self.mint), amount=amount)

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
    safe = token_address(owner=dao, mint=mint)
    program.create_dao(creator=creator, mint=mint, safe=safe, id=1, voting_time=3 * DAY, delay=DAY, quorum=100,
                       needed_to_propose=10)
    treasury = Address.derive(program.address, "treasury", dao)
    chain.airdrop(address=treasury, lamports=sol(5))
    return Club(chain=chain, program=program, creator=creator, mint=mint, dao=dao, safe=safe, treasury=treasury)


def test_the_members_send_sol(club: Club) -> None:
    alice, bob, carol = club.member(80), club.member(60), club.member(50)
    receiver = Keypair().address
    payment = transfer(source=club.treasury, target=receiver, lamports=sol(5))
    proposal = club.propose(person=alice, call=payment)
    club.vote(person=alice, proposal=proposal, is_yes=True)
    club.vote(person=bob, proposal=proposal, is_yes=True)
    club.vote(person=carol, proposal=proposal, is_yes=False)
    with pytest.raises(expected_exception=TransactionFailed, match="too early"):
        club.execute(proposal=proposal, accounts=payment.accounts)
    club.chain.advance(seconds=3 * DAY, slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="the vote is over"):
        club.vote(person=club.member(1000), proposal=proposal, is_yes=False)
    with pytest.raises(expected_exception=TransactionFailed, match="too early"):  # the delay
        club.execute(proposal=proposal, accounts=payment.accounts)
    club.chain.advance(seconds=DAY, slots=1)
    other = AccountMeta(address=Keypair().address, writable=True)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong account"):
        club.execute(proposal=proposal, accounts=[payment.accounts[0], other])
    with pytest.raises(expected_exception=TransactionFailed, match="wrong program"):
        club.execute(proposal=proposal, accounts=payment.accounts, program=club.program.address)
    club.execute(proposal=proposal, accounts=payment.accounts)
    assert club.chain.balance(receiver) == sol(5)
    club.chain.airdrop(address=club.treasury, lamports=sol(5))
    club.chain.advance(slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="done already"):
        club.execute(proposal=proposal, accounts=payment.accounts)


def test_tokens_vote_only_once(club: Club) -> None:
    alice, bob = club.member(80), club.member(10)
    proposal = club.propose(person=alice, call=transfer(source=club.treasury, target=alice.address, lamports=sol(5)))
    with pytest.raises(expected_exception=TransactionFailed, match="not your membership"):
        club.vote(person=bob, proposal=proposal, is_yes=True, member=club.membership(alice))
    club.vote(person=alice, proposal=proposal, is_yes=True)
    club.chain.advance(slots=1)
    with pytest.raises(TransactionFailed):  # the ballot exists
        club.vote(person=alice, proposal=proposal, is_yes=True)
    with pytest.raises(expected_exception=TransactionFailed, match="your tokens vote until then"):
        club.leave(person=alice, amount=80)
    club.chain.advance(seconds=4 * DAY, slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="not accepted"):  # 80 of the needed 100
        club.execute(proposal=proposal,
                     accounts=transfer(source=club.treasury, target=alice.address, lamports=sol(5)).accounts)
    with pytest.raises(TransactionFailed):
        club.leave(person=alice, amount=81)
    club.leave(person=alice, amount=80)
    assert club.chain.token_balance(mint=club.mint, owner=alice) == 80


def test_members_of_another_dao(club: Club) -> None:
    """Anybody can create a DAO with the same token, but not vote here."""
    mallory = club.member(5)
    with pytest.raises(expected_exception=TransactionFailed, match="not enough tokens"):
        club.propose(person=mallory, call=transfer(source=club.treasury, target=mallory.address, lamports=sol(5)))
    alice = club.member(80)
    proposal = club.propose(person=alice, call=transfer(source=club.treasury, target=alice.address, lamports=sol(5)))
    fake = club.program.Dao.address(creator=mallory, id=1)
    safe = token_address(owner=fake, mint=club.mint)
    club.program.create_dao(creator=mallory, mint=club.mint, safe=safe, id=1, voting_time=1, delay=0, quorum=1,
                            needed_to_propose=0)
    club.chain.mint_tokens(mint=club.mint, owner=mallory, authority=club.creator, amount=500)
    club.program.join(owner=mallory, dao=fake, safe=safe, source=token_address(owner=mallory, mint=club.mint),
                      amount=500)
    outsider = club.program.Member.address(dao=fake, owner=mallory)
    with pytest.raises(expected_exception=TransactionFailed, match="proposal of another DAO"):
        club.vote(person=mallory, proposal=proposal, is_yes=True, member=outsider)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong safe"):
        club.program.join(owner=alice, dao=club.dao, safe=safe, source=token_address(owner=alice, mint=club.mint),
                          amount=0)


def test_a_decision_of_another_dao(club: Club) -> None:
    """Mallory decides alone in a DAO of their own, about money of the club."""
    chain, program, mallory = club.chain, club.program, club.chain.wallet()
    own = program.Dao.address(creator=mallory, id=1)
    safe = token_address(owner=own, mint=club.mint)
    program.create_dao(creator=mallory, mint=club.mint, safe=safe, id=1, voting_time=DAY, delay=0, quorum=1, needed_to_propose=1)
    chain.mint_tokens(mint=club.mint, owner=mallory, authority=club.creator, amount=1)
    program.join(owner=mallory, dao=own, safe=safe, source=token_address(owner=mallory, mint=club.mint), amount=1)
    payment = transfer(source=club.treasury, target=mallory, lamports=sol(5))
    theirs = Club(chain=chain, program=program, creator=mallory, mint=club.mint, dao=own, safe=safe,
                  treasury=club.treasury)
    proposal = theirs.propose(person=mallory, call=payment)
    theirs.vote(person=mallory, proposal=proposal, is_yes=True)
    chain.advance(seconds=2 * DAY, slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="proposal of another DAO"):
        club.execute(proposal=proposal, accounts=payment.accounts)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong number of accounts"):
        theirs.execute(proposal=proposal, accounts=payment.accounts[:1])
    with pytest.raises(TransactionFailed):  # the treasury of the club does not sign for them
        theirs.execute(proposal=proposal, accounts=payment.accounts)
    assert chain.balance(club.treasury) == sol(5)


def test_wrong_rules(club: Club) -> None:
    dao: Address = club.program.Dao.address(creator=club.creator, id=2)

    def create(voting_time: int = 1, delay: int = 0, quorum: int = 1) -> None:
        club.program.create_dao(creator=club.creator, mint=club.mint, safe=token_address(owner=dao, mint=club.mint),
                                id=2, voting_time=voting_time, delay=delay, quorum=quorum, needed_to_propose=0)

    with pytest.raises(expected_exception=TransactionFailed, match="wrong rules"):
        create(voting_time=0)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong rules"):
        create(delay=-1)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong rules"):
        create(quorum=0)
    create()
