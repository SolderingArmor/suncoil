"""Crowdfunding: the creator gets the money if the goal is reached in time;
otherwise everybody takes back what they gave."""

from suncoil import (
    Address, Init, InitIfNeeded, Mut, Payer, Seed, Signer, account, address_of, close_account, i64, instruction, now,
    require, transfer_lamports, u64,
)


@account
class Campaign:
    creator: Address
    id: u64
    goal: u64
    raised: u64
    ends_at: i64
    collected: bool

    def seeds(self) -> tuple[Seed, ...]:
        return ("campaign", self.creator, self.id)


@account
class Pledge:
    """What one backer has given to one campaign."""

    campaign: Address
    backer: Address
    amount: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("pledge", self.campaign, self.backer)


@instruction
def start(creator: Payer, campaign: Init[Campaign], id: u64, goal: u64, ends_at: i64) -> None:
    require(condition=goal > 0, message="the goal must be positive")
    require(condition=ends_at > now(), message="the end is in the past")
    campaign.creator = creator.key
    campaign.id = id
    campaign.goal = goal
    campaign.ends_at = ends_at


@instruction
def back(backer: Payer, campaign: Mut[Campaign], pledge: InitIfNeeded[Pledge], amount: u64) -> None:
    """Backers can give several times: the pledge is created the first time."""
    require(condition=now() < campaign.ends_at, message="the campaign has ended")
    pledge.campaign = address_of(campaign)
    pledge.backer = backer.key
    pledge.amount += amount
    campaign.raised += amount
    transfer_lamports(source=backer, target=campaign, amount=amount)


@instruction
def collect(creator: Mut[Signer], campaign: Mut[Campaign]) -> None:
    require(condition=campaign.creator == creator.key, message="not your campaign")
    require(condition=now() >= campaign.ends_at, message="the campaign is still running")
    require(condition=campaign.raised >= campaign.goal, message="the goal was not reached")
    require(condition=not campaign.collected, message="already collected")
    campaign.collected = True
    transfer_lamports(source=campaign, target=creator, amount=campaign.raised)


@instruction
def leave(backer: Mut[Signer], campaign: Mut[Campaign], pledge: Mut[Pledge]) -> None:
    """After the end. Pays the pledge back if the goal was missed, and always
    returns the deposit for the pledge's account."""
    require(condition=pledge.campaign == address_of(campaign) and pledge.backer == backer.key,
            message="not your pledge")
    require(condition=now() >= campaign.ends_at, message="the campaign is still running")
    if campaign.raised < campaign.goal:
        transfer_lamports(source=campaign, target=backer, amount=pledge.amount)
    close_account(account=pledge, target=backer)
