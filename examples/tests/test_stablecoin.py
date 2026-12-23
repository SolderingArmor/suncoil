"""Tests for stablecoin.py. The prices come from oracle.py; one gold is worth
2 dollars at first, and a coin is worth one."""

import random
from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, Record, TransactionFailed, token_address

ORACLE = "7wzPJoUZCdZbCNkgxFrvfHJuzL8pRGFCMGiqEsnjJAJT"
ONE = 10**9
COIN = 10**6
YEAR = 365 * 24 * 3600


@dataclass
class Bank:
    chain: LocalChain
    program: Program
    oracle: Program
    admin: Keypair
    gold: Address
    coin: Address
    feed: Address
    bank: Address
    safe: Address

    def person(self, gold: int) -> Keypair:
        """Somebody with this much gold in a vault, and as much outside."""
        person = self.chain.wallet()
        source = self.chain.mint_tokens(mint=self.gold, owner=person, authority=self.admin, amount=2 * gold * COIN)
        self.chain.create_token_account(payer=person, owner=person, mint=self.coin)
        self.program.lock(owner=person, bank=self.bank, safe=self.safe, source=source, amount=gold * COIN)
        return person

    def set_price(self, dollars: float) -> None:
        self.oracle.report(reporter=self.admin, feed=self.feed, price=round(dollars * ONE))
        self.chain.advance(slots=1)

    def vault(self, person: Keypair) -> Address:
        address: Address = self.program.Vault.address(bank=self.bank, owner=person)
        return address

    def state(self, person: Keypair) -> Record:
        state: Record = self.program.Vault.at(self.vault(person))
        return state

    def coins(self, person: Keypair) -> int:
        return self.chain.token_balance(mint=self.coin, owner=person)

    def mint(self, person: Keypair, amount: int, **changes: object) -> None:
        accounts = {"vault": self.vault(person), "coin": self.coin,
                    "target": token_address(owner=person, mint=self.coin),
                    "feed": self.feed, **changes}
        self.program.mint(owner=person, bank=self.bank, amount=amount, **accounts)
        self.chain.advance(slots=1)

    def unlock(self, person: Keypair, amount: int, **changes: Address) -> None:
        accounts = {"vault": self.vault(person), "safe": self.safe,
                    "target": token_address(owner=person, mint=self.gold),
                    "feed": self.feed, **changes}
        self.program.unlock(owner=person, bank=self.bank, amount=amount, **accounts)
        self.chain.advance(slots=1)

    def repay(self, payer: Keypair, vault: Keypair, at_most: int) -> int:
        returned = self.program.repay(payer=payer, bank=self.bank, vault=self.vault(vault), coin=self.coin,
                                      source=token_address(owner=payer, mint=self.coin), at_most=at_most).returned
        self.chain.advance(slots=1)
        assert isinstance(returned, int)
        return returned

    def liquidate(self, person: Keypair, vault: Keypair, at_most: int, at_least: int = 0) -> int:
        returned = self.program.liquidate(
            liquidator=person, bank=self.bank, vault=self.vault(vault), coin=self.coin, safe=self.safe,
            source=token_address(owner=person, mint=self.coin), target=token_address(owner=person, mint=self.gold),
            feed=self.feed,
            at_most=at_most, at_least=at_least).returned
        self.chain.advance(slots=1)
        assert isinstance(returned, int)
        return returned

    def collect_fees(self) -> int:
        returned = self.program.collect_fees(bank=self.bank, coin=self.coin,
                                             target=token_address(owner=self.admin, mint=self.coin)).returned
        self.chain.advance(slots=1)
        assert isinstance(returned, int)
        return returned


def open_bank(chain: LocalChain, fee: int = 0) -> Bank:
    chain.set_time(1_800_000_000)
    folder = Path(__file__).parents[1]
    oracle, program = chain.load(program=folder / "oracle.py", address=ORACLE), chain.load(folder / "stablecoin.py")
    admin, coin = chain.wallet(), Keypair()
    gold = chain.create_mint(authority=admin, decimals=6)
    oracle.create_feed(admin=admin, name="gold", max_age=10 * YEAR, needed=1)
    feed = oracle.Feed.address(admin=admin, name="gold")
    oracle.add_reporter(admin=admin, feed=feed, reporter=admin)
    address = program.Bank.address(admin=admin, locked_mint=gold)
    safe = token_address(owner=address, mint=gold)
    program.create_bank(admin=admin, locked_mint=gold, coin=coin, safe=safe, feed=feed, fee=fee)
    chain.create_token_account(payer=admin, owner=admin, mint=coin.address)
    bank = Bank(chain=chain, program=program, oracle=oracle, admin=admin, gold=gold, coin=coin.address, feed=feed,
                bank=address, safe=safe)
    bank.set_price(2)
    return bank


@pytest.fixture
def bank(chain: LocalChain) -> Bank:
    return open_bank(chain)


def test_mint_and_repay(bank: Bank) -> None:
    alice = bank.person(gold=300)  # worth 600
    with pytest.raises(expected_exception=TransactionFailed, match="lock more tokens"):
        bank.mint(person=alice, amount=400 * COIN + 1)
    with pytest.raises(expected_exception=TransactionFailed, match="the debt would be too small"):
        bank.mint(person=alice, amount=99 * COIN)
    bank.mint(person=alice, amount=400 * COIN)
    with pytest.raises(expected_exception=TransactionFailed, match="the debt needs these tokens"):
        bank.unlock(person=alice, amount=1)
    with pytest.raises(expected_exception=TransactionFailed, match="the rest would be too small"):
        bank.repay(payer=alice, vault=alice, at_most=350 * COIN)
    assert bank.repay(payer=alice, vault=alice, at_most=200 * COIN) == 200 * COIN
    bank.unlock(person=alice, amount=150 * COIN)
    assert bank.repay(payer=alice, vault=alice, at_most=10**15) == 200 * COIN
    bank.unlock(person=alice, amount=150 * COIN)
    assert (bank.coins(alice), bank.chain.token_balance(mint=bank.gold, owner=alice)) == (0, 600 * COIN)
    assert bank.program.Bank.at(bank.bank).parts == 0


def test_liquidation(bank: Bank) -> None:
    alice, bob = bank.person(gold=300), bank.person(gold=10_000)
    bank.mint(person=alice, amount=400 * COIN)
    bank.mint(person=bob, amount=1000 * COIN)
    bank.set_price(1.74)  # 522 for 400: 130.5 %
    with pytest.raises(expected_exception=TransactionFailed, match="this vault is safe"):
        bank.liquidate(person=bob, vault=alice, at_most=COIN)
    bank.set_price(1.6)  # 480 for 400: 120 %
    with pytest.raises(expected_exception=TransactionFailed, match="the price has changed"):
        bank.liquidate(person=bob, vault=alice, at_most=160 * COIN, at_least=111 * COIN)
    assert bank.liquidate(person=bob, vault=alice, at_most=160 * COIN, at_least=110 * COIN) == 110 * COIN
    assert bank.liquidate(person=bob, vault=alice, at_most=10**15) == 165 * COIN
    assert bank.state(alice).parts == 0
    bank.unlock(person=alice, amount=25 * COIN)  # the rest is still hers
    assert bank.coins(bob) == 600 * COIN


def test_a_crash_and_the_fees_that_pay_for_it(chain: LocalChain) -> None:
    bank = open_bank(chain=chain, fee=3)  # 9.46 % in a year
    alice, bob = bank.person(gold=300), bank.person(gold=100_000)
    bank.mint(person=alice, amount=400 * COIN)
    bank.mint(person=bob, amount=1000 * COIN)
    bank.set_price(1)  # 300 for 400
    assert bank.liquidate(person=bob, vault=alice, at_most=10**15) == 300 * COIN
    # Everything was repaid at a loss for Bob, so there is no bad debt. At
    # a price of 1 nobody would do that; they stop when the gold is gone:
    carol = bank.person(gold=1000)
    bank.mint(person=carol, amount=600 * COIN)
    bank.set_price(0.5)
    assert bank.liquidate(person=bob, vault=carol, at_most=454_545_455) == 1000 * COIN
    assert bank.state(carol).parts == 0
    missing = 600 * COIN - 454_545_455
    with pytest.raises(expected_exception=TransactionFailed, match="there are no fees yet"):
        bank.collect_fees()
    bank.chain.advance(seconds=YEAR, slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="there are no fees yet"):  # 95, and 145 are missing
        bank.collect_fees()
    bank.chain.advance(seconds=YEAR, slots=1)
    fees = bank.collect_fees()
    assert abs(fees + missing - 189_216_000) < 10  # two years for 1000 coins
    # Now there is a coin for every debt.
    chain.transfer_tokens(mint=bank.coin, source=bank.admin, target=bob.address, amount=fees)
    chain.transfer_tokens(mint=bank.coin, source=alice, target=bob.address, amount=400 * COIN)
    chain.transfer_tokens(mint=bank.coin, source=carol, target=bob.address, amount=600 * COIN)
    bank.repay(payer=bob, vault=bob, at_most=10**15)
    assert bank.state(bob).parts == 0 and bank.coins(bob) <= 1


def test_attacks(bank: Bank) -> None:
    alice, mallory = bank.person(gold=300), bank.person(gold=300)
    bank.mint(person=alice, amount=100 * COIN)
    with pytest.raises(expected_exception=TransactionFailed, match="not your vault"):
        bank.unlock(person=mallory, amount=1, vault=bank.vault(alice))
    with pytest.raises(expected_exception=TransactionFailed, match="not your vault"):
        bank.mint(person=mallory, amount=100 * COIN, vault=bank.vault(alice))
    # Their own feed says that gold is worth a million.
    bank.oracle.create_feed(admin=mallory, name="gold", max_age=YEAR, needed=1)
    feed = bank.oracle.Feed.address(admin=mallory, name="gold")
    bank.oracle.add_reporter(admin=mallory, feed=feed, reporter=mallory)
    bank.oracle.report(reporter=mallory, feed=feed, price=10**6 * ONE)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong price feed"):
        bank.mint(person=mallory, amount=10**6 * COIN, feed=feed)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong price feed"):
        bank.unlock(person=alice, amount=300 * COIN, feed=feed)
    # Their own bank, whose coin is worth nothing.
    program, coin = bank.program, Keypair()
    theirs = program.Bank.address(admin=mallory, locked_mint=bank.gold)
    program.create_bank(admin=mallory, locked_mint=bank.gold, coin=coin,
                        safe=token_address(owner=theirs, mint=bank.gold), feed=feed,
                        fee=0)
    with pytest.raises(expected_exception=TransactionFailed, match="vault of another bank"):
        program.repay(payer=mallory, bank=theirs, vault=bank.vault(alice), coin=coin.address,
                      source=token_address(owner=mallory, mint=bank.coin), at_most=1)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong coin"):
        program.repay(payer=mallory, bank=bank.bank, vault=bank.vault(alice), coin=coin.address,
                      source=token_address(owner=mallory, mint=bank.coin), at_most=1)
    with pytest.raises(expected_exception=TransactionFailed, match="not the admin's account"):
        program.collect_fees(bank=bank.bank, coin=bank.coin, target=token_address(owner=mallory, mint=bank.coin))


def test_old_prices_do_not_count(bank: Bank) -> None:
    alice = bank.person(gold=300)
    bank.chain.advance(seconds=11 * YEAR, slots=1)
    with pytest.raises(TransactionFailed):
        bank.mint(person=alice, amount=100 * COIN)


@pytest.mark.parametrize(argnames="seed", argvalues=range(4))
def test_random_days(chain: LocalChain, seed: int) -> None:
    """The bank always has the gold of all vaults, and nobody can get coins
    that are not covered."""
    rng = random.Random(seed)
    bank = open_bank(chain=chain, fee=3)
    people = [bank.person(gold=rng.randrange(start=200, stop=2000)) for _ in range(3)]
    price = 2.0
    for _ in range(50):
        person, other = rng.choice(people), rng.choice(people)
        amount = int(10 ** rng.uniform(a=5, b=9.5))
        before = bank.state(person)
        try:
            match rng.randrange(6):
                case 0:
                    price = max(0.3, price * rng.uniform(a=0.75, b=1.3))
                    bank.set_price(price)
                case 1 | 2:
                    bank.mint(person=person, amount=amount)
                case 3:
                    bank.repay(payer=person, vault=other, at_most=amount)
                case 4:
                    bank.unlock(person=person, amount=amount)
                case 5:
                    bank.liquidate(person=person, vault=other, at_most=amount)
        except TransactionFailed:
            assert bank.state(person) == before
        bank.chain.advance(seconds=rng.randrange(10**6), slots=1)
        states = [bank.state(p) for p in people]
        assert bank.chain.token_account(bank.safe).amount == sum(s.locked for s in states)
        assert bank.program.Bank.at(bank.bank).parts == sum(s.parts for s in states)
        assert bank.chain.mint(bank.coin).supply == sum(map(bank.coins, people))


def test_a_vault_belongs_to_its_bank(bank: Bank) -> None:
    alice, mallory = bank.person(100), bank.person(100)
    bank.mint(person=alice, amount=100 * COIN)
    coin = Keypair()
    own = bank.program.Bank.address(admin=mallory, locked_mint=bank.gold)
    safe = token_address(owner=own, mint=bank.gold)
    bank.program.create_bank(admin=mallory, locked_mint=bank.gold, coin=coin, safe=safe, feed=bank.feed, fee=0)
    source = bank.chain.create_token_account(payer=mallory, owner=mallory, mint=coin.address)
    with pytest.raises(expected_exception=TransactionFailed, match="vault of another bank"):
        bank.program.liquidate(
            liquidator=mallory, bank=own, vault=bank.vault(alice), coin=coin.address, safe=safe, source=source,
            target=token_address(owner=mallory, mint=bank.gold), feed=bank.feed, at_most=1, at_least=0)


def test_the_highest_fee(bank: Bank) -> None:
    admin = bank.chain.wallet()
    address = bank.program.Bank.address(admin=admin, locked_mint=bank.gold)

    def create(fee: int) -> None:
        bank.program.create_bank(admin=admin, locked_mint=bank.gold, coin=Keypair(), feed=bank.feed, fee=fee,
                                 safe=token_address(owner=address, mint=bank.gold))

    with pytest.raises(expected_exception=TransactionFailed, match="that would be more than 0.0001 % in a second"):
        create(fee=1000)
    create(fee=999)
