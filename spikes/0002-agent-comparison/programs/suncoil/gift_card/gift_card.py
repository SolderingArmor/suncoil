"""Gift cards: SOL that one person can spend in any shop until a date.
Afterwards the issuer gets back what is left."""

from suncoil import (
    Address, AnyAccount, Init, Mut, Payer, Seed, Signer, account, close_account, i64, instruction, now, require,
    transfer_lamports, u64,
)


@account
class GiftCard:
    """The card holds its SOL itself, on top of the rent for its storage."""

    issuer: Address
    recipient: Address
    id: u64
    balance: u64
    expires_at: i64  # the last second in which the card can be used

    def seeds(self) -> tuple[Seed, ...]:
        return ("card", self.issuer, self.id)


@instruction
def create(
    issuer: Payer, recipient: AnyAccount, card: Init[GiftCard], id: u64, amount: u64, expires_at: i64,
) -> None:
    """Moves ``amount`` from the issuer into a new card for ``recipient``."""
    require(amount > 0, "the amount must be more than 0")
    require(expires_at > now(), "the card must expire in the future")
    card.issuer = issuer.key
    card.recipient = recipient.key
    card.id = id
    card.balance = amount
    card.expires_at = expires_at
    transfer_lamports(source=issuer, target=card, amount=amount)


@instruction
def top_up(payer: Mut[Signer], card: Mut[GiftCard], amount: u64) -> None:
    """Anybody can add SOL until the card expires."""
    require(amount > 0, "the amount must be more than 0")
    require(now() <= card.expires_at, "the card has expired")
    card.balance += amount
    transfer_lamports(source=payer, target=card, amount=amount)


@instruction
def spend(recipient: Signer, shop: Mut[AnyAccount], card: Mut[GiftCard], amount: u64) -> None:
    """Pays ``amount`` to any shop. The shop can be any account, so it is not checked."""
    require(card.recipient == recipient.key, "not your card")
    require(amount > 0, "the amount must be more than 0")
    require(now() <= card.expires_at, "the card has expired")
    require(amount <= card.balance, "not enough on the card")
    card.balance -= amount
    transfer_lamports(source=card, target=shop, amount=amount)


@instruction
def refund(issuer: Mut[Signer], card: Mut[GiftCard]) -> None:
    """After the card has expired, the issuer gets everything in it and the rent."""
    require(card.issuer == issuer.key, "not your card")
    require(now() > card.expires_at, "the card has not expired")
    close_account(account=card, target=issuer)
