"""An exchange with a limit order book. Everything is in one account, so an
order is matched at once. Traders have a seat, which holds their money."""

from enum import Enum
from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, create_token_account, emit,
    event, instruction, require, struct, transfer_tokens, u32, u64,
)

MAX_ORDERS: u32 = 64  # on each side
MAX_SEATS: u32 = 64


class Side(Enum):
    BUY = 0
    SELL = 1


@struct
class Seat:
    trader: Address
    base: u64  # not in orders
    quote: u64


@struct
class Order:
    id: u64
    seat: u64
    price: u64  # quote units for one lot
    lots: u64


@account
class Market:
    admin: Address
    base: Address
    quote: Address
    base_vault: Address
    quote_vault: Address
    lot: u64  # base units in one lot
    next_id: u64
    seats: Annotated[list[Seat], Max(MAX_SEATS)]
    buys: Annotated[list[Order], Max(MAX_ORDERS)]  # highest price first
    sells: Annotated[list[Order], Max(MAX_ORDERS)]  # lowest price first

    def seeds(self) -> tuple[Seed, ...]:
        return ("market", self.admin, self.base, self.quote)

    def seat_of(self, trader: Address) -> u64:
        for i, seat in enumerate(self.seats):
            if seat.trader == trader:
                return i
        raise LookupError("no seat in this market")

    def match_buy(self, seat: u64, price: u64, lots: u64) -> u64:
        """Trades with the cheapest sellers. Returns the lots that are left."""
        left = lots
        while left > 0 and len(self.sells) > 0 and self.sells[0].price <= price:
            order = self.sells[0]
            traded = min(left, order.lots)
            left -= traded
            self.seats[seat].base += traded * self.lot
            self.seats[seat].quote -= traded * order.price
            self.seats[order.seat].quote += traded * order.price
            emit(Fill(order=order.id, price=order.price, lots=traded))
            if traded == order.lots:
                self.sells.pop(0)
            else:
                self.sells[0].lots -= traded
        return left

    def match_sell(self, seat: u64, price: u64, lots: u64) -> u64:
        left = lots
        while left > 0 and len(self.buys) > 0 and self.buys[0].price >= price:
            order = self.buys[0]
            traded = min(left, order.lots)
            left -= traded
            self.seats[seat].base -= traded * self.lot
            self.seats[seat].quote += traded * order.price
            self.seats[order.seat].base += traded * self.lot
            emit(Fill(order=order.id, price=order.price, lots=traded))
            if traded == order.lots:
                self.buys.pop(0)
            else:
                self.buys[0].lots -= traded
        return left

    def add_buy(self, order: Order) -> None:
        """Behind all orders with the same price or a better one. A full book
        drops its worst order."""
        if len(self.buys) == u64(MAX_ORDERS):
            require(condition=self.buys[-1].price < order.price, message="the book is full of better orders")
            self.give_back(order=self.buys.pop(), side=Side.BUY)
        self.seats[order.seat].quote -= order.lots * order.price
        position: u64 = 0
        while position < len(self.buys) and self.buys[position].price >= order.price:
            position += 1
        self.buys.insert(position, order)

    def add_sell(self, order: Order) -> None:
        if len(self.sells) == u64(MAX_ORDERS):
            require(condition=self.sells[-1].price > order.price, message="the book is full of better orders")
            self.give_back(order=self.sells.pop(), side=Side.SELL)
        self.seats[order.seat].base -= order.lots * self.lot
        position: u64 = 0
        while position < len(self.sells) and self.sells[position].price <= order.price:
            position += 1
        self.sells.insert(position, order)

    def give_back(self, order: Order, side: Side) -> None:
        """Money of an order that is gone returns to its seat."""
        if side == Side.BUY:
            self.seats[order.seat].quote += order.lots * order.price
        else:
            self.seats[order.seat].base += order.lots * self.lot


@event
class Fill:
    order: u64
    price: u64
    lots: u64


@instruction
def create_market(
    admin: Payer, market: Init[Market], base: Mint, quote: Mint, base_vault: Mut[AnyAccount],
    quote_vault: Mut[AnyAccount], lot: u64,
) -> None:
    require(condition=base.key != quote.key, message="a market needs two different tokens")
    require(condition=lot > 0, message="a lot cannot be empty")
    market.admin = admin.key
    market.base = base.key
    market.quote = quote.key
    market.base_vault = base_vault.key
    market.quote_vault = quote_vault.key
    market.lot = lot
    create_token_account(payer=admin, account=base_vault, owner=market, mint=base)
    create_token_account(payer=admin, account=quote_vault, owner=market, mint=quote)


@instruction
def add_seat(admin: Signer, market: Mut[Market], trader: Address) -> None:
    """The admin decides who trades, or one person could take all seats."""
    require(condition=market.admin == admin.key, message="only the admin")
    for seat in market.seats:
        require(condition=seat.trader != trader, message="has a seat already")
    market.seats.append(Seat(trader=trader, base=0, quote=0))


@instruction
def deposit(trader: Signer, market: Mut[Market], vault: Mut[TokenAccount], source: Mut[TokenAccount], amount: u64) -> None:
    seat = market.seat_of(trader.key)
    if vault.key == market.base_vault:
        market.seats[seat].base += amount
    else:
        require(condition=vault.key == market.quote_vault, message="wrong vault")
        market.seats[seat].quote += amount
    transfer_tokens(source=source, target=vault, authority=trader, amount=amount)


@instruction
def withdraw(trader: Signer, market: Mut[Market], vault: Mut[TokenAccount], target: Mut[TokenAccount], amount: u64) -> None:
    seat = market.seat_of(trader.key)
    if vault.key == market.base_vault:
        require(condition=market.seats[seat].base >= amount, message="not enough")
        market.seats[seat].base -= amount
    else:
        require(condition=vault.key == market.quote_vault, message="wrong vault")
        require(condition=market.seats[seat].quote >= amount, message="not enough")
        market.seats[seat].quote -= amount
    transfer_tokens(source=vault, target=target, authority=market, amount=amount)


@instruction
def place(trader: Signer, market: Mut[Market], side: Side, price: u64, lots: u64) -> u64 | None:
    """Trades what fits; the rest waits in the book. Returns its number."""
    require(condition=price > 0 and lots > 0, message="empty order")
    seat = market.seat_of(trader.key)
    if side == Side.BUY:
        require(condition=market.seats[seat].quote >= price * lots, message="not enough")
    else:
        require(condition=market.seats[seat].base >= lots * market.lot, message="not enough")
    left = (market.match_buy(seat=seat, price=price, lots=lots) if side == Side.BUY
            else market.match_sell(seat=seat, price=price, lots=lots))
    if left == 0:
        return None
    market.next_id += 1
    order = Order(id=market.next_id, seat=seat, price=price, lots=left)
    if side == Side.BUY:
        market.add_buy(order)
    else:
        market.add_sell(order)
    return market.next_id


@instruction
def cancel(trader: Signer, market: Mut[Market], side: Side, order_id: u64) -> None:
    seat = market.seat_of(trader.key)
    orders = market.buys if side == Side.BUY else market.sells
    for i, order in enumerate(orders):
        if order.id == order_id:
            require(condition=order.seat == seat, message="not your order")
            market.give_back(order=order, side=side)
            if side == Side.BUY:
                del market.buys[i]
            else:
                del market.sells[i]
            return
    raise LookupError("no such order")
