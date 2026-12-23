"""Commitment pool: lock tokens until a date. Those who leave early pay a
penalty to those who stay.

One number for the whole pool, the penalties per deposited token so far, is
enough to know what every member earned, however many there are."""

from suncoil import (
    Address, AnyAccount, Init, InitIfNeeded, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    close_account, create_token_account, i64, instruction, mul_div, mul_div_up, now, owner_of, require,
    transfer_tokens, u64, u128, wrapping_add, wrapping_sub,
)
from suncoil.addresses import TOKEN_PROGRAM

# Rounding `earned_per_token` down costs a member less than amount / SCALE, so
# less than 1 base unit, for each penalty. `Member.settle` rounds once more.
SCALE: u128 = 2**64
PENALTY_PERCENT: u64 = 10


@account
class Pool:
    creator: Address
    id: u64
    mint: Address
    end_time: i64
    total: u64  # deposits of the present members
    vault: Address  # the token account of the pool
    earned_per_token: u128  # penalties for one deposited token so far, times SCALE; wraps around

    def seeds(self) -> tuple[Seed, ...]:
        return ("pool", self.creator, self.id)

    def share(self, penalty: u64) -> None:
        """Gives ``penalty`` to the deposits in ``total``, which must not be 0.

        Only differences matter, so the sum may wrap around. Else large
        deposits next to a tiny one could make it overflow and block the
        pool. The difference for a member with a deposit always fits: times
        the deposit it is at most SCALE times the tokens in the vault."""
        added = u128(penalty) * SCALE // u128(self.total)
        self.earned_per_token = wrapping_add(a=self.earned_per_token, b=added)


@account
class Member:
    pool: Address
    owner: Address
    amount: u64  # own deposits
    earned: u64  # from penalties until the last settlement
    settled_per_token: u128  # `earned_per_token` of the pool at that time

    def seeds(self) -> tuple[Seed, ...]:
        return ("member", self.pool, self.owner)

    def check(self, pool: Address, owner: Address) -> None:
        require(self.pool == pool, "this member belongs to another pool")
        require(self.owner == owner, "not your membership")

    def settle(self, earned_per_token: u128) -> None:
        """Adds what the deposit earned since the last settlement."""
        difference = wrapping_sub(a=earned_per_token, b=self.settled_per_token)
        self.earned += u64(mul_div(a=u128(self.amount), b=difference, divisor=SCALE))
        self.settled_per_token = earned_per_token


def check_tokens(owner: Signer, pool: Pool, owner_tokens: TokenAccount, vault: TokenAccount) -> None:
    require(vault.key == pool.vault, "not the token account of the pool")
    require(owner_tokens.mint == pool.mint, "wrong token")
    require(owner_tokens.owner == owner.key, "not your token account")


@instruction
def create_pool(
    creator: Payer, mint: Mint, pool: Init[Pool], vault: Mut[AnyAccount], id: u64, end_time: i64,
) -> None:
    """Token-2022 is refused: its transfer fees and other extensions could
    leave less in the vault than the members own."""
    require(owner_of(mint) == TOKEN_PROGRAM, "only tokens of the SPL Token program")
    require(end_time > now(), "the end must be in the future")
    pool.creator = creator.key
    pool.id = id
    pool.mint = mint.key
    pool.end_time = end_time
    pool.vault = vault.key
    create_token_account(payer=creator, account=vault, owner=pool, mint=mint)


@instruction
def join(
    owner: Payer, pool: Mut[Pool], member: InitIfNeeded[Member], owner_tokens: Mut[TokenAccount],
    vault: Mut[TokenAccount], amount: u64,
) -> None:
    """Deposits tokens, also of somebody who is a member already."""
    member.pool = address_of(pool)
    member.owner = owner.key
    check_tokens(owner=owner, pool=pool, owner_tokens=owner_tokens, vault=vault)
    require(now() < pool.end_time, "the pool has ended")
    require(amount > 0, "deposit something")

    member.settle(pool.earned_per_token)  # with the old deposit
    member.amount += amount
    pool.total += amount
    transfer_tokens(source=owner_tokens, target=vault, authority=owner, amount=amount)


@instruction
def leave(
    owner: Mut[Signer], pool: Mut[Pool], member: Mut[Member], owner_tokens: Mut[TokenAccount],
    vault: Mut[TokenAccount],
) -> None:
    """Before the end: the others get a part of the deposit."""
    member.check(pool=address_of(pool), owner=owner.key)
    check_tokens(owner=owner, pool=pool, owner_tokens=owner_tokens, vault=vault)
    require(now() < pool.end_time, "the pool has ended: use finish")

    member.settle(pool.earned_per_token)
    pool.total -= member.amount
    penalty: u64 = 0
    if pool.total > 0:  # every member has a deposit, so there are others
        penalty = mul_div_up(a=member.amount, b=PENALTY_PERCENT, divisor=100)
        pool.share(penalty)

    payout = member.amount - penalty + member.earned
    transfer_tokens(source=vault, target=owner_tokens, authority=pool, amount=payout)
    close_account(account=member, target=owner)


@instruction
def finish(
    owner: Mut[Signer], pool: Mut[Pool], member: Mut[Member], owner_tokens: Mut[TokenAccount],
    vault: Mut[TokenAccount],
) -> None:
    """From the end on: everything is paid."""
    member.check(pool=address_of(pool), owner=owner.key)
    check_tokens(owner=owner, pool=pool, owner_tokens=owner_tokens, vault=vault)
    require(now() >= pool.end_time, "the pool has not ended")

    member.settle(pool.earned_per_token)
    pool.total -= member.amount
    payout = member.amount + member.earned
    transfer_tokens(source=vault, target=owner_tokens, authority=pool, amount=payout)
    close_account(account=member, target=owner)
