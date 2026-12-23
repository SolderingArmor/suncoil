"""A DAO: holders of a token decide together what happens with a treasury.
Voting tokens stay locked until the vote ends, so nobody votes twice with the
same ones. A decision runs after a delay, in which people can see it."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, InitIfNeeded, Max, Mint, Mut, Payer, Program, Seed, Signer, TokenAccount, Wallet, account,
    address_of, create_token_account, i64, instruction, invoke, now, raw, require, transfer_tokens, u64,
)


@account
class Dao:
    creator: Address
    id: u64
    mint: Address
    safe: Address  # the locked tokens; not the treasury
    voting_time: i64
    delay: i64
    quorum: u64  # so many tokens must vote yes
    needed_to_propose: u64
    proposals: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("dao", self.creator, self.id)


@account
class Member:
    dao: Address
    owner: Address
    tokens: u64
    locked_until: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("member", self.dao, self.owner)


@account
class Proposal:
    """One call, signed by the treasury."""

    dao: Address
    number: u64
    link: Annotated[str, Max(100)]  # where it is explained
    program: Address
    accounts: Annotated[list[Address], Max(16)]
    data: Annotated[bytes, Max(400)]
    yes: u64
    no: u64
    ends_at: i64
    is_done: bool

    def seeds(self) -> tuple[Seed, ...]:
        return ("proposal", self.dao, self.number)


@account
class Ballot:
    """Exists once a member has voted."""

    proposal: Address
    member: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("ballot", self.proposal, self.member)


@instruction
def create_dao(
    creator: Payer, dao: Init[Dao], mint: Mint, safe: Mut[AnyAccount], id: u64, voting_time: i64, delay: i64,
    quorum: u64, needed_to_propose: u64,
) -> None:
    require(condition=voting_time > 0 and delay >= 0 and quorum > 0, message="wrong rules")
    dao.creator = creator.key
    dao.id = id
    dao.mint = mint.key
    dao.safe = safe.key
    dao.voting_time = voting_time
    dao.delay = delay
    dao.quorum = quorum
    dao.needed_to_propose = needed_to_propose
    create_token_account(payer=creator, account=safe, owner=dao, mint=mint)


@instruction
def join(
    owner: Payer, dao: Dao, member: InitIfNeeded[Member], safe: Mut[TokenAccount], source: Mut[TokenAccount],
    amount: u64,
) -> None:
    require(condition=safe.key == dao.safe, message="wrong safe")
    member.dao = address_of(dao)
    member.owner = owner.key
    member.tokens += amount
    transfer_tokens(source=source, target=safe, authority=owner, amount=amount)


@instruction
def leave(
    owner: Signer, dao: Dao, member: Mut[Member], safe: Mut[TokenAccount], target: Mut[TokenAccount], amount: u64,
) -> None:
    require(condition=member.dao == address_of(dao) and member.owner == owner.key, message="not your membership")
    require(condition=safe.key == dao.safe, message="wrong safe")
    require(condition=now() >= member.locked_until, message="your tokens vote until then")
    member.tokens -= amount
    transfer_tokens(source=safe, target=target, authority=dao, amount=amount)


@instruction
def propose(
    owner: Payer, dao: Mut[Dao], member: Member, proposal: Init[Proposal], link: Annotated[str, Max(100)],
    program: Address, accounts: Annotated[list[Address], Max(16)], data: Annotated[bytes, Max(400)],
) -> None:
    require(condition=member.dao == address_of(dao) and member.owner == owner.key, message="not your membership")
    require(condition=member.tokens >= dao.needed_to_propose, message="not enough tokens")
    proposal.dao = address_of(dao)
    proposal.number = dao.proposals
    proposal.link = link
    proposal.program = program
    proposal.accounts = accounts
    proposal.data = data
    proposal.ends_at = now() + dao.voting_time
    dao.proposals += 1


@instruction
def vote(owner: Payer, member: Mut[Member], proposal: Mut[Proposal], ballot: Init[Ballot], is_yes: bool) -> None:
    require(condition=member.owner == owner.key, message="not your membership")
    require(condition=proposal.dao == member.dao, message="proposal of another DAO")
    require(condition=now() < proposal.ends_at, message="the vote is over")
    ballot.proposal = address_of(proposal)
    ballot.member = address_of(member)
    if is_yes:
        proposal.yes += member.tokens
    else:
        proposal.no += member.tokens
    member.locked_until = max(member.locked_until, proposal.ends_at)


@instruction
def execute(
    dao: Dao, proposal: Mut[Proposal], treasury: Wallet, program: Program, accounts: list[AnyAccount],
) -> None:
    """Runs a decision; anybody may send this."""
    require(condition=proposal.dao == address_of(dao), message="proposal of another DAO")
    require(condition=not proposal.is_done, message="done already")
    require(condition=now() >= proposal.ends_at + dao.delay, message="too early")
    require(condition=proposal.yes > proposal.no and proposal.yes >= dao.quorum, message="not accepted")
    require(condition=program.key == proposal.program, message="wrong program")
    require(condition=len(accounts) == len(proposal.accounts), message="wrong number of accounts")
    for i in range(len(accounts)):
        given = accounts[i]
        require(condition=given.key == proposal.accounts[i], message="wrong account")
    proposal.is_done = True
    invoke(program=program, accounts=[*accounts], data=raw(proposal.data), authority=treasury,
           seeds=("treasury", address_of(dao)))
