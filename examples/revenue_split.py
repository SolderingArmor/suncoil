"""Shares the income of a band, a team or a project. Anybody can send SOL to
the split like to a wallet; every member takes their part when they like. If
the shares change, what came in before is still shared the old way."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mut, Payer, Seed, Signer, account, data_size, instruction, lamports_of,
    minimum_balance, mul_div, require, transfer_lamports, u16, u64,
)

Shares = Annotated[dict[Address, u16], Max(10)]


@account
class Split:
    manager: Address
    id: u64
    shares: Shares
    owed: Annotated[dict[Address, u64], Max(20)]  # also to former members

    def seeds(self) -> tuple[Seed, ...]:
        return ("split", self.manager, self.id)

    def share_income(self, income: u64) -> None:
        """What cannot be shared equally waits for the next time."""
        total = u64(sum(self.shares.values()))
        for member, share in self.shares.items():
            part = mul_div(a=income, b=u64(share), divisor=total)
            self.owed[member] = self.owed.get(member, 0) + part


def new_income(split: Split) -> u64:
    """What came in since the last time: everything but the rent and what is
    already somebody's."""
    kept = minimum_balance(data_size(split)) + sum(split.owed.values())
    return lamports_of(split) - kept


def check_shares(shares: Shares) -> None:
    require(condition=len(shares) > 0, message="somebody has to get the money")
    require(condition=all(share > 0 for share in shares.values()), message="a share cannot be zero")
    require(condition=sum(u64(share) for share in shares.values()) <= 10_000, message="too many shares")


@instruction
def create(manager: Payer, split: Init[Split], id: u64, shares: Shares) -> None:
    check_shares(shares)
    split.manager = manager.key
    split.id = id
    split.shares = shares


@instruction
def change_shares(manager: Signer, split: Mut[Split], shares: Shares) -> None:
    require(condition=split.manager == manager.key, message="only the manager")
    check_shares(shares)
    split.share_income(new_income(split))
    split.shares = shares
    # Who left and got everything does not take up room.
    split.owed = {member: amount for member, amount in split.owed.items() if amount > 0 or member in shares}


@instruction
def take(split: Mut[Split], member: Mut[AnyAccount]) -> u64:
    """Anybody may ask for it; the money goes to the member."""
    split.share_income(new_income(split))
    amount = split.owed.pop(member.key, 0)
    require(condition=amount > 0, message="nothing to take")
    transfer_lamports(source=split, target=member, amount=amount)
    return amount


@instruction
def take_all(split: Mut[Split], members: list[Mut[AnyAccount]]) -> u64:
    split.share_income(new_income(split))
    before = sum(split.owed.values())
    for member in members:
        if (amount := split.owed.pop(member.key, 0)) > 0:
            transfer_lamports(source=split, target=member, amount=amount)
    return before - sum(split.owed.values())


@instruction
def balance_of(split: Split, member: Address) -> u64:
    """What `take` would pay now."""
    waiting = split.owed.get(member, 0)
    if member not in split.shares:
        return waiting
    total = u64(sum(split.shares.values()))
    return waiting + mul_div(a=new_income(split), b=u64(split.shares[member]), divisor=total)
