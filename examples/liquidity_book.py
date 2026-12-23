"""A pool whose tokens are in bins (also called DLMM). Each bin has one fixed
price, so a swap inside of it does not move the price at all. When a bin is
empty, the next one continues."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Exactly, Init, InitIfNeeded, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    create_token_account, i32, instruction, mul_div, mul_div_up, require, struct, transfer_tokens, u16, u64, u128,
)

BINS: u64 = 64  # in one account
BINS_SIGNED: i32 = 64
FARTHEST: i32 = 4000  # bins from the price 1
ONE: u128 = 1 << 64  # prices have 64 bits after the point
HIGHEST: u128 = (1 << 128) - 1


@account
class Pool:
    mint_x: Address
    mint_y: Address
    vault_x: Address
    vault_y: Address
    step: u16  # each bin costs so much more than the one before, in 1/10,000
    fee: u16  # of 10,000
    active: i32  # the bin with the current price. Above are only x, below only y.

    def seeds(self) -> tuple[Seed, ...]:
        return ("pool", self.mint_x, self.mint_y, self.step, self.fee)


@struct
class Bin:
    x: u64
    y: u64
    shares: u128


@account
class BinArray:
    """64 bins next to each other."""

    pool: Address
    index: i32
    bins: Annotated[list[Bin], Exactly(BINS)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("bins", self.pool, self.index)


@account
class Position:
    """The shares of one person in the bins of one array."""

    owner: Address
    pool: Address
    index: i32
    shares: Annotated[list[u128], Exactly(BINS)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("position", self.pool, self.owner, self.index)


def price_of(bin_id: i32, step: u16) -> u128:
    """``(1 + step / 10,000) ** bin_id``: the price of one x in y."""
    factor = ONE + ONE * u128(step) // 10_000
    price = ONE
    exponent = abs(bin_id)
    while exponent > 0:
        if exponent % 2 == 1:
            price = mul_div(a=price, b=factor, divisor=ONE)
        exponent //= 2
        if exponent > 0:
            factor = mul_div(a=factor, b=factor, divisor=ONE)
    return price if bin_id >= 0 else HIGHEST // price


@instruction
def create_pool(
    payer: Payer, pool: Init[Pool], mint_x: Mint, mint_y: Mint, vault_x: Mut[AnyAccount], vault_y: Mut[AnyAccount],
    step: u16, fee: u16, active: i32,
) -> None:
    require(condition=mint_x.key < mint_y.key, message="pass the mint with the smaller address first")
    require(condition=0 < step <= 100 and fee < 1000 and abs(active) <= FARTHEST, message="wrong settings")
    pool.mint_x = mint_x.key
    pool.mint_y = mint_y.key
    pool.vault_x = vault_x.key
    pool.vault_y = vault_y.key
    pool.step = step
    pool.fee = fee
    pool.active = active
    create_token_account(payer=payer, account=vault_x, owner=pool, mint=mint_x)
    create_token_account(payer=payer, account=vault_y, owner=pool, mint=mint_y)


@instruction
def create_bins(payer: Payer, pool: Pool, array: Init[BinArray], index: i32) -> None:
    array.pool = address_of(pool)
    array.index = index


@instruction
def add(
    owner: Payer, pool: Pool, array: Mut[BinArray], position: InitIfNeeded[Position], vault_x: Mut[TokenAccount],
    vault_y: Mut[TokenAccount], user_x: Mut[TokenAccount], user_y: Mut[TokenAccount], bin_id: i32, most_x: u64,
    most_y: u64,
) -> u128:
    """Adds to one bin. Returns the new shares."""
    require(condition=array.pool == address_of(pool) and bin_id // BINS_SIGNED == array.index, message="wrong bins")
    require(condition=vault_x.key == pool.vault_x and vault_y.key == pool.vault_y, message="wrong vaults")
    require(condition=abs(bin_id) <= FARTHEST, message="this price is too far away")
    require(condition=most_x == 0 or bin_id >= pool.active, message="below the price are only y")
    require(condition=most_y == 0 or bin_id <= pool.active, message="above the price are only x")

    i = u64(bin_id % BINS_SIGNED)
    current = array.bins[i]
    amount_x = most_x
    amount_y = most_y
    shares: u128 = 0
    if current.shares == 0:
        shares = mul_div(a=u128(most_x), b=price_of(bin_id=bin_id, step=pool.step), divisor=ONE) + u128(most_y)
    else:
        # In the ratio of the bin, or this would be a swap without a fee.
        shares = HIGHEST
        if current.x > 0:
            shares = mul_div(a=u128(most_x), b=current.shares, divisor=u128(current.x))
        if current.y > 0:
            shares = min(shares, mul_div(a=u128(most_y), b=current.shares, divisor=u128(current.y)))
        amount_x = u64(mul_div_up(a=shares, b=u128(current.x), divisor=current.shares))
        amount_y = u64(mul_div_up(a=shares, b=u128(current.y), divisor=current.shares))
    require(condition=shares > 0, message="too little")

    position.owner = owner.key
    position.pool = address_of(pool)
    position.index = array.index
    position.shares[i] += shares
    array.bins[i] = Bin(x=current.x + amount_x, y=current.y + amount_y, shares=current.shares + shares)
    transfer_tokens(source=user_x, target=vault_x, authority=owner, amount=amount_x)
    transfer_tokens(source=user_y, target=vault_y, authority=owner, amount=amount_y)
    return shares


@instruction
def remove(
    owner: Signer, pool: Pool, array: Mut[BinArray], position: Mut[Position], vault_x: Mut[TokenAccount],
    vault_y: Mut[TokenAccount], user_x: Mut[TokenAccount], user_y: Mut[TokenAccount], bin_id: i32, shares: u128,
) -> None:
    require(condition=array.pool == address_of(pool) and bin_id // BINS_SIGNED == array.index, message="wrong bins")
    require(condition=position.owner == owner.key and position.pool == address_of(pool), message="not your position")
    require(condition=position.index == array.index, message="position of other bins")
    require(condition=vault_x.key == pool.vault_x and vault_y.key == pool.vault_y, message="wrong vaults")
    require(condition=shares > 0, message="nothing to remove")

    i = u64(bin_id % BINS_SIGNED)
    current = array.bins[i]
    amount_x = u64(mul_div(a=shares, b=u128(current.x), divisor=current.shares))
    amount_y = u64(mul_div(a=shares, b=u128(current.y), divisor=current.shares))
    position.shares[i] -= shares
    array.bins[i] = Bin(x=current.x - amount_x, y=current.y - amount_y, shares=current.shares - shares)
    transfer_tokens(source=vault_x, target=user_x, authority=pool, amount=amount_x)
    transfer_tokens(source=vault_y, target=user_y, authority=pool, amount=amount_y)


@instruction
def swap(
    user: Signer, pool: Mut[Pool], vault_in: Mut[TokenAccount], vault_out: Mut[TokenAccount],
    source: Mut[TokenAccount], target: Mut[TokenAccount], arrays: list[Mut[BinArray]], amount: u64, at_least: u64,
) -> u64:
    """``arrays`` start with the active bin and go in the direction of the
    price: down if x comes in, up if y comes in."""
    is_x_in = vault_in.key == pool.vault_x
    if is_x_in:
        require(condition=vault_out.key == pool.vault_y, message="wrong vaults")
    else:
        require(condition=vault_in.key == pool.vault_y and vault_out.key == pool.vault_x, message="wrong vaults")

    left = amount
    received: u64 = 0
    for array in arrays:
        require(condition=array.pool == address_of(pool), message="bins of another pool")
        while left > 0 and pool.active // BINS_SIGNED == array.index:
            i = u64(pool.active % BINS_SIGNED)
            available = array.bins[i].y if is_x_in else array.bins[i].x
            if available == 0:
                pool.active += -1 if is_x_in else 1
                continue
            price = price_of(bin_id=pool.active, step=pool.step)
            # What empties the bin, rounded up: the pool never loses.
            most = (mul_div_up(a=u128(available), b=ONE, divisor=price) if is_x_in
                    else mul_div_up(a=u128(available), b=price, divisor=ONE))
            most_with_fee = mul_div_up(a=most, b=10_000, divisor=u128(10_000 - pool.fee))
            taken = u64(min(u128(left), most_with_fee))
            given = available
            if u128(taken) < most_with_fee:
                after_fee = mul_div(a=u128(taken), b=u128(10_000 - pool.fee), divisor=10_000)
                exact = (mul_div(a=after_fee, b=price, divisor=ONE) if is_x_in
                         else mul_div(a=after_fee, b=ONE, divisor=price))
                given = u64(min(exact, u128(available)))
            left -= taken
            received += given
            if is_x_in:
                array.bins[i].x += taken
                array.bins[i].y -= given
                if left > 0:
                    pool.active -= 1
            else:
                array.bins[i].y += taken
                array.bins[i].x -= given
                if left > 0:
                    pool.active += 1
    require(condition=left == 0, message="not enough in these bins")
    require(condition=received > 0 and received >= at_least, message="the price has changed")
    transfer_tokens(source=source, target=vault_in, authority=user, amount=amount)
    transfer_tokens(source=vault_out, target=target, authority=pool, amount=received)
    return received
