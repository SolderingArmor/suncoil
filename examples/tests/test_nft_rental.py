"""Tests for nft_rental.py: who may use the NFT, and who gets the money."""

import random
from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol, token_address

HOUR = 3600
PRICE = sol(0.1)


@dataclass
class Sword:
    chain: LocalChain
    program: Program
    owner: Keypair
    nft: Address
    rental: Address

    @property
    def user(self) -> object:
        user = self.program.user_of(rental=self.rental).returned
        self.chain.advance(slots=1)
        return user

    def rent(self, renter: Keypair, hours: int, price: int = PRICE) -> None:
        self.program.rent(renter=renter, rental=self.rental, owner=self.owner.address, hours=hours, price=price)
        self.chain.advance(slots=1)

    def give_back(self, renter: Keypair) -> None:
        self.program.give_back(renter=renter, rental=self.rental, owner=self.owner.address)
        self.chain.advance(slots=1)

    def take_back(self, owner: Keypair | None = None) -> None:
        self.program.take_back(owner=owner or self.owner, rental=self.rental, nft=self.nft,
                               safe=token_address(owner=self.rental, mint=self.nft),
                               target=token_address(owner=owner or self.owner, mint=self.nft))


@pytest.fixture
def sword(chain: LocalChain) -> Sword:
    chain.set_time(1_800_000_000)
    program = chain.load(Path(__file__).parents[1] / "nft_rental.py")
    owner = chain.wallet()
    nft = chain.create_mint(authority=owner, decimals=0)
    chain.mint_tokens(mint=nft, owner=owner, authority=owner, amount=1)
    rental = program.Rental.address(nft=nft)
    program.offer(owner=owner, nft=nft, source=token_address(owner=owner, mint=nft),
                  safe=token_address(owner=rental, mint=nft), price=PRICE, max_hours=48)
    return Sword(chain=chain, program=program, owner=owner, nft=nft, rental=rental)


def test_rent(sword: Sword) -> None:
    alice, bob = sword.chain.wallet(), sword.chain.wallet()
    assert sword.user == sword.owner.address
    sword.rent(renter=alice, hours=3)
    assert sword.user == alice.address
    with pytest.raises(expected_exception=TransactionFailed, match="not free now"):
        sword.rent(renter=bob, hours=1)
    with pytest.raises(expected_exception=TransactionFailed, match="it is rented"):
        sword.take_back()
    with pytest.raises(expected_exception=TransactionFailed, match="it is rented"):
        sword.program.collect(rental=sword.rental, owner=sword.owner.address)
    sword.chain.advance(seconds=3 * HOUR)
    assert sword.user == sword.owner.address
    before = sword.chain.balance(sword.owner)
    sword.rent(renter=bob, hours=1)
    assert sword.chain.balance(sword.owner) == before + 3 * PRICE and sword.user == bob.address


def test_give_back_early(sword: Sword) -> None:
    alice = sword.chain.wallet()
    sword.rent(renter=alice, hours=5)
    with pytest.raises(expected_exception=TransactionFailed, match="not your rental"):
        sword.give_back(sword.chain.wallet())
    sword.chain.advance(seconds=HOUR + 1)  # three full hours are left
    renter, owner = sword.chain.balance(alice), sword.chain.balance(sword.owner)
    sword.give_back(alice)
    assert renter + 3 * PRICE - sword.chain.balance(alice) in range(10_000)
    assert sword.chain.balance(sword.owner) == owner + 2 * PRICE
    with pytest.raises(expected_exception=TransactionFailed, match="not your rental"):
        sword.give_back(alice)


def test_refused(sword: Sword) -> None:
    alice = sword.chain.wallet()
    for hours in (0, 49):
        with pytest.raises(expected_exception=TransactionFailed, match="not so long"):
            sword.rent(renter=alice, hours=hours)
    sword.program.change(owner=sword.owner, rental=sword.rental, price=2 * PRICE, is_offered=True)
    with pytest.raises(expected_exception=TransactionFailed, match="the price has changed"):
        sword.rent(renter=alice, hours=1)
    with pytest.raises(expected_exception=TransactionFailed, match="not yours"):
        sword.program.change(owner=alice, rental=sword.rental, price=0, is_offered=True)
    sword.program.change(owner=sword.owner, rental=sword.rental, price=PRICE, is_offered=False)
    with pytest.raises(expected_exception=TransactionFailed, match="not free now"):
        sword.rent(renter=alice, hours=1)
    sword.chain.create_token_account(payer=alice, owner=alice, mint=sword.nft)
    with pytest.raises(expected_exception=TransactionFailed, match="not yours"):
        sword.take_back(alice)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong owner"):
        sword.program.collect(rental=sword.rental, owner=alice.address)
    sword.take_back()
    assert sword.chain.token_balance(mint=sword.nft, owner=sword.owner) == 1

    coin = sword.chain.create_mint(authority=alice, decimals=0)
    sword.chain.mint_tokens(mint=coin, owner=alice, authority=alice, amount=2)
    with pytest.raises(expected_exception=TransactionFailed, match="not an NFT"):
        sword.program.offer(owner=alice, nft=coin, source=token_address(owner=alice, mint=coin), price=1, max_hours=1,
                            safe=token_address(owner=sword.program.Rental.address(nft=coin), mint=coin))


def test_the_longest_time(sword: Sword) -> None:
    alice = sword.chain.wallet()
    nft = sword.chain.create_mint(authority=alice, decimals=0)
    source = sword.chain.mint_tokens(mint=nft, owner=alice, authority=alice, amount=1)
    rental: Address = sword.program.Rental.address(nft=nft)

    def offer(max_hours: int) -> None:
        sword.program.offer(owner=alice, nft=nft, source=source, safe=token_address(owner=rental, mint=nft),
                            price=PRICE, max_hours=max_hours)

    for max_hours in (0, 365 * 24 + 1):
        with pytest.raises(expected_exception=TransactionFailed, match="from an hour to a year"):
            offer(max_hours)
    offer(365 * 24)


def test_random_rentals(sword: Sword) -> None:
    """The owner gets exactly the hours that were used."""
    rng = random.Random(2)
    people = [sword.chain.wallet() for _ in range(3)]
    start, used, fees = sword.chain.balance(sword.owner), 0, 0
    renter, hours, begin = None, 0, 0
    for _ in range(80):
        sword.chain.advance(seconds=rng.randrange(6 * HOUR))
        person, now = rng.choice(people), sword.chain.time
        is_rented = renter is not None and now < begin + hours * HOUR
        assert sword.user == (renter if is_rented and renter else sword.owner).address
        if rng.random() < 0.5:
            if is_rented:
                with pytest.raises(expected_exception=TransactionFailed, match="not free now"):
                    sword.rent(renter=person, hours=1)
                continue
            used += hours
            hours, renter, begin = rng.randrange(start=1, stop=12), person, now
            sword.rent(renter=person, hours=hours)
        elif is_rented and person is renter:
            sword.give_back(person)
            used += hours - (begin + hours * HOUR - now) // HOUR
            renter, hours = None, 0
        assert sword.chain.balance(sword.owner) == start + used * PRICE - fees
