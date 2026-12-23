"""An exchange for three coins that should all be worth the same, such as
dollars. Near a balance, the price stays close to one; Newton's method finds
the amounts (the curve is known as StableSwap)."""

from copy import deepcopy
from typing import Annotated

from suncoil import (
    Address, AnyAccount, Exactly, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    burn_tokens, create_mint, create_token_account, instruction, mint_tokens, mul_div, mul_div_up, require,
    transfer_tokens, u8, u16, u64, u128,
)

COINS: u64 = 3
ROUNDS: u8 = 64  # Newton's method needs about ten, more if one coin is nearly gone
FINE: u128 = 1_000_000  # calculate with parts of a unit, so that rounding is worth nothing

Amounts = Annotated[list[u64], Exactly(3)]


@account
class Pool:
    id: u64
    creator: Address
    mints: Annotated[list[Address], Exactly(3)]
    safes: Annotated[list[Address], Exactly(3)]
    share: Address  # the mint of the shares
    strength: u64  # how strongly the pool holds the price at one ("A")
    fee: u16  # of 10,000
    amounts: Amounts
    shares: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("stable", self.creator, self.id)

    def value(self, amounts: Amounts) -> u128:
        """All coins together ("D"), in fine units: what they were worth in
        balance."""
        total = sum(u128(amount) for amount in amounts) * FINE
        if total == 0:
            return 0
        slope = u128(self.strength) * 27
        value = total
        for _ in range(ROUNDS):
            part = value
            for amount in amounts:
                part = mul_div(a=part, b=value, divisor=u128(amount) * FINE * 3)
            before = value
            value = mul_div(a=slope * total + part * 3, b=value, divisor=(slope - 1) * value + part * 4)
            if value + 1 >= before:  # it comes from above, and no longer falls
                return value
        raise ArithmeticError("no value found")

    def amount_for(self, coin: u64, amounts: Amounts) -> u64:
        """How much of ``coin`` belongs to the amounts of the others, of which
        there are more than now. Rounded up: the rest stays in the pool."""
        value = self.value(self.amounts)
        slope = u128(self.strength) * 27
        part = value
        rest: u128 = 0
        for i, amount in enumerate(amounts):
            if i != coin:
                part = mul_div(a=part, b=value, divisor=u128(amount) * FINE * 3)
                rest += u128(amount) * FINE
        offset = rest + value // slope
        result = u128(self.amounts[coin]) * FINE
        for _ in range(ROUNDS):
            before = result
            divisor = 2 * result + offset - value
            result = (mul_div(a=result, b=result, divisor=divisor)
                      + mul_div(a=part, b=value, divisor=divisor * slope * 3))
            if result + 1 >= before:
                return u64(result // FINE) + 1
        raise ArithmeticError("no amount found")


@instruction
def create_pool(
    creator: Payer, pool: Init[Pool], share: Mut[Signer], mint_a: Mint, mint_b: Mint, mint_c: Mint,
    safe_a: Mut[AnyAccount], safe_b: Mut[AnyAccount], safe_c: Mut[AnyAccount], id: u64, strength: u64, fee: u16,
) -> None:
    """``share`` is a new keypair."""
    require(condition=1 <= strength <= 10_000 and fee <= 100, message="a strength up to 10,000, and a fee up to 1 %")
    require(condition=len({mint_a.key, mint_b.key, mint_c.key}) == 3, message="three different coins")
    require(condition=mint_a.decimals == mint_b.decimals == mint_c.decimals, message="coins with the same decimals")
    pool.id = id
    pool.creator = creator.key
    pool.mints = [mint_a.key, mint_b.key, mint_c.key]
    pool.safes = [safe_a.key, safe_b.key, safe_c.key]
    pool.share = share.key
    pool.strength = strength
    pool.fee = fee
    create_mint(payer=creator, mint=share, authority=address_of(pool), decimals=mint_a.decimals)
    create_token_account(payer=creator, account=safe_a, owner=pool, mint=mint_a)
    create_token_account(payer=creator, account=safe_b, owner=pool, mint=mint_b)
    create_token_account(payer=creator, account=safe_c, owner=pool, mint=mint_c)


@instruction
def add(
    user: Signer, pool: Mut[Pool], share: Mut[Mint], shares_to: Mut[TokenAccount], amounts: Amounts, at_least: u64,
    accounts: list[Mut[TokenAccount]],
) -> u64:
    """``accounts`` are three accounts of the user, then the three safes.
    Returns the new shares."""
    require(condition=share.key == pool.share and len(accounts) == 6, message="wrong accounts")
    require(condition=pool.shares > 0 or min(amounts) > 0, message="begin with all three coins")
    before = pool.value(pool.amounts)
    ideal: Amounts = [old + new for old, new in zip(pool.amounts, amounts)]
    after = pool.value(ideal)
    require(condition=after > before, message="add something")

    shares: u64 = 0
    if pool.shares == 0:
        shares = u64(after // FINE)
    else:
        # Coins out of balance pay the fee of the swap that they save.
        kept = deepcopy(ideal)
        for i, old in enumerate(pool.amounts):
            fair = u64(mul_div(a=u128(old), b=after, divisor=before))
            kept[i] -= mul_div_up(a=abs_diff(a=fair, b=ideal[i]), b=u64(pool.fee) * 3, divisor=10_000 * 8)
        worth = pool.value(kept)
        require(condition=worth > before, message="too few shares")
        shares = u64(mul_div(a=u128(pool.shares), b=worth - before, divisor=before))
    require(condition=shares > 0 and shares >= at_least, message="too few shares")

    pool.amounts = ideal
    pool.shares += shares
    for i, amount in enumerate(amounts):
        source, safe = accounts[i], accounts[i + 3]
        require(condition=safe.key == pool.safes[i], message="wrong safe")
        transfer_tokens(source=source, target=safe, authority=user, amount=amount)
    mint_tokens(mint=share, target=shares_to, authority=pool, amount=shares)
    return shares


@instruction
def remove(
    user: Signer, pool: Mut[Pool], share: Mut[Mint], shares_from: Mut[TokenAccount], shares: u64, at_least: Amounts,
    accounts: list[Mut[TokenAccount]],
) -> None:
    """Gives shares back for a part of all three coins. ``accounts`` are three
    accounts of the user, then the three safes."""
    require(condition=share.key == pool.share and len(accounts) == 6, message="wrong accounts")
    burn_tokens(source=shares_from, mint=share, authority=user, amount=shares)
    for i, least in enumerate(at_least):
        amount = mul_div(a=pool.amounts[i], b=shares, divisor=pool.shares)
        require(condition=amount >= least, message="the pool has changed")
        target, safe = accounts[i], accounts[i + 3]
        require(condition=safe.key == pool.safes[i], message="wrong safe")
        pool.amounts[i] -= amount
        transfer_tokens(source=safe, target=target, authority=pool, amount=amount)
    pool.shares -= shares


@instruction
def swap(
    user: Signer, pool: Mut[Pool], source: Mut[TokenAccount], safe_in: Mut[TokenAccount],
    safe_out: Mut[TokenAccount], target: Mut[TokenAccount], amount: u64, at_least: u64,
) -> u64:
    """Returns what comes out."""
    require(condition=safe_in.key in pool.safes and safe_out.key in pool.safes, message="wrong safes")
    coin_in, coin_out = pool.safes.index(safe_in.key), pool.safes.index(safe_out.key)
    require(condition=coin_in != coin_out and amount > 0, message="swap two different coins")
    amounts = deepcopy(pool.amounts)
    amounts[coin_in] += amount
    received = pool.amounts[coin_out] - pool.amount_for(coin=coin_out, amounts=amounts)
    received -= mul_div_up(a=received, b=u64(pool.fee), divisor=10_000)
    require(condition=received > 0 and received >= at_least, message="the price has changed")
    pool.amounts[coin_in] += amount
    pool.amounts[coin_out] -= received
    transfer_tokens(source=source, target=safe_in, authority=user, amount=amount)
    transfer_tokens(source=safe_out, target=target, authority=pool, amount=received)
    return received


def abs_diff(a: u64, b: u64) -> u64:
    return max(a, b) - min(a, b)
