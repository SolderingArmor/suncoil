"""Tests for order_book.py: compared with a simple book in Python."""

import random
from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, token_address

LOT = 100


class Exchange:
    """A market with some traders who have money in it."""

    def __init__(self, chain: LocalChain, traders: int = 3) -> None:
        self.chain = chain
        self.program: Program = chain.load(Path(__file__).parents[1] / "order_book.py")
        self.admin = chain.wallet()
        self.base, self.quote = chain.create_mint(self.admin), chain.create_mint(self.admin)
        self.market = self.program.Market.address(admin=self.admin, base=self.base, quote=self.quote)
        self.program.create_market(admin=self.admin, market=self.market, base=self.base, quote=self.quote,
                                   base_vault=token_address(owner=self.market, mint=self.base),
                                   quote_vault=token_address(owner=self.market, mint=self.quote), lot=LOT)
        self.traders = [self.trader() for _ in range(traders)]

    def trader(self, base: int = 10**6, quote: int = 10**6) -> Keypair:
        trader = self.chain.wallet()
        self.program.add_seat(admin=self.admin, market=self.market, trader=trader.address)
        for mint, amount in ((self.base, base), (self.quote, quote)):
            source = self.chain.mint_tokens(mint=mint, owner=trader, authority=self.admin, amount=amount)
            self.program.deposit(trader=trader, market=self.market, vault=token_address(owner=self.market, mint=mint),
                                 source=source, amount=amount)
        return trader

    def place(self, trader: Keypair, side: str, price: int, lots: int) -> int | None:
        returned = self.program.place(trader=trader, market=self.market, side=side, price=price, lots=lots).returned
        assert returned is None or isinstance(returned, int)
        return returned

    def cancel(self, trader: Keypair, side: str, order: int) -> None:
        self.program.cancel(trader=trader, market=self.market, side=side, order_id=order)

    def book(self, side: str) -> list[tuple[int, int, int]]:
        market = self.program.Market.at(self.market)
        orders = market.buys if side == "BUY" else market.sells
        return [(order.id, order.price, order.lots) for order in orders]

    def money(self) -> list[tuple[int, int]]:
        return [(seat.base, seat.quote) for seat in self.program.Market.at(self.market).seats]


@dataclass
class Order:
    id: int
    seat: int
    is_buy: bool
    price: int
    lots: int


class Model:
    """The same rules, as short as possible, without any limits."""

    def __init__(self, seats: int) -> None:
        self.base, self.quote = [10**6] * seats, [10**6] * seats
        self.orders: list[Order] = []
        self.next_id = 0

    def side(self, is_buy: bool) -> list[Order]:
        return sorted((o for o in self.orders if o.is_buy == is_buy), key=lambda o: (-o.price if is_buy else o.price, o.id))

    def can_place(self, seat: int, is_buy: bool, price: int, lots: int) -> bool:
        return self.quote[seat] >= price * lots if is_buy else self.base[seat] >= lots * LOT

    def place(self, seat: int, is_buy: bool, price: int, lots: int) -> None:
        for other in self.side(not is_buy):
            if lots == 0 or (other.price > price if is_buy else other.price < price):
                break
            traded = min(lots, other.lots)
            lots -= traded
            other.lots -= traded
            buyer, seller = (seat, other.seat) if is_buy else (other.seat, seat)
            self.base[buyer] += traded * LOT
            self.quote[seller] += traded * other.price
            if is_buy:
                self.quote[seat] -= traded * other.price
            else:
                self.base[seat] -= traded * LOT
        self.orders = [o for o in self.orders if o.lots]
        if lots:
            self.next_id += 1
            self.orders.append(Order(id=self.next_id, seat=seat, is_buy=is_buy, price=price, lots=lots))
            if is_buy:
                self.quote[seat] -= lots * price
            else:
                self.base[seat] -= lots * LOT

    def cancel(self, order: Order) -> None:
        self.orders.remove(order)
        if order.is_buy:
            self.quote[order.seat] += order.lots * order.price
        else:
            self.base[order.seat] += order.lots * LOT


@pytest.fixture
def exchange(chain: LocalChain) -> Exchange:
    return Exchange(chain)


@pytest.mark.parametrize(argnames="seed", argvalues=range(4))
def test_like_the_model(exchange: Exchange, seed: int) -> None:
    rng = random.Random(seed)
    model = Model(3)
    for _ in range(120):
        exchange.chain.advance(slots=1)
        if model.orders and rng.random() < 0.25:
            order = rng.choice(model.orders)
            exchange.cancel(trader=exchange.traders[order.seat], side="BUY" if order.is_buy else "SELL", order=order.id)
            model.cancel(order)
        else:
            seat, is_buy = rng.randrange(3), rng.random() < 0.5
            price, lots = rng.randrange(start=90, stop=111), rng.randrange(start=1, stop=200)
            if not model.can_place(seat=seat, is_buy=is_buy, price=price, lots=lots):
                with pytest.raises(expected_exception=TransactionFailed, match="not enough"):
                    exchange.place(trader=exchange.traders[seat], side="BUY" if is_buy else "SELL", price=price,
                                   lots=lots)
                continue
            exchange.place(trader=exchange.traders[seat], side="BUY" if is_buy else "SELL", price=price, lots=lots)
            model.place(seat=seat, is_buy=is_buy, price=price, lots=lots)
        assert exchange.book("BUY") == [(o.id, o.price, o.lots) for o in model.side(is_buy=True)]
        assert exchange.book("SELL") == [(o.id, o.price, o.lots) for o in model.side(is_buy=False)]
        assert exchange.money() == list(zip(model.base, model.quote))


def test_everybody_can_leave(exchange: Exchange) -> None:
    """After all trades, the vaults hold exactly what the seats say."""
    alice, bob, _ = exchange.traders
    exchange.place(trader=alice, side="SELL", price=100, lots=50)
    exchange.place(trader=bob, side="BUY", price=105, lots=30)  # pays 100, the price of the order that waited
    waiting = exchange.book("SELL")[0][0]
    exchange.cancel(trader=alice, side="SELL", order=waiting)
    for trader, (base, quote) in zip(exchange.traders, exchange.money()):
        for mint, amount in ((exchange.base, base), (exchange.quote, quote)):
            exchange.program.withdraw(trader=trader, market=exchange.market,
                                      vault=token_address(owner=exchange.market, mint=mint),
                                      target=token_address(owner=trader, mint=mint), amount=amount)
    assert exchange.chain.token_balance(mint=exchange.base, owner=bob) == 10**6 + 30 * LOT
    assert exchange.chain.token_balance(mint=exchange.quote, owner=bob) == 10**6 - 30 * 100
    assert exchange.chain.token_balance(mint=exchange.base, owner=exchange.market) == 0
    assert exchange.chain.token_balance(mint=exchange.quote, owner=exchange.market) == 0


def test_a_full_book_drops_the_worst_order(exchange: Exchange) -> None:
    alice, bob, _ = exchange.traders
    for i in range(64):
        exchange.chain.advance(slots=1)
        exchange.place(trader=alice, side="BUY", price=100 + i % 8, lots=1)
    before = exchange.money()[0][1]
    with pytest.raises(expected_exception=TransactionFailed, match="full of better orders"):
        exchange.place(trader=bob, side="BUY", price=100, lots=1)
    exchange.place(trader=bob, side="BUY", price=101, lots=1)
    book = exchange.book("BUY")
    assert len(book) == 64 and sum(price == 100 for _, price, _ in book) == 7
    assert exchange.money()[0][1] == before + 100  # Alice has the money of the dropped order
    receipt = exchange.program.place(trader=bob, market=exchange.market, side="SELL", price=1, lots=60)
    assert len(receipt.events) == 60
    assert receipt.units < 600_000


def test_wrong_people(exchange: Exchange) -> None:
    alice, bob, _ = exchange.traders
    mallory = exchange.chain.wallet()
    order = exchange.place(trader=alice, side="SELL", price=100, lots=1)
    assert order is not None
    with pytest.raises(expected_exception=TransactionFailed, match="not your order"):
        exchange.cancel(trader=bob, side="SELL", order=order)
    with pytest.raises(expected_exception=TransactionFailed, match="no such order"):
        exchange.cancel(trader=alice, side="BUY", order=order)
    with pytest.raises(expected_exception=TransactionFailed, match="no seat"):
        exchange.place(trader=mallory, side="BUY", price=100, lots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="only the admin"):
        exchange.program.add_seat(admin=mallory, market=exchange.market, trader=mallory.address)
    with pytest.raises(expected_exception=TransactionFailed, match="not enough"):
        exchange.program.withdraw(trader=alice, market=exchange.market,
                                  vault=token_address(owner=exchange.market, mint=exchange.base),
                                  target=token_address(owner=alice, mint=exchange.base), amount=10**6)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong vault"):
        exchange.program.deposit(trader=alice, market=exchange.market,
                                 vault=token_address(owner=bob, mint=exchange.base),
                                 source=token_address(owner=alice, mint=exchange.base), amount=0)


def test_a_full_book_drops_the_most_expensive_sell_order(exchange: Exchange) -> None:
    alice, bob, _ = exchange.traders
    for i in range(64):
        exchange.chain.advance(slots=1)
        exchange.place(trader=alice, side="SELL", price=100 + i % 8, lots=1)
    before = exchange.money()[0][0]
    with pytest.raises(expected_exception=TransactionFailed, match="full of better orders"):
        exchange.place(trader=bob, side="SELL", price=107, lots=1)
    exchange.place(trader=bob, side="SELL", price=106, lots=1)
    book = exchange.book("SELL")
    assert len(book) == 64 and sum(price == 107 for _, price, _ in book) == 7
    assert exchange.money()[0][0] == before + LOT  # Alice has the tokens of the dropped order


def test_wrong_markets(exchange: Exchange) -> None:
    def create(quote: Address, lot: int) -> None:
        market = exchange.program.Market.address(admin=admin, base=exchange.base, quote=quote)
        exchange.program.create_market(admin=admin, base=exchange.base, quote=quote, lot=lot,
                                       base_vault=token_address(owner=market, mint=exchange.base),
                                       quote_vault=token_address(owner=market, mint=quote))

    admin = exchange.chain.wallet()
    with pytest.raises(expected_exception=TransactionFailed, match="two different tokens"):
        create(quote=exchange.base, lot=LOT)
    with pytest.raises(expected_exception=TransactionFailed, match="a lot cannot be empty"):
        create(quote=exchange.quote, lot=0)
    create(quote=exchange.quote, lot=1)


def test_one_seat_for_each_trader(exchange: Exchange) -> None:
    for trader in exchange.traders:
        with pytest.raises(expected_exception=TransactionFailed, match="has a seat already"):
            exchange.program.add_seat(admin=exchange.admin, market=exchange.market, trader=trader.address)


def test_nobody_spends_more_than_they_have(exchange: Exchange) -> None:
    alice, bob, carol = exchange.traders
    for price, lots in ((0, 1), (1, 0)):
        for side in ("BUY", "SELL"):
            with pytest.raises(expected_exception=TransactionFailed, match="empty order"):
                exchange.place(trader=alice, side=side, price=price, lots=lots)

    # Everybody has 1,000,000 of each token: 10,000 lots, or their price.
    for trader, side, price in ((alice, "BUY", 100), (bob, "SELL", 101)):
        with pytest.raises(expected_exception=TransactionFailed, match="not enough"):
            exchange.place(trader=trader, side=side, price=price, lots=10_001)
        exchange.place(trader=trader, side=side, price=price, lots=10_000)

    accounts = {"market": exchange.market, "vault": token_address(owner=exchange.market, mint=exchange.quote),
                "target": token_address(owner=carol, mint=exchange.quote)}
    with pytest.raises(expected_exception=TransactionFailed, match="not enough"):  # Alice's money is in the vault too
        exchange.program.withdraw(trader=carol, amount=10**6 + 1, **accounts)
    exchange.program.withdraw(trader=carol, amount=10**6, **accounts)
