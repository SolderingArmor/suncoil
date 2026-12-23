"""Vesting: tokens for somebody, released bit by bit over time."""

from suncoil import (
    Address, AnyAccount, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    create_token_account, i64, instruction, now, require, transfer_tokens, u64, u128,
)


@account
class Schedule:
    funder: Address
    receiver: Address
    mint: Address
    total: u64
    claimed: u64
    starts_at: i64
    ends_at: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("schedule", self.funder, self.receiver, self.mint)

    def released(self) -> u64:
        """The tokens released so far: nothing at the start, all at the end."""
        if now() <= self.starts_at:
            return 0
        if now() >= self.ends_at:
            return self.total
        passed = u128(now() - self.starts_at)
        duration = u128(self.ends_at - self.starts_at)
        # In u128, because the product may not fit in u64.
        return u64(u128(self.total) * passed // duration)


@instruction
def create(
    funder: Payer, receiver: AnyAccount, mint: Mint, schedule: Init[Schedule], source: Mut[TokenAccount],
    safe: Mut[AnyAccount], total: u64, starts_at: i64, ends_at: i64,
) -> None:
    """Moves the tokens into ``safe``, a token account of the schedule."""
    require(condition=starts_at < ends_at, message="the end must be after the start")
    schedule.funder = funder.key
    schedule.receiver = receiver.key
    schedule.mint = mint.key
    schedule.total = total
    schedule.starts_at = starts_at
    schedule.ends_at = ends_at
    create_token_account(payer=funder, account=safe, owner=schedule, mint=mint)
    transfer_tokens(source=source, target=safe, authority=funder, amount=total)


@instruction
def claim(receiver: Signer, schedule: Mut[Schedule], safe: Mut[TokenAccount], target: Mut[TokenAccount]) -> u64:
    """Pays out what was released since the last time; returns the amount."""
    require(condition=schedule.receiver == receiver.key, message="not your tokens")
    require(condition=safe.owner == address_of(schedule) and safe.mint == schedule.mint, message="wrong safe")
    amount = schedule.released() - schedule.claimed
    require(condition=amount > 0, message="nothing to claim yet")
    schedule.claimed += amount
    transfer_tokens(source=safe, target=target, authority=schedule, amount=amount)
    return amount
