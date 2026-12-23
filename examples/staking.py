"""Staking: lock tokens, and share a stream of rewards. Every token earns the
same in every second, however many people stake: one number for the whole
pool, the reward per token so far, is enough to know what everybody earned."""

from suncoil import (
    Address, AnyAccount, Init, InitIfNeeded, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    create_token_account, i64, instruction, mul_div, now, require, transfer_tokens, u64, u128, wrapping_add,
    wrapping_sub,
)

SCALE: u128 = 2**64  # small fractions of a reward still count
WEEK: i64 = 7 * 24 * 60 * 60


@account
class Pool:
    admin: Address
    stake_mint: Address
    reward_mint: Address
    staked_in: Address  # token accounts of the pool
    rewards_in: Address
    staked: u64
    rate: u128  # rewards per second, times SCALE
    ends_at: i64
    updated_at: i64
    per_token: u128  # rewards of one token since the beginning, times SCALE

    def seeds(self) -> tuple[Seed, ...]:
        return ("pool", self.admin, self.stake_mint, self.reward_mint)

    def update(self) -> None:
        until = min(now(), self.ends_at)
        if until > self.updated_at and self.staked > 0:
            added = self.rate * u128(until - self.updated_at) // u128(self.staked)
            # Only differences matter, so it may start again at 0.
            self.per_token = wrapping_add(a=self.per_token, b=added)
        self.updated_at = max(self.updated_at, until)


@account
class Stake:
    pool: Address
    owner: Address
    amount: u64
    per_token: u128  # of the pool, when this was last updated
    earned: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("stake", self.pool, self.owner)

    def update(self, per_token: u128) -> None:
        self.earned += u64(mul_div(a=u128(self.amount), b=wrapping_sub(a=per_token, b=self.per_token), divisor=SCALE))
        self.per_token = per_token


@instruction
def create(
    admin: Payer, pool: Init[Pool], stake_mint: Mint, reward_mint: Mint, staked_in: Mut[AnyAccount],
    rewards_in: Mut[AnyAccount],
) -> None:
    """The mints must differ: stakes and rewards must not mix."""
    require(condition=stake_mint.key != reward_mint.key, message="two different tokens are needed")
    pool.admin = admin.key
    pool.stake_mint = stake_mint.key
    pool.reward_mint = reward_mint.key
    pool.staked_in = staked_in.key
    pool.rewards_in = rewards_in.key
    create_token_account(payer=admin, account=staked_in, owner=pool, mint=stake_mint)
    create_token_account(payer=admin, account=rewards_in, owner=pool, mint=reward_mint)


@instruction
def fund(admin: Signer, pool: Mut[Pool], rewards_in: Mut[TokenAccount], source: Mut[TokenAccount], amount: u64) -> None:
    """Pays ``amount`` out over the next week, with what is left of the last.
    Rewards for seconds in which nobody stakes stay in the pool."""
    require(condition=pool.admin == admin.key, message="only the admin")
    require(condition=rewards_in.key == pool.rewards_in, message="wrong account for rewards")
    pool.update()
    left = pool.rate * u128(max(pool.ends_at - now(), 0))
    pool.rate = (left + u128(amount) * SCALE) // u128(WEEK)
    pool.updated_at = now()
    pool.ends_at = now() + WEEK
    transfer_tokens(source=source, target=rewards_in, authority=admin, amount=amount)


@instruction
def stake(
    owner: Payer, pool: Mut[Pool], position: InitIfNeeded[Stake], staked_in: Mut[TokenAccount],
    source: Mut[TokenAccount], amount: u64,
) -> None:
    require(condition=staked_in.key == pool.staked_in, message="wrong account for stakes")
    pool.update()
    position.pool = address_of(pool)
    position.owner = owner.key
    position.update(pool.per_token)
    position.amount += amount
    pool.staked += amount
    transfer_tokens(source=source, target=staked_in, authority=owner, amount=amount)


@instruction
def unstake(
    owner: Signer, pool: Mut[Pool], position: Mut[Stake], staked_in: Mut[TokenAccount], target: Mut[TokenAccount],
    amount: u64,
) -> None:
    """Works also if the account for rewards is empty."""
    require(condition=position.pool == address_of(pool) and position.owner == owner.key, message="not your stake")
    require(condition=staked_in.key == pool.staked_in, message="wrong account for stakes")
    pool.update()
    position.update(pool.per_token)
    position.amount -= amount
    pool.staked -= amount
    transfer_tokens(source=staked_in, target=target, authority=pool, amount=amount)


@instruction
def claim(
    owner: Signer, pool: Mut[Pool], position: Mut[Stake], rewards_in: Mut[TokenAccount], target: Mut[TokenAccount],
) -> u64:
    require(condition=position.pool == address_of(pool) and position.owner == owner.key, message="not your stake")
    require(condition=rewards_in.key == pool.rewards_in, message="wrong account for rewards")
    pool.update()
    position.update(pool.per_token)
    amount = position.earned
    position.earned = 0
    transfer_tokens(source=rewards_in, target=target, authority=pool, amount=amount)
    return amount
