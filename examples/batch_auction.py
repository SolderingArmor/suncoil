"""An exchange where being fast is worth nothing: orders are collected for a
while, and then all trade at the same price, the one at which most is traded."""

from enum import Enum
from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, close_account,
    close_token_account, create_token_account, i64, instruction, mul_div, mul_div_up, now, require, struct,
    transfer_tokens, u64,
)

UNIT: u64 = 1_000_000  # prices are for so many units of the traded token
MAX_ORDERS: u64 = 32
MAX_AMOUNT: u64 = 2 ** 58  # so that all orders together never overflow, which would block everybody


class Side(Enum):
    BUY = 0
    SELL = 1


@struct
class Order:
    owner: Address
    side: Side
    amount: u64
    limit: u64  # the worst price for the owner
    filled: u64 = 0
    is_settled: bool = False

    def accepts(self, price: u64) -> bool:
        return self.limit >= price if self.side == Side.BUY else self.limit <= price


@account
class Batch:
    creator: Address
    id: u64
    token: Address
    money: Address  # the mint that prices are in
    token_safe: Address
    money_safe: Address
    ends_at: i64
    smallest: u64  # order, so that nobody fills the batch with tiny ones
    is_matched: bool
    price: u64
    traded: u64
    orders: Annotated[list[Order], Max(MAX_ORDERS)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("batch", self.creator, self.id)

    def volume(self, side: Side, price: u64) -> u64:
        """How much would be bought or sold at this price."""
        return sum(order.amount for order in self.orders if order.side == side and order.accepts(price))

    def best_price(self) -> tuple[u64, u64]:
        """The price with the largest trade, and its size. If several are as
        good, the one with less left over on both sides."""
        best: tuple[u64, u64, u64] = (0, 0, 0)
        for price in sorted({order.limit for order in self.orders}):
            bought, sold = self.volume(side=Side.BUY, price=price), self.volume(side=Side.SELL, price=price)
            left_over = max(bought, sold) - min(bought, sold)
            option = (min(bought, sold), 2 ** 64 - 1 - left_over, price)
            best = max(best, option)
        return best[2], best[0]

    def fill(self, side: Side) -> None:
        """Better prices first, then earlier orders."""
        numbers = [i for i, order in enumerate(self.orders) if order.side == side and order.accepts(self.price)]
        numbers.sort(key=lambda i: self.orders[i].limit, reverse=side == Side.BUY)
        left = self.traded
        for i in numbers:
            filled = min(left, self.orders[i].amount)
            self.orders[i].filled = filled
            left -= filled


@instruction
def create(
    creator: Payer, batch: Init[Batch], token: Mint, money: Mint, token_safe: Mut[AnyAccount],
    money_safe: Mut[AnyAccount], id: u64, ends_at: i64, smallest: u64,
) -> None:
    require(condition=ends_at > now(), message="already over")
    require(condition=token.key != money.key, message="two different tokens")
    create_token_account(payer=creator, account=token_safe, owner=batch, mint=token)
    create_token_account(payer=creator, account=money_safe, owner=batch, mint=money)
    batch.creator = creator.key
    batch.id = id
    batch.token = token.key
    batch.money = money.key
    batch.token_safe = token_safe.key
    batch.money_safe = money_safe.key
    batch.ends_at = ends_at
    batch.smallest = smallest


@instruction
def order(
    owner: Signer, batch: Mut[Batch], source: Mut[TokenAccount], safe: Mut[TokenAccount], side: Side, amount: u64,
    limit: u64,
) -> u64:
    """Pays the tokens, or the money at the highest price. Returns the number
    of the order."""
    require(condition=now() < batch.ends_at, message="too late")
    require(condition=0 < amount <= MAX_AMOUNT and limit > 0, message="an amount and a price are needed")
    require(condition=amount >= batch.smallest, message="too small")
    require(condition=safe.key == (batch.money_safe if side == Side.BUY else batch.token_safe), message="wrong safe")
    batch.orders.append(Order(owner=owner.key, side=side, amount=amount, limit=limit))
    transfer_tokens(source=source, target=safe, authority=owner,
                    amount=mul_div_up(a=amount, b=limit, divisor=UNIT) if side == Side.BUY else amount)
    return len(batch.orders) - 1


@instruction
def match_orders(batch: Mut[Batch]) -> u64:
    """Finds the price, and returns it. Anybody may call it, once."""
    require(condition=now() >= batch.ends_at and not batch.is_matched, message="not now")
    batch.price, batch.traded = batch.best_price()
    batch.is_matched = True
    batch.fill(Side.BUY)
    batch.fill(Side.SELL)
    return batch.price


@instruction
def settle(
    batch: Mut[Batch], token_safe: Mut[TokenAccount], money_safe: Mut[TokenAccount], tokens_to: Mut[TokenAccount],
    money_to: Mut[TokenAccount], number: u64,
) -> None:
    """Pays what was traded, and returns the rest. Anybody may call it."""
    require(condition=batch.is_matched, message="match the orders first")
    require(condition=token_safe.key == batch.token_safe and money_safe.key == batch.money_safe, message="wrong safes")
    order = batch.orders[number]
    require(condition=not order.is_settled, message="settled already")
    require(condition=tokens_to.owner == order.owner and money_to.owner == order.owner,
            message="not the owner's accounts")
    batch.orders[number].is_settled = True

    if order.side == Side.BUY:
        # Rounded up for buyers and down for sellers, so there is always enough.
        tokens = order.filled
        money = mul_div_up(a=order.amount, b=order.limit, divisor=UNIT) - mul_div_up(
            a=order.filled, b=batch.price, divisor=UNIT)
    else:
        tokens = order.amount - order.filled
        money = mul_div(a=order.filled, b=batch.price, divisor=UNIT)
    transfer_tokens(source=token_safe, target=tokens_to, authority=batch, amount=tokens)
    transfer_tokens(source=money_safe, target=money_to, authority=batch, amount=money)


@instruction
def close(
    creator: Mut[Signer], batch: Mut[Batch], token_safe: Mut[TokenAccount], money_safe: Mut[TokenAccount],
    tokens_to: Mut[TokenAccount], money_to: Mut[TokenAccount],
) -> None:
    """The creator gets the rent, and the last units that rounding left."""
    require(condition=batch.creator == creator.key, message="not your batch")
    require(condition=token_safe.key == batch.token_safe and money_safe.key == batch.money_safe, message="wrong safes")
    require(condition=now() >= batch.ends_at and all(order.is_settled for order in batch.orders),
            message="settle all orders first")
    # Not empty if somebody sent tokens here, who could else block this.
    if token_safe.amount > 0:
        transfer_tokens(source=token_safe, target=tokens_to, authority=batch, amount=token_safe.amount)
    if money_safe.amount > 0:
        transfer_tokens(source=money_safe, target=money_to, authority=batch, amount=money_safe.amount)
    close_token_account(account=token_safe, target=creator, authority=batch)
    close_token_account(account=money_safe, target=creator, authority=batch)
    close_account(account=batch, target=creator)
