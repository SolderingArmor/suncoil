"""Quadratic funding: a sponsor's money is shared between projects, and many
small donations count more than one large one. A project's weight is the square
of the sum of the square roots of what each person gave, minus the donations
themselves. This only works if nobody can pretend to be many people, so a
verifier signs for each donor."""

from math import isqrt
from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, InitIfNeeded, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    create_token_account, i64, instruction, mul_div, now, require, transfer_tokens, u64, u128,
)

SCALE: u128 = 1_000_000  # makes square roots more exact


@account
class Round:
    sponsor: Address
    number: u64
    verifier: Address
    mint: Address
    safe: Address
    ends_at: i64
    pool: u64  # the sponsor's money
    weight: u128  # of all projects
    unpaid: u64  # projects that have not got their money

    def seeds(self) -> tuple[Seed, ...]:
        return ("round", self.sponsor, self.number)


@account
class Project:
    round: Address
    owner: Address
    name: Annotated[str, Max(32)]
    donated: u64
    roots: u128  # the sum of the square root of each person's donations
    is_paid: bool

    def seeds(self) -> tuple[Seed, ...]:
        return ("project", self.round, self.name)

    def weight(self) -> u128:
        square = self.roots * self.roots // SCALE
        # A single donation has no weight. Rounding could make it negative.
        return square - min(square, u128(self.donated))


@account
class Donation:
    """Everything one person gave to one project."""

    amount: u64
    project: Address
    donor: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("donation", self.project, self.donor)


def root(amount: u64) -> u128:
    return isqrt(u128(amount) * SCALE)


@instruction
def create_round(
    sponsor: Payer, round: Init[Round], mint: Mint, safe: Mut[AnyAccount], source: Mut[TokenAccount], number: u64,
    verifier: Address, ends_at: i64, pool: u64,
) -> None:
    require(condition=ends_at > now(), message="that is in the past")
    create_token_account(payer=sponsor, account=safe, owner=round, mint=mint)
    round.sponsor = sponsor.key
    round.number = number
    round.verifier = verifier
    round.mint = mint.key
    round.safe = safe.key
    round.ends_at = ends_at
    round.pool = pool
    transfer_tokens(source=source, target=safe, authority=sponsor, amount=pool)


@instruction
def add_project(
    sponsor: Payer, round: Mut[Round], project: Init[Project], owner: Address, name: Annotated[str, Max(32)],
) -> None:
    """The sponsor chooses who takes part."""
    require(condition=round.sponsor == sponsor.key, message="only the sponsor")
    require(condition=now() < round.ends_at, message="this round has ended")
    project.round = address_of(round)
    project.owner = owner
    project.name = name
    round.unpaid += 1


@instruction
def donate(
    donor: Payer, verifier: Signer, round: Mut[Round], project: Mut[Project], donation: InitIfNeeded[Donation],
    safe: Mut[TokenAccount], source: Mut[TokenAccount], amount: u64,
) -> None:
    require(condition=project.round == address_of(round) and safe.key == round.safe,
            message="accounts of another round")
    require(condition=verifier.key == round.verifier, message="the verifier has to sign")
    require(condition=now() < round.ends_at, message="this round has ended")
    donation.project = address_of(project)
    donation.donor = donor.key
    before, after = donation.amount, donation.amount + amount
    donation.amount = after

    old_weight = project.weight()
    # Several donations of one person count like a single one.
    project.roots = project.roots - root(before) + root(after)
    project.donated += amount
    round.weight = round.weight - old_weight + project.weight()
    transfer_tokens(source=source, target=safe, authority=donor, amount=amount)


@instruction
def pay(round: Mut[Round], project: Mut[Project], safe: Mut[TokenAccount], target: Mut[TokenAccount]) -> u64:
    """Anybody can send this after the end, once for each project."""
    require(condition=project.round == address_of(round) and safe.key == round.safe,
            message="accounts of another round")
    require(condition=now() >= round.ends_at, message="this round has not ended")
    require(condition=not project.is_paid, message="paid already")
    require(condition=target.owner == project.owner, message="the money belongs to the owner of the project")
    project.is_paid = True
    round.unpaid -= 1
    share: u64 = 0 if round.weight == 0 else u64(mul_div(a=u128(round.pool), b=project.weight(), divisor=round.weight))
    amount = project.donated + share
    transfer_tokens(source=safe, target=target, authority=round, amount=amount)
    return amount


@instruction
def take_rest(sponsor: Signer, round: Round, safe: Mut[TokenAccount], target: Mut[TokenAccount]) -> None:
    """What rounding left, or the whole pool if nothing had a weight."""
    require(condition=round.sponsor == sponsor.key and safe.key == round.safe, message="not your round")
    require(condition=now() >= round.ends_at and round.unpaid == 0, message="pay all projects first")
    transfer_tokens(source=safe, target=target, authority=round, amount=safe.amount)
