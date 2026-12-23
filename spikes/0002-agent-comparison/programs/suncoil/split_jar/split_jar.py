"""A tip jar that two people share. Every tip is split when it arrives, and
each of the two takes their part when they like."""

from suncoil import (
    Address, AnyAccount, Init, Mut, Payer, Seed, Signer, account, instruction, mul_div, require, transfer_lamports,
    u16, u64,
)

MAX_BPS: u16 = 10_000


@account
class Jar:
    """The agreement of the two, and what each of them can take now."""

    creator: Address
    partner: Address
    id: u64
    partner_bps: u16
    creator_due: u64
    partner_due: u64

    def seeds(self) -> tuple[Seed, ...]:
        """One jar for each creator and id."""
        return ("jar", self.creator, self.id)


@instruction
def open(creator: Payer, partner: AnyAccount, jar: Init[Jar], id: u64, partner_bps: u16) -> None:
    """Creates an empty jar. The partner does not have to sign."""
    require(partner_bps <= MAX_BPS, "the partner's part is at most 10000")
    require(partner.key != creator.key, "creator and partner have to be different")
    jar.creator = creator.key
    jar.partner = partner.key
    jar.id = id
    jar.partner_bps = partner_bps
    jar.creator_due = 0
    jar.partner_due = 0


@instruction
def tip(tipper: Mut[Signer], jar: Mut[Jar], amount: u64) -> None:
    """Moves SOL into the jar and splits it by the current parts."""
    require(amount > 0, "a tip has to be more than 0")
    partner_part: u64 = mul_div(a=amount, b=u64(jar.partner_bps), divisor=u64(MAX_BPS))
    jar.partner_due += partner_part
    jar.creator_due += amount - partner_part
    transfer_lamports(source=tipper, target=jar, amount=amount)


@instruction
def withdraw(member: Mut[Signer], jar: Mut[Jar]) -> None:
    """Pays the creator or the partner all that they are due."""
    amount: u64 = 0
    if member.key == jar.creator:
        amount = jar.creator_due
        jar.creator_due = 0
    elif member.key == jar.partner:
        amount = jar.partner_due
        jar.partner_due = 0
    else:
        raise ValueError("not a member of this jar")

    require(amount > 0, "nothing to withdraw")
    transfer_lamports(source=jar, target=member, amount=amount)


@instruction
def change_split(creator: Signer, partner: Signer, jar: Mut[Jar], partner_bps: u16) -> None:
    """Changes the parts for later tips. Both have to agree."""
    require(jar.creator == creator.key, "not the creator of this jar")
    require(jar.partner == partner.key, "not the partner of this jar")
    require(partner_bps <= MAX_BPS, "the partner's part is at most 10000")
    jar.partner_bps = partner_bps
