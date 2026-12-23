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
        chain.airdrop(address=self.address, lamports=sol(10))
        self.set_role(signer=self.leader, member=self.officer, role="OFFICER")
        self.set_role(signer=self.officer, member=self.ann, role="MEMBER")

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
    return Guild(chain=chain, program=chain.load(Path(__file__).parents[1] / "guild.py"))


def test_votes_and_payment(guild: Guild) -> None:
    target = guild.chain.wallet().address
    number = guild.propose(signer=guild.officer, receiver=target, amount=sol(4))
    with pytest.raises(expected_exception=TransactionFailed, match="not enough votes"):
        guild.pay(number=number, receiver=target)  # 5 of 16
    assert guild.vote(signer=guild.ann, number=number, receiver=target, amount=sol(4)) == 6
    with pytest.raises(expected_exception=TransactionFailed, match="you have voted"):
        guild.vote(signer=guild.ann, number=number, receiver=target, amount=sol(4))
    with pytest.raises(expected_exception=TransactionFailed, match="another payment"):
        guild.vote(signer=guild.leader, number=number, receiver=target, amount=sol(1))
    assert guild.vote(signer=guild.leader, number=number, receiver=target, amount=sol(4)) == 16
    with pytest.raises(expected_exception=TransactionFailed, match="wrong receiver"):
        guild.pay(number=number, receiver=guild.ann.address)
    before = guild.chain.balance(target)
    guild.pay(number=number, receiver=target)
    assert guild.chain.balance(target) - before == sol(4)
    with pytest.raises(expected_exception=TransactionFailed, match="no such payment"):
        guild.pay(number=number, receiver=target)


def test_exactly_half_is_not_enough(guild: Guild) -> None:
    guild.remove(signer=guild.ann, member=guild.ann)  # everybody can leave
    guild.set_role(signer=guild.leader, member=guild.bob, role="OFFICER")  # 10, 5 and 5
    target = guild.chain.wallet().address
    number = guild.propose(signer=guild.leader, receiver=target, amount=5)
    with pytest.raises(expected_exception=TransactionFailed, match="not enough votes"):
        guild.pay(number=number, receiver=target)


def test_removed_members_have_no_vote(guild: Guild) -> None:
    target = guild.chain.wallet().address
    number = guild.propose(signer=guild.officer, receiver=target, amount=sol(1))
    guild.vote(signer=guild.ann, number=number, receiver=target, amount=sol(1))
    guild.remove(signer=guild.leader, member=guild.officer)
    guild.set_role(signer=guild.leader, member=guild.bob, role="MEMBER")
    assert guild.vote(signer=guild.bob, number=number, receiver=target, amount=sol(1)) == 2
    with pytest.raises(expected_exception=TransactionFailed, match="not enough votes"):
        guild.pay(number=number, receiver=target)
    with pytest.raises(expected_exception=TransactionFailed, match="not a member"):
        guild.vote(signer=guild.officer, number=number, receiver=target, amount=sol(1))


def test_nobody_rises_alone(guild: Guild) -> None:
    for signer, member, role, message in [
        (guild.officer, guild.officer, "LEADER", "your role is not above"),
        (guild.officer, guild.bob, "OFFICER", "your role is not above"),
        (guild.officer, guild.leader, "MEMBER", "role is as high as yours"),
        (guild.ann, guild.bob, "MEMBER", "your role is not above"),
        (guild.bob, guild.bob, "MEMBER", "not a member"),
        (guild.leader, guild.bob, "LEADER", "your role is not above"),
    ]:
        with pytest.raises(expected_exception=TransactionFailed, match=message):
            guild.set_role(signer=signer, member=member, role=role)
    with pytest.raises(expected_exception=TransactionFailed, match="role is as high as yours"):
        guild.remove(signer=guild.ann, member=guild.officer)
    with pytest.raises(expected_exception=TransactionFailed, match="only officers and leaders"):
        guild.propose(signer=guild.ann, receiver=guild.ann.address, amount=1)


def test_there_is_always_one_leader(guild: Guild) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="a guild needs a leader"):
        guild.remove(signer=guild.leader, member=guild.leader)
    program = guild.program
    with pytest.raises(expected_exception=TransactionFailed, match="not a member"):
        program.give_leadership(leader=guild.leader, guild=guild.address, member=guild.bob.address)
    with pytest.raises(expected_exception=TransactionFailed, match="only the leader"):
        program.give_leadership(leader=guild.officer, guild=guild.address, member=guild.officer.address)
    program.give_leadership(leader=guild.leader, guild=guild.address, member=guild.leader.address)
    program.give_leadership(leader=guild.leader, guild=guild.address, member=guild.ann.address)
    roles = [role.name for role in program.Guild.at(guild.address).members.values()]
    assert roles == ["OFFICER", "OFFICER", "LEADER"]
    guild.remove(signer=guild.leader, member=guild.leader)  # now an officer, who may leave


def test_old_proposals_make_room(guild: Guild) -> None:
    target = guild.chain.wallet().address
    numbers = [guild.propose(signer=guild.leader, receiver=target, amount=amount) for amount in range(1, 5)]
    with pytest.raises(TransactionFailed):  # there is room for four
        guild.propose(signer=guild.leader, receiver=target, amount=5)
    guild.chain.advance(seconds=7 * DAY)
    with pytest.raises(expected_exception=TransactionFailed, match="too late"):
        guild.pay(number=numbers[0], receiver=target)
    assert guild.propose(signer=guild.leader, receiver=target, amount=6) == 4
    assert list(guild.program.Guild.at(guild.address).payments) == [4]


def test_the_rent_stays(guild: Guild) -> None:
    number = guild.propose(signer=guild.leader, receiver=guild.bob.address, amount=sol(10) + 1)
    with pytest.raises(TransactionFailed):
        guild.pay(number=number, receiver=guild.bob.address)


@pytest.mark.parametrize(argnames="name", argvalues=["ab", " Bakers", "Bakers ", ""])
def test_names(guild: Guild, name: str) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="three letters"):
        guild.program.found(founder=guild.leader, name=name)


def test_voting_for_a_payment_that_does_not_exist(guild: Guild) -> None:
    target = guild.chain.wallet().address
    number = guild.propose(signer=guild.officer, receiver=target, amount=5)
    with pytest.raises(expected_exception=TransactionFailed, match="no such payment"):
        guild.vote(signer=guild.leader, number=number + 1, receiver=target, amount=5)
