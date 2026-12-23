"""A group with a treasury, where a role decides what a member may do and how
much their vote counts. Members with enough votes pay from the treasury."""

from enum import Enum
from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mut, Payer, Seed, Signer, account, i64, instruction, now, require, struct,
    transfer_lamports, u32, u64,
)

DAY: i64 = 24 * 60 * 60


class Role(Enum):
    MEMBER = 1
    OFFICER = 5
    LEADER = 10

    @property
    def votes(self) -> u64:
        return u64(self.value)

    def is_above(self, other: "Role") -> bool:
        return self.value > other.value


class NotAllowed(Exception):
    """The role of the signer is too low."""


class NotAMember(Exception):
    pass


@struct
class Payment:
    receiver: Address
    amount: u64
    ends_at: i64
    voters: Annotated[set[Address], Max(12)]


@account
class Guild:
    founder: Address
    name: Annotated[str, Max(24)]
    members: Annotated[dict[Address, Role], Max(12)]
    payments: Annotated[dict[u32, Payment], Max(4)]
    next_payment: u32

    def seeds(self) -> tuple[Seed, ...]:
        return ("guild", self.founder, self.name)

    def role_of(self, member: Address) -> Role:
        role = self.members.get(member)
        if role is None:
            raise NotAMember("not a member")
        return role

    def votes_for(self, payment: Payment) -> u64:
        """Counts roles as they are now: who was removed has no vote."""
        return sum(role.votes for member, role in self.members.items() if member in payment.voters)

    @property
    def all_votes(self) -> u64:
        return sum(role.votes for role in self.members.values())


@instruction
def found(founder: Payer, guild: Init[Guild], name: Annotated[str, Max(24)]) -> None:
    require(condition=name.strip() == name and len(name) >= 3, message="use a name of three letters or more")
    guild.founder = founder.key
    guild.name = name
    guild.members = {founder.key: Role.LEADER}


@instruction
def set_role(signer: Signer, guild: Mut[Guild], member: Address, role: Role) -> None:
    """Adds a member, or changes their role. Nobody gives a role as high as
    their own, or touches a member whose role is as high."""
    mine = guild.role_of(signer.key)
    if not mine.is_above(role):
        raise NotAllowed("your role is not above this one")
    if (old := guild.members.get(member)) is not None and not mine.is_above(old):
        raise NotAllowed("this member's role is as high as yours")
    guild.members[member] = role


@instruction
def remove(signer: Signer, guild: Mut[Guild], member: Address) -> None:
    """Everybody can leave; only a higher role removes others."""
    old = guild.role_of(member)
    if member != signer.key and not guild.role_of(signer.key).is_above(old):
        raise NotAllowed("this member's role is as high as yours")
    del guild.members[member]
    require(condition=any(role == Role.LEADER for role in guild.members.values()), message="a guild needs a leader")


@instruction
def give_leadership(leader: Signer, guild: Mut[Guild], member: Address) -> None:
    require(condition=guild.role_of(leader.key) == Role.LEADER, message="only the leader")
    guild.role_of(member)
    guild.members |= {leader.key: Role.OFFICER, member: Role.LEADER}


@instruction
def propose(signer: Signer, guild: Mut[Guild], receiver: Address, amount: u64) -> u32:
    if guild.role_of(signer.key) == Role.MEMBER:
        raise NotAllowed("only officers and leaders")
    # Old proposals make room for new ones.
    for old in list(guild.payments):
        if now() >= guild.payments[old].ends_at:
            del guild.payments[old]
    number = guild.next_payment
    guild.next_payment += 1
    guild.payments[number] = Payment(receiver=receiver, amount=amount, ends_at=now() + 7 * DAY, voters={signer.key})
    return number


@instruction
def vote(signer: Signer, guild: Mut[Guild], number: u32, receiver: Address, amount: u64) -> u64:
    """``receiver`` and ``amount`` say what the voter believes to vote for."""
    guild.role_of(signer.key)
    require(condition=number in guild.payments, message="no such payment")
    payment = guild.payments[number]
    require(condition=(payment.receiver, payment.amount) == (receiver, amount), message="another payment")
    require(condition=signer.key not in payment.voters, message="you have voted")
    guild.payments[number].voters.add(signer.key)
    return guild.votes_for(guild.payments[number])


@instruction
def pay(guild: Mut[Guild], receiver: Mut[AnyAccount], number: u32) -> None:
    require(condition=number in guild.payments, message="no such payment")
    payment = guild.payments.pop(number)
    require(condition=now() < payment.ends_at, message="too late")
    require(condition=payment.receiver == receiver.key, message="wrong receiver")
    require(condition=guild.votes_for(payment) * 2 > guild.all_votes, message="not enough votes")
    transfer_lamports(source=guild, target=receiver, amount=payment.amount)
