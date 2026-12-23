"""A savings circle, as friends run it all over the world: every month each
member pays the same amount, and one of them gets everything, until each had
their turn. Deposits cover for members who stop paying."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mut, Payer, Seed, Signer, account, close_account, i64, instruction, now, require,
    struct, transfer_lamports, u8, u64,
)

DAY: i64 = 24 * 60 * 60


@struct
class Member:
    address: Address
    deposit: u64
    has_paid: bool = False  # in this round
    debt: u64 = 0


@account
class Circle:
    founder: Address
    id: u64
    payment: u64
    deposit: u64
    size: u8
    days: u8  # of one round
    members: Annotated[list[Member], Max(12)]  # get the pot in this order
    round: u8
    ends_at: i64  # this round; 0 before the start
    pot: u64
    kept_back: u64  # debts that were paid from a pot; shared by all in the end

    def seeds(self) -> tuple[Seed, ...]:
        return ("circle", self.founder, self.id)

    @property
    def has_started(self) -> bool:
        return self.ends_at != 0

    @property
    def is_finished(self) -> bool:
        return self.has_started and self.round == self.size

    def number_of(self, address: Address) -> u64:
        for number, member in enumerate(self.members):
            if member.address == address:
                return number
        raise ValueError("not a member")

    def close_round(self) -> u64:
        """Takes missing payments from the deposits, and returns what the
        member whose turn it is gets."""
        for member in self.members:
            if not member.has_paid:
                covered = min(member.deposit, self.payment)
                member.deposit -= covered
                member.debt += self.payment - covered
                self.pot += covered
            member.has_paid = False
        receiver = self.members[self.round]
        settled = min(receiver.debt, self.pot)
        receiver.debt -= settled
        self.kept_back += settled
        amount, self.pot = self.pot - settled, 0
        self.round += 1
        # From now, if this comes late: everybody needs time to pay again.
        self.ends_at = max(self.ends_at, now()) + i64(self.days) * DAY
        return amount


@instruction
def found(founder: Payer, circle: Init[Circle], id: u64, payment: u64, deposit: u64, size: u8, days: u8) -> None:
    require(condition=2 <= size <= 12, message="two to twelve members")
    require(condition=payment > 0 and days > 0, message="how much, and how often?")
    circle.founder = founder.key
    circle.id = id
    circle.payment = payment
    circle.deposit = deposit
    circle.size = size
    circle.days = days


@instruction
def join(member: Mut[Signer], circle: Mut[Circle], payment: u64, deposit: u64, days: u8) -> None:
    """The first round starts when everybody is there."""
    require(condition=not circle.has_started, message="the circle has started")
    require(condition=(payment, deposit, days) == (circle.payment, circle.deposit, circle.days), message="other rules")
    require(condition=all(other.address != member.key for other in circle.members), message="you are in already")
    circle.members.append(Member(address=member.key, deposit=deposit))
    if len(circle.members) == circle.size:
        circle.ends_at = now() + i64(days) * DAY
    transfer_lamports(source=member, target=circle, amount=deposit)


@instruction
def leave(member: Mut[Signer], circle: Mut[Circle]) -> None:
    require(condition=not circle.has_started, message="the circle has started")
    left = circle.members.pop(circle.number_of(member.key))
    transfer_lamports(source=circle, target=member, amount=left.deposit)


@instruction
def pay(payer: Mut[Signer], circle: Mut[Circle], member: Address) -> None:
    """Anybody may pay for a member."""
    require(condition=circle.has_started and not circle.is_finished, message="not now")
    require(condition=now() < circle.ends_at, message="this round is over")
    paying = circle.members[circle.number_of(member)]
    require(condition=not paying.has_paid, message="paid already")
    paying.has_paid = True
    circle.pot += circle.payment
    transfer_lamports(source=payer, target=circle, amount=circle.payment)


@instruction
def pay_out(circle: Mut[Circle], receiver: Mut[AnyAccount]) -> u64:
    """Ends a round as soon as all have paid, or when its time is over.
    Anybody may call it."""
    require(condition=circle.has_started and not circle.is_finished, message="not now")
    require(condition=circle.members[circle.round].address == receiver.key, message="somebody else has their turn")
    require(condition=all(member.has_paid for member in circle.members) or now() >= circle.ends_at,
            message="somebody can still pay")
    amount = circle.close_round()
    transfer_lamports(source=circle, target=receiver, amount=amount)
    return amount


@instruction
def finish(circle: Mut[Circle], founder: Mut[AnyAccount], members: list[Mut[AnyAccount]]) -> None:
    """Returns the deposits. Anybody may call it, with all members in order."""
    require(condition=circle.is_finished and founder.key == circle.founder, message="not finished, or another founder")
    require(condition=len(members) == len(circle.members), message="pass all members")
    share = circle.kept_back // u64(circle.size)
    for wallet, member in zip(members, circle.members):
        require(condition=wallet.key == member.address, message="wrong order")
        transfer_lamports(source=circle, target=wallet, amount=member.deposit + share)
    close_account(account=circle, target=founder)
