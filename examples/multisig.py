"""A shared wallet: a transaction runs once enough owners approve it.

A proposal can call any program, so the wallet can hold SOL and tokens,
upgrade programs, or use other protocols."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mut, Payer, Program, Seed, Signer, Wallet, account, address_of, close_account,
    instruction, invoke, raw, require, u8, u64,
)


@account
class Group:
    creator: Address
    id: u64
    owners: Annotated[list[Address], Max(10)]
    threshold: u8
    proposals: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("group", self.creator, self.id)


@account
class Proposal:
    group: Address
    number: u64
    program: Address
    accounts: Annotated[list[Address], Max(16)]
    data: Annotated[bytes, Max(512)]
    approvals: Annotated[list[Address], Max(10)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("proposal", self.group, self.number)


@instruction
def create_group(creator: Payer, group: Init[Group], id: u64, owners: Annotated[list[Address], Max(10)],
                 threshold: u8) -> None:
    require(threshold > 0 and u64(threshold) <= len(owners), "the threshold must be between 1 and the owners")
    for i in range(len(owners)):
        for j in range(i):
            require(owners[i] != owners[j], "an owner is listed twice")
    group.creator = creator.key
    group.id = id
    group.owners = owners
    group.threshold = threshold


@instruction
def propose(
    owner: Payer, group: Mut[Group], proposal: Init[Proposal], program: Address,
    accounts: Annotated[list[Address], Max(16)], data: Annotated[bytes, Max(512)],
) -> None:
    require(owner.key in group.owners, "not an owner")
    proposal.group = address_of(group)
    proposal.number = group.proposals
    proposal.program = program
    proposal.accounts = accounts
    proposal.data = data
    proposal.approvals.append(owner.key)
    group.proposals += 1


@instruction
def approve(owner: Signer, group: Group, proposal: Mut[Proposal]) -> None:
    require(proposal.group == address_of(group), "proposal of another group")
    require(owner.key in group.owners, "not an owner")
    require(owner.key not in proposal.approvals, "already approved")
    proposal.approvals.append(owner.key)


@instruction
def execute(
    group: Group, wallet: Wallet, proposal: Mut[Proposal], proposer: Mut[AnyAccount], program: Program,
    accounts: list[AnyAccount],
) -> None:
    """Runs an approved proposal; anyone may send this. ``wallet`` is the
    group's shared wallet, which signs the call."""
    require(proposal.group == address_of(group), "proposal of another group")
    require(len(proposal.approvals) >= u64(group.threshold), "not enough approvals")
    require(program.key == proposal.program, "wrong program")
    require(proposer.key == proposal.approvals[0], "the rent goes back to the proposer")
    require(len(accounts) == len(proposal.accounts), "wrong number of accounts")
    for i in range(len(accounts)):
        given = accounts[i]
        require(given.key == proposal.accounts[i], "wrong account")
    invoke(program=program, accounts=[*accounts], data=raw(proposal.data), authority=wallet,
           seeds=("wallet", address_of(group)))
    close_account(account=proposal, target=proposer)
