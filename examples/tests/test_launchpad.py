"""Tests for launchpad.py: honest trades, random trades, and attacks."""

import random
from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.addresses import TOKEN_2022_PROGRAM
from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol, token_address

FOR_SALE = 800_000_000_000_000
SUPPLY = 1_000_000_000_000_000


@dataclass
class Launch:
    """One coin, and short ways to trade it."""

    chain: LocalChain
    program: Program
    admin: Keypair
    fees: Address
    mint: Address
    curve: Address
    safe: Address

    def coins(self, owner: Keypair) -> Address:
        return token_address(owner=owner, mint=self.mint, token_program=TOKEN_2022_PROGRAM)

    def buy(self, trader: Keypair, amount: int, at_most: int = 2**63, **changes: Address) -> int:
        accounts = {"fees": self.fees, "curve": self.curve, "mint": self.mint, "safe": self.safe,
                    "coins": self.coins(trader), **changes}
        returned = self.program.buy(trader=trader, amount=amount, at_most=at_most, **accounts).returned
        assert isinstance(returned, int)
        return returned

    def sell(self, trader: Keypair, amount: int, at_least: int = 0, **changes: Address) -> int:
        accounts = {"fees": self.fees, "curve": self.curve, "mint": self.mint, "safe": self.safe,
                    "coins": self.coins(trader), **changes}
        returned = self.program.sell(trader=trader, amount=amount, at_least=at_least, **accounts).returned
        assert isinstance(returned, int)
        return returned


@pytest.fixture
def launch(chain: LocalChain) -> Launch:
    program = chain.load(Path(__file__).parents[1] / "launchpad.py")
    admin, fees = chain.wallet(), chain.wallet(sol(1)).address
    program.configure(admin=admin, fees_to=fees)
    return new_coin(chain=chain, program=program, admin=admin, fees=fees)


def new_coin(chain: LocalChain, program: Program, admin: Keypair, fees: Address) -> Launch:
    creator, mint = chain.wallet(), Keypair()
    curve = program.Curve.address(mint=mint)
    safe = token_address(owner=curve, mint=mint, token_program=TOKEN_2022_PROGRAM)
    program.launch(creator=creator, mint=mint, safe=safe, name="Sun Coin", symbol="SUN",
                   uri="https://example.com/sun.json")
    return Launch(chain=chain, program=program, admin=admin, fees=fees, mint=mint.address, curve=curve, safe=safe)


def test_coins_can_never_be_created_again(launch: Launch) -> None:
    info = launch.chain.mint(launch.mint)
    assert (info.supply, info.decimals, info.mint_authority, info.freeze_authority) == (SUPPLY, 6, None, None)
    account = launch.chain.account(launch.mint)
    assert account is not None and b"Sun Coin" in account.data


def test_price_rises_and_falls(launch: Launch) -> None:
    alice, bob = launch.chain.wallet(sol(1000)), launch.chain.wallet(sol(1000))
    first = launch.buy(trader=alice, amount=10**13)
    second = launch.buy(trader=bob, amount=10**13)
    assert 0 < first < second
    assert launch.sell(trader=alice, amount=10**13) > first * 97 // 100  # after Bob, and minus two fees
    assert launch.sell(trader=bob, amount=10**13) < second


def test_limits_on_the_price(launch: Launch) -> None:
    alice = launch.chain.wallet(sol(1000))
    price = launch.buy(trader=alice, amount=10**13)
    with pytest.raises(TransactionFailed, match="the price has changed"):
        launch.buy(trader=alice, amount=10**13, at_most=price)
    with pytest.raises(TransactionFailed, match="the price has changed"):
        launch.sell(trader=alice, amount=10**13, at_least=price)


def test_trades_of_nothing(launch: Launch) -> None:
    alice = launch.chain.wallet()
    with pytest.raises(TransactionFailed, match="nothing to buy"):
        launch.buy(trader=alice, amount=0)
    launch.buy(trader=alice, amount=1)
    with pytest.raises(TransactionFailed, match="nothing to sell"):
        launch.sell(trader=alice, amount=0)


def test_random_trades_never_lose_money(launch: Launch) -> None:
    """Whatever people do, the curve can pay everybody who sells."""
    rng = random.Random(1)
    chain, traders = launch.chain, [launch.chain.wallet(sol(10_000)) for _ in range(4)]
    rent = chain.balance(launch.curve)
    held = dict.fromkeys(range(4), 0)
    for _ in range(120):
        who = rng.randrange(4)
        amount = rng.choice([1, 2, 999, rng.randrange(start=1, stop=10**9), rng.randrange(start=1, stop=10**14)])
        if rng.random() < 0.5 or held[who] == 0:
            before = chain.token_balance(mint=launch.mint, owner=traders[who])
            if sum(held.values()) + amount >= FOR_SALE:
                continue
            launch.buy(trader=traders[who], amount=amount)
            held[who] += chain.token_balance(mint=launch.mint, owner=traders[who]) - before
        else:
            amount = min(amount, held[who])
            launch.sell(trader=traders[who], amount=amount)
            held[who] -= amount
        curve = launch.program.Curve.at(launch.curve)
        assert curve.sold == sum(held.values())
        assert curve.sol == chain.balance(launch.curve) - rent
        assert chain.token_balance(mint=launch.mint, owner=launch.curve) == SUPPLY - curve.sold
        assert (30 * 10**9 + curve.sol) * (1_073 * 10**12 - curve.sold) >= 30 * 10**9 * 1_073 * 10**12
    for who, amount in held.items():
        if amount:
            launch.sell(trader=traders[who], amount=amount)
    assert launch.program.Curve.at(launch.curve).sold == 0
    assert sum(chain.balance(trader) for trader in traders) < 4 * sol(10_000)  # some win, all together pay fees


def test_whole_life(launch: Launch) -> None:
    chain, whale = launch.chain, launch.chain.wallet(sol(1000))
    with pytest.raises(TransactionFailed, match="not all coins are sold"):
        launch.program.graduate(admin=launch.admin, curve=launch.curve, mint=launch.mint, safe=launch.safe,
                                coins=launch.coins(launch.admin))
    paid = launch.buy(trader=whale, amount=2**63)  # more than there are: gets the rest
    assert chain.token_balance(mint=launch.mint, owner=whale) == FOR_SALE
    assert sol(85) < paid < sol(90)
    for trade in (launch.buy, launch.sell):
        with pytest.raises(TransactionFailed, match="all coins are sold"):
            trade(whale, 1)
    accounts = {"curve": launch.curve, "mint": launch.mint, "safe": launch.safe}
    with pytest.raises(TransactionFailed, match="only the admin"):
        launch.program.graduate(admin=whale, coins=launch.coins(whale), **accounts)
    before = chain.balance(launch.admin)
    launch.program.graduate(admin=launch.admin, coins=launch.coins(launch.admin), **accounts)
    assert chain.balance(launch.admin) > before + sol(84)
    assert chain.token_balance(mint=launch.mint, owner=launch.admin) == SUPPLY - FOR_SALE
    with pytest.raises(TransactionFailed, match="done already"):
        launch.program.graduate(admin=launch.admin, coins=launch.coins(launch.admin), **accounts)


def test_wrong_accounts(launch: Launch) -> None:
    chain, mallory = launch.chain, launch.chain.wallet(sol(1000))
    other = new_coin(chain=chain, program=launch.program, admin=launch.admin, fees=launch.fees)
    launch.buy(trader=mallory, amount=10**13)
    other.buy(trader=mallory, amount=10**13)
    with pytest.raises(TransactionFailed, match="wrong account for fees"):
        launch.buy(trader=mallory, amount=1, fees=mallory.address)
    with pytest.raises(TransactionFailed, match="wrong coin"):  # pay with a worthless coin
        launch.sell(trader=mallory, amount=1, mint=other.mint, safe=other.safe, coins=other.coins(mallory))
    with pytest.raises(TransactionFailed, match="wrong coin"):  # coins would not get into the safe
        launch.sell(trader=mallory, amount=1, safe=launch.coins(mallory))
    with pytest.raises(TransactionFailed):  # sell the coins of somebody else
        victim = chain.wallet(sol(100))
        launch.buy(trader=victim, amount=10**12)
        launch.sell(trader=mallory, amount=1, coins=launch.coins(victim))


def test_only_one_admin(launch: Launch) -> None:
    mallory = launch.chain.wallet()
    with pytest.raises(TransactionFailed):
        launch.program.configure(admin=mallory, fees_to=mallory.address)


def test_the_receiver_of_fees_cannot_block_trades(launch: Launch) -> None:
    """Even if that wallet is a program now: people must be able to sell."""
    alice = launch.chain.wallet(sol(1000))
    launch.buy(trader=alice, amount=10**13)
    launch.chain.become_program(launch.fees)
    before = launch.chain.balance(launch.fees)
    launch.buy(trader=alice, amount=10**13)
    launch.sell(trader=alice, amount=2 * 10**13)
    assert launch.chain.balance(launch.fees) > before
