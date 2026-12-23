"""Tests for guild.py: a leader (10 votes), officers (5) and members (1)."""

from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol

DAY = 24 * 3600
NOW = 1_800_000_000


class Guild:
    def __init__(self, chain: LocalChain, program: Program) -> None:
        self.chain, self.program = chain, program
        self.leader, self.officer, self.ann, self.bob = (chain.wallet() for _ in range(4))
        program.found(founder=self.leader, name="Bakers")
        self.address: Address = program.Guild.address(founder=self.leader, name="Bakers")
        chain.airdrop(self.address, sol(10))
        self.set_role(self.leader, self.officer, "OFFICER")
        self.set_role(self.officer, self.ann, "MEMBER")

    def set_role(self, signer: Keypair, member: Keypair, role: str) -> None:
        self.program.set_role(signer=signer, guild=self.address, member=member.address, role=role)
        self.chain.advance(slots=1)

    def remove(self, signer: Keypair, member: Keypair) -> None:
        self.program.remove(signer=signer, guild=self.address, member=member.address)
        self.chain.advance(slots=1)

    def propose(self, signer: Keypair, receiver: Address, amount: int) -> int:
        number = self.program.propose(signer=signer, guild=self.address, receiver=receiver, amount=amount).returned
        self.chain.advance(slots=1)
        assert isinstance(number, int)
        return number

    def vote(self, signer: Keypair, number: int, receiver: Address, amount: int) -> int:
        votes = self.program.vote(signer=signer, guild=self.address, number=number, receiver=receiver, amount=amount).returned
        self.chain.advance(slots=1)
        assert isinstance(votes, int)
        return votes

    def pay(self, number: int, receiver: Address) -> None:
        self.program.pay(guild=self.address, receiver=receiver, number=number)
        self.chain.advance(slots=1)


@pytest.fixture
def guild(chain: LocalChain) -> Guild:
    chain.set_time(NOW)
    return Guild(chain, chain.load(Path(__file__).parents[1] / "guild.py"))


def test_votes_and_payment(guild: Guild) -> None:
    target = guild.chain.wallet().address
    number = guild.propose(guild.officer, target, sol(4))
    with pytest.raises(TransactionFailed, match="not enough votes"):
        guild.pay(number, target)  # 5 of 16
    assert guild.vote(guild.ann, number, target, sol(4)) == 6
    with pytest.raises(TransactionFailed, match="you have voted"):
        guild.vote(guild.ann, number, target, sol(4))
    with pytest.raises(TransactionFailed, match="another payment"):
        guild.vote(guild.leader, number, target, sol(1))
    assert guild.vote(guild.leader, number, target, sol(4)) == 16
    with pytest.raises(TransactionFailed, match="wrong receiver"):
        guild.pay(number, guild.ann.address)
    before = guild.chain.balance(target)
    guild.pay(number, target)
    assert guild.chain.balance(target) - before == sol(4)
    with pytest.raises(TransactionFailed, match="no such payment"):
        guild.pay(number, target)


def test_exactly_half_is_not_enough(guild: Guild) -> None:
    guild.remove(guild.ann, guild.ann)  # everybody can leave
    guild.set_role(guild.leader, guild.bob, "OFFICER")  # 10, 5 and 5
    target = guild.chain.wallet().address
    number = guild.propose(guild.leader, target, 5)
    with pytest.raises(TransactionFailed, match="not enough votes"):
        guild.pay(number, target)


def test_removed_members_have_no_vote(guild: Guild) -> None:
    target = guild.chain.wallet().address
    number = guild.propose(guild.officer, target, sol(1))
    guild.vote(guild.ann, number, target, sol(1))
    guild.remove(guild.leader, guild.officer)
    guild.set_role(guild.leader, guild.bob, "MEMBER")
    assert guild.vote(guild.bob, number, target, sol(1)) == 2
    with pytest.raises(TransactionFailed, match="not enough votes"):
        guild.pay(number, target)
    with pytest.raises(TransactionFailed, match="not a member"):
        guild.vote(guild.officer, number, target, sol(1))


def test_nobody_rises_alone(guild: Guild) -> None:
    for signer, member, role, message in [
        (guild.officer, guild.officer, "LEADER", "your role is not above"),
        (guild.officer, guild.bob, "OFFICER", "your role is not above"),
        (guild.officer, guild.leader, "MEMBER", "role is as high as yours"),
        (guild.ann, guild.bob, "MEMBER", "your role is not above"),
        (guild.bob, guild.bob, "MEMBER", "not a member"),
        (guild.leader, guild.bob, "LEADER", "your role is not above"),
    ]:
        with pytest.raises(TransactionFailed, match=message):
            guild.set_role(signer, member, role)
    with pytest.raises(TransactionFailed, match="role is as high as yours"):
        guild.remove(guild.ann, guild.officer)
    with pytest.raises(TransactionFailed, match="only officers and leaders"):
        guild.propose(guild.ann, guild.ann.address, 1)


def test_there_is_always_one_leader(guild: Guild) -> None:
    with pytest.raises(TransactionFailed, match="a guild needs a leader"):
        guild.remove(guild.leader, guild.leader)
    program = guild.program
    with pytest.raises(TransactionFailed, match="not a member"):
        program.give_leadership(leader=guild.leader, guild=guild.address, member=guild.bob.address)
    with pytest.raises(TransactionFailed, match="only the leader"):
        program.give_leadership(leader=guild.officer, guild=guild.address, member=guild.officer.address)
    program.give_leadership(leader=guild.leader, guild=guild.address, member=guild.leader.address)
    program.give_leadership(leader=guild.leader, guild=guild.address, member=guild.ann.address)
    roles = [role.name for role in program.Guild.at(guild.address).members.values()]
    assert roles == ["OFFICER", "OFFICER", "LEADER"]
    guild.remove(guild.leader, guild.leader)  # now an officer, who may leave


def test_old_proposals_make_room(guild: Guild) -> None:
    target = guild.chain.wallet().address
    numbers = [guild.propose(guild.leader, target, amount) for amount in range(1, 5)]
    with pytest.raises(TransactionFailed):  # there is room for four
        guild.propose(guild.leader, target, 5)
    guild.chain.advance(seconds=7 * DAY)
    with pytest.raises(TransactionFailed, match="too late"):
        guild.pay(numbers[0], target)
    assert guild.propose(guild.leader, target, 6) == 4
    assert list(guild.program.Guild.at(guild.address).payments) == [4]


def test_the_rent_stays(guild: Guild) -> None:
    number = guild.propose(guild.leader, guild.bob.address, sol(10) + 1)
    with pytest.raises(TransactionFailed):
        guild.pay(number, guild.bob.address)


@pytest.mark.parametrize("name", ["ab", " Bakers", "Bakers ", ""])
def test_names(guild: Guild, name: str) -> None:
    with pytest.raises(TransactionFailed, match="three letters"):
        guild.program.found(founder=guild.leader, name=name)


def test_voting_for_a_payment_that_does_not_exist(guild: Guild) -> None:
    target = guild.chain.wallet().address
    number = guild.propose(signer=guild.officer, receiver=target, amount=5)
    with pytest.raises(TransactionFailed, match="no such payment"):
        guild.vote(signer=guild.leader, number=number + 1, receiver=target, amount=5)
