"""A pool with concentrated liquidity: everybody chooses the prices between
which their tokens work. Inside of its range, a position earns fees.

Prices are kept as square roots with 64 bits after the point, because then
the amounts follow from additions: ``b = liquidity * (new - old)``."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, InitIfNeeded, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    create_token_account, i32, i128, instruction, mul_div, mul_div_up, require, struct, transfer_tokens, u32, u64, u128,
    wrapping_add, wrapping_sub,
)

ONE: u128 = 1 << 64
ROOT_STEP: u128 = 18_447_666_387_855_959_850  # sqrt(1.0001): each tick is 0.01 % more
HIGHEST: u128 = (1 << 128) - 1
FARTHEST: i32 = 200_000
MAX_TICKS: u32 = 64


@struct
class Tick:
    """An end of at least one position."""

    index: i32
    net: i128  # liquidity that starts here, minus what ends here
    positions: u128  # liquidity of all positions with an end here
    fees_a: u128  # collected on the other side of this tick, seen from the price
    fees_b: u128


@struct
class Fees:
    a: u128
    b: u128


@struct
class Amounts:
    a: u64
    b: u64


@account
class Pool:
    mint_a: Address
    mint_b: Address
    vault_a: Address
    vault_b: Address
    fee: u32  # of 1,000,000
    root_price: u128
    liquidity: u64  # at the current price
    fees_a: u128  # since the beginning, for one liquidity, with 64 bits after the point
    fees_b: u128
    below: u64  # how many of the ticks are below the price
    ticks: Annotated[list[Tick], Max(MAX_TICKS)]  # by index

    def seeds(self) -> tuple[Seed, ...]:
        return ("pool", self.mint_a, self.mint_b, self.fee)

    def use_tick(self, index: i32) -> u64:
        """The position of a tick in the list, which is added if it is new."""
        position: u64 = 0
        while position < len(self.ticks) and self.ticks[position].index < index:
            position += 1
        if position < len(self.ticks) and self.ticks[position].index == index:
            return position
        tick = Tick(index=index, net=0, positions=0, fees_a=0, fees_b=0)
        if root_price_of(index) <= self.root_price:
            tick.fees_a = self.fees_a
            tick.fees_b = self.fees_b
            self.below += 1
        self.ticks.insert(position, tick)
        return position

    def fees_between(self, lower: u64, upper: u64) -> Fees:
        """Fees of one liquidity in this range. Only differences of the
        result have a meaning, so all of this may wrap around."""
        below = self.ticks[lower]
        above = self.ticks[upper]
        below_a = below.fees_a if lower < self.below else wrapping_sub(a=self.fees_a, b=below.fees_a)
        below_b = below.fees_b if lower < self.below else wrapping_sub(a=self.fees_b, b=below.fees_b)
        above_a = above.fees_a if upper >= self.below else wrapping_sub(a=self.fees_a, b=above.fees_a)
        above_b = above.fees_b if upper >= self.below else wrapping_sub(a=self.fees_b, b=above.fees_b)
        return Fees(
            a=wrapping_sub(a=wrapping_sub(a=self.fees_a, b=below_a), b=above_a),
            b=wrapping_sub(a=wrapping_sub(a=self.fees_b, b=below_b), b=above_b),
        )

    def drop_unused(self, position: u64) -> None:
        if self.ticks[position].positions == 0:
            del self.ticks[position]
            if position < self.below:
                self.below -= 1

    def cross(self, position: u64, is_up: bool) -> None:
        """The price moves over a tick: positions start and end."""
        net = self.ticks[position].net
        self.ticks[position].fees_a = wrapping_sub(a=self.fees_a, b=self.ticks[position].fees_a)
        self.ticks[position].fees_b = wrapping_sub(a=self.fees_b, b=self.ticks[position].fees_b)
        if is_up:
            self.liquidity = u64(i128(self.liquidity) + net)
            self.below += 1
        else:
            self.liquidity = u64(i128(self.liquidity) - net)
            self.below -= 1


@account
class Position:
    pool: Address
    owner: Address
    lower: i32
    upper: i32
    liquidity: u64
    seen_a: u128  # fees of its range that are paid already
    seen_b: u128
    owed_a: u64
    owed_b: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("position", self.pool, self.owner, self.lower, self.upper)

    def collect(self, fees: Fees) -> None:
        self.owed_a += u64(mul_div(a=wrapping_sub(a=fees.a, b=self.seen_a), b=u128(self.liquidity), divisor=ONE))
        self.owed_b += u64(mul_div(a=wrapping_sub(a=fees.b, b=self.seen_b), b=u128(self.liquidity), divisor=ONE))
        self.seen_a = fees.a
        self.seen_b = fees.b


def root_price_of(index: i32) -> u128:
    """``sqrt(1.0001) ** index``"""
    price = ONE
    factor = ROOT_STEP
    exponent = abs(index)
    while exponent > 0:
        if exponent % 2 == 1:
            price = mul_div(a=price, b=factor, divisor=ONE)
        exponent //= 2
        if exponent > 0:
            factor = mul_div(a=factor, b=factor, divisor=ONE)
    return price if index >= 0 else HIGHEST // price


def amount_a(liquidity: u64, low: u128, high: u128, is_paid_in: bool) -> u128:
    """``liquidity * (1 / low - 1 / high)``. What users pay is rounded up,
    what they get is rounded down. The way to a far price can need more tokens
    than exist, so this is a u128."""
    if is_paid_in:
        return mul_div_up(a=mul_div_up(a=u128(liquidity) * ONE, b=high - low, divisor=high), b=1, divisor=low)
    return mul_div(a=u128(liquidity) * ONE, b=high - low, divisor=high) // low


def amount_b(liquidity: u64, low: u128, high: u128, is_paid_in: bool) -> u128:
    if is_paid_in:
        return mul_div_up(a=u128(liquidity), b=high - low, divisor=ONE)
    return mul_div(a=u128(liquidity), b=high - low, divisor=ONE)


def amounts(pool: Pool, lower: i32, upper: i32, liquidity: u64, is_paid_in: bool) -> Amounts:
    """The tokens behind ``liquidity`` in a range: only a above the price,
    only b below it, and both around it."""
    low = root_price_of(lower)
    high = root_price_of(upper)
    middle = min(max(pool.root_price, low), high)
    return Amounts(
        a=u64(amount_a(liquidity=liquidity, low=middle, high=high, is_paid_in=is_paid_in)),
        b=u64(amount_b(liquidity=liquidity, low=low, high=middle, is_paid_in=is_paid_in)),
    )


@instruction
def create_pool(
    payer: Payer, pool: Init[Pool], mint_a: Mint, mint_b: Mint, vault_a: Mut[AnyAccount], vault_b: Mut[AnyAccount],
    fee: u32, first_tick: i32,
) -> None:
    require(condition=mint_a.key < mint_b.key, message="pass the mint with the smaller address first")
    require(condition=fee < 100_000 and abs(first_tick) < FARTHEST, message="wrong settings")
    pool.mint_a = mint_a.key
    pool.mint_b = mint_b.key
    pool.vault_a = vault_a.key
    pool.vault_b = vault_b.key
    pool.fee = fee
    pool.root_price = root_price_of(first_tick)
    create_token_account(payer=payer, account=vault_a, owner=pool, mint=mint_a)
    create_token_account(payer=payer, account=vault_b, owner=pool, mint=mint_b)


@instruction
def add(
    owner: Payer, pool: Mut[Pool], position: InitIfNeeded[Position], vault_a: Mut[TokenAccount],
    vault_b: Mut[TokenAccount], user_a: Mut[TokenAccount], user_b: Mut[TokenAccount], lower: i32, upper: i32,
    liquidity: u64, most_a: u64, most_b: u64,
) -> Amounts:
    """Returns what the owner paid."""
    require(condition=vault_a.key == pool.vault_a and vault_b.key == pool.vault_b, message="wrong vaults")
    require(condition=-FARTHEST <= lower < upper <= FARTHEST, message="wrong range")
    require(condition=liquidity > 0, message="nothing to add")
    position.pool = address_of(pool)
    position.owner = owner.key
    position.lower = lower
    position.upper = upper

    low = pool.use_tick(lower)
    high = pool.use_tick(upper)
    position.collect(pool.fees_between(lower=low, upper=high))
    position.liquidity += liquidity
    pool.ticks[low].positions += u128(liquidity)
    pool.ticks[low].net += i128(liquidity)
    pool.ticks[high].positions += u128(liquidity)
    pool.ticks[high].net -= i128(liquidity)
    if low < pool.below <= high:
        pool.liquidity += liquidity

    paid = amounts(pool=pool, lower=lower, upper=upper, liquidity=liquidity, is_paid_in=True)
    require(condition=paid.a <= most_a and paid.b <= most_b, message="the price has changed")
    transfer_tokens(source=user_a, target=vault_a, authority=owner, amount=paid.a)
    transfer_tokens(source=user_b, target=vault_b, authority=owner, amount=paid.b)
    return paid


@instruction
def remove(
    owner: Signer, pool: Mut[Pool], position: Mut[Position], vault_a: Mut[TokenAccount], vault_b: Mut[TokenAccount],
    user_a: Mut[TokenAccount], user_b: Mut[TokenAccount], liquidity: u64, least_a: u64, least_b: u64,
) -> Amounts:
    """Returns what the owner gets, with all fees. ``liquidity`` can be 0, to
    get only the fees."""
    require(condition=position.owner == owner.key and position.pool == address_of(pool), message="not your position")
    require(condition=vault_a.key == pool.vault_a and vault_b.key == pool.vault_b, message="wrong vaults")
    require(condition=0 < position.liquidity and liquidity <= position.liquidity, message="not enough")

    low = pool.use_tick(position.lower)
    high = pool.use_tick(position.upper)
    position.collect(pool.fees_between(lower=low, upper=high))
    position.liquidity -= liquidity
    if low < pool.below <= high:
        pool.liquidity -= liquidity
    pool.ticks[low].positions -= u128(liquidity)
    pool.ticks[low].net -= i128(liquidity)
    pool.ticks[high].positions -= u128(liquidity)
    pool.ticks[high].net += i128(liquidity)
    pool.drop_unused(high)  # first, as it moves nothing before it
    pool.drop_unused(low)

    paid = amounts(pool=pool, lower=position.lower, upper=position.upper, liquidity=liquidity, is_paid_in=False)
    require(condition=paid.a >= least_a and paid.b >= least_b, message="the price has changed")
    paid.a += position.owed_a
    paid.b += position.owed_b
    position.owed_a = 0
    position.owed_b = 0
    transfer_tokens(source=vault_a, target=user_a, authority=pool, amount=paid.a)
    transfer_tokens(source=vault_b, target=user_b, authority=pool, amount=paid.b)
    return paid


@instruction
def swap(
    user: Signer, pool: Mut[Pool], vault_in: Mut[TokenAccount], vault_out: Mut[TokenAccount],
    source: Mut[TokenAccount], target: Mut[TokenAccount], amount: u64, at_least: u64,
) -> u64:
    is_up = vault_in.key == pool.vault_b  # b comes in, so a gets more expensive
    if is_up:
        require(condition=vault_out.key == pool.vault_a, message="wrong vaults")
    else:
        require(condition=vault_in.key == pool.vault_a and vault_out.key == pool.vault_b, message="wrong vaults")

    left = amount
    received: u64 = 0
    while left > 0:
        # Up to the next tick, the liquidity stays the same.
        require(condition=pool.below < len(pool.ticks) if is_up else pool.below > 0, message="not enough liquidity")
        next_tick = pool.below if is_up else pool.below - 1
        end = root_price_of(pool.ticks[next_tick].index)
        start = pool.root_price
        liquidity = pool.liquidity
        needed = (amount_b(liquidity=liquidity, low=start, high=end, is_paid_in=True) if is_up
                  else amount_a(liquidity=liquidity, low=end, high=start, is_paid_in=True))
        after_fee = mul_div(a=left, b=u64(1_000_000 - pool.fee), divisor=1_000_000)
        fee: u64 = 0
        if u128(after_fee) >= needed:
            paid = u64(needed)
            fee = min(mul_div_up(a=paid, b=u64(pool.fee), divisor=u64(1_000_000 - pool.fee)), left - paid)
            left -= paid + fee
            pool.root_price = end
        else:
            fee = left - after_fee
            left = 0
            if is_up:
                pool.root_price = start + mul_div(a=u128(after_fee), b=ONE, divisor=u128(liquidity))
            else:
                virtual = u128(liquidity) * ONE
                pool.root_price = max(mul_div_up(a=virtual, b=1, divisor=virtual // start + u128(after_fee)), end)
        reached = pool.root_price
        given = (amount_a(liquidity=liquidity, low=start, high=reached, is_paid_in=False) if is_up
                 else amount_b(liquidity=liquidity, low=reached, high=start, is_paid_in=False))
        received += u64(given)
        if liquidity > 0:
            growth = mul_div(a=u128(fee), b=ONE, divisor=u128(liquidity))
            if is_up:
                pool.fees_b = wrapping_add(a=pool.fees_b, b=growth)
            else:
                pool.fees_a = wrapping_add(a=pool.fees_a, b=growth)
        if reached == end:
            pool.cross(position=next_tick, is_up=is_up)

    require(condition=received > 0 and received >= at_least, message="the price has changed")
    transfer_tokens(source=source, target=vault_in, authority=user, amount=amount)
    transfer_tokens(source=vault_out, target=target, authority=pool, amount=received)
    return received
