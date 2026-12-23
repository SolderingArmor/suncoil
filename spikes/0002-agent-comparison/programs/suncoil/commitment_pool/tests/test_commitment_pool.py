"""Tests for commitment_pool.py, compared with exact fractions."""

import random
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from suncoil.addresses import TOKEN_2022_PROGRAM
from suncoil.client import (
    AccountInfo, Address, Keypair, LocalChain, Program, TransactionFailed, token_address, transfer,
)

START = 1_800_000_000
END = START + 1000
MAX_U64 = 2**64 - 1


@dataclass
class World:
    chain: LocalChain
    program: Program
    creator: Keypair
    mint: Address
    pool: Address

    @property
    def vault(self) -> Address:
        return token_address(owner=self.pool, mint=self.mint)

    def person(self, amount: int = 10**9) -> Keypair:
        person = self.chain.wallet()
        self.chain.mint_tokens(mint=self.mint, owner=person, authority=self.creator, amount=amount)
        return person

    def accounts(self, person: Keypair, **changed: Any) -> dict[str, Any]:
        accounts: dict[str, Any] = {
            "owner": person,
            "pool": self.pool,
            "member": self.member(person),
            "owner_tokens": token_address(owner=person, mint=self.mint),
            "vault": self.vault,
        }
        return accounts | changed

    def member(self, person: Keypair) -> Address:
        address: Address = self.program.Member.address(pool=self.pool, owner=person)
        return address

    def tokens(self, person: Keypair) -> int:
        return self.chain.token_balance(mint=self.mint, owner=person)

    def join(self, person: Keypair, amount: int, **changed: Any) -> None:
        self.program.join(**self.accounts(person, **changed), amount=amount)

    def leave(self, person: Keypair, **changed: Any) -> int:
        """What was paid."""
        before = self.tokens(person)
        self.program.leave(**self.accounts(person, **changed))
        return self.tokens(person) - before

    def finish(self, person: Keypair, **changed: Any) -> int:
        """What was paid."""
        before = self.tokens(person)
        self.program.finish(**self.accounts(person, **changed))
        return self.tokens(person) - before

    def create(self, id: int, mint: Address | None = None, end_time: int = END, **changed: Any) -> Address:
        mint = mint or self.mint
        pool: Address = self.program.Pool.address(creator=self.creator, id=id)
        accounts: dict[str, Any] = {"vault": token_address(owner=pool, mint=mint)} | changed
        self.program.create_pool(creator=self.creator, mint=mint, pool=pool, id=id, end_time=end_time, **accounts)
        return pool


@pytest.fixture
def world(chain: LocalChain) -> World:
    chain.set_time(START)
    program = chain.load(Path(__file__).parents[1] / "commitment_pool.py")
    creator = chain.wallet()
    mint = chain.create_mint(creator)
    world = World(chain=chain, program=program, creator=creator, mint=mint,
                  pool=program.Pool.address(creator=creator, id=7))
    world.create(id=7)
    return world


def test_create(world: World) -> None:
    pool = world.program.Pool.get(creator=world.creator, id=7)
    assert (pool.creator, pool.id, pool.mint) == (world.creator.address, 7, world.mint)
    assert (pool.end_time, pool.total) == (END, 0)
    vault = world.chain.token_account(world.vault)
    assert (vault.owner, vault.mint) == (world.pool, world.mint)
    with pytest.raises(TransactionFailed):
        world.create(id=7)


def test_create_misuse(world: World) -> None:
    for end_time in (START, START - 1, -(2**63)):
        with pytest.raises(TransactionFailed, match="must be in the future"):
            world.create(id=8, end_time=end_time)
    new_mint = world.chain.create_mint(world.creator, token_program=TOKEN_2022_PROGRAM)
    pool = world.program.Pool.address(creator=world.creator, id=8)
    vault = token_address(owner=pool, mint=new_mint, token_program=TOKEN_2022_PROGRAM)
    with pytest.raises(TransactionFailed, match="only tokens of the SPL Token program"):
        world.create(id=8, mint=new_mint, vault=vault)
    for wrong in (world.vault, token_address(owner=world.creator, mint=world.mint), Keypair().address):
        with pytest.raises(TransactionFailed):
            world.create(id=8, vault=wrong)
    world.create(id=8, end_time=START + 1)


def test_nobody_can_block_new_accounts(world: World) -> None:
    """Somebody creates the vault, and sends SOL to the addresses, before."""
    mallory, alice = world.chain.wallet(), world.person()
    pool = world.program.Pool.address(creator=world.creator, id=8)
    member = world.program.Member.address(pool=pool, owner=alice)
    world.chain.create_token_account(payer=mallory, owner=pool, mint=world.mint)
    world.chain.transfer(source=mallory, target=pool, lamports=1_000_000)
    world.chain.transfer(source=mallory, target=member, lamports=10_000_000)
    world.pool = world.create(id=8)
    world.join(person=alice, amount=5)
    assert world.leave(alice) == 5


def test_penalty_is_shared_in_proportion(world: World) -> None:
    alice, bob, carol, late = (world.person() for _ in range(4))
    world.join(person=alice, amount=1000)
    world.join(person=bob, amount=3000)
    world.join(person=carol, amount=2001)
    assert world.program.Pool.get(creator=world.creator, id=7).total == 6001
    assert world.leave(carol) == 1800  # 200.1 rounded up
    assert world.program.Pool.get(creator=world.creator, id=7).total == 4000
    world.join(person=late, amount=4000)
    world.chain.set_time(END)
    assert world.finish(late) == 4000
    assert 1048 <= world.finish(alice) <= 1050
    assert 3148 <= world.finish(bob) <= 3150
    assert world.program.Pool.get(creator=world.creator, id=7).total == 0


def test_joining_again_keeps_what_was_earned(world: World) -> None:
    alice, bob, carol = (world.person() for _ in range(3))
    world.join(person=alice, amount=1000)
    world.join(person=bob, amount=1000)
    assert world.leave(bob) == 900
    world.join(person=alice, amount=9000)
    member = world.program.Member.at(world.member(alice))
    assert (member.pool, member.owner, member.amount) == (world.pool, alice.address, 10_000)
    world.join(person=carol, amount=10_000)
    assert world.leave(carol) == 9000
    # The only one left: no penalty, and everything earned.
    assert 11_100 - 4 <= world.leave(alice) <= 11_100


def test_the_one_who_leaves_gets_earlier_penalties_but_not_the_own(world: World) -> None:
    alice, bob, carol = (world.person() for _ in range(3))
    for person in (alice, bob, carol):
        world.join(person=person, amount=1000)
    assert world.leave(alice) == 900
    assert 948 <= world.leave(bob) <= 950
    assert 1148 <= world.leave(carol) <= 1150


def test_leaving_and_coming_back(world: World) -> None:
    alice, bob = world.person(), world.person()
    world.join(person=alice, amount=1000)
    world.join(person=bob, amount=1000)
    world.leave(alice)
    world.join(person=alice, amount=1000)
    assert world.program.Member.at(world.member(alice)).earned == 0
    # Leaving, coming back and leaving in one transaction gains nothing.
    before = world.tokens(alice)
    accounts = world.accounts(alice)
    program = world.program
    world.chain.send(program.leave.instruction(**accounts), program.join.instruction(**accounts, amount=1000),
                     program.leave.instruction(**accounts))
    assert world.tokens(alice) == before + 1000 - 100 - 100
    assert not program.Member.exists(pool=world.pool, owner=alice)


def test_closing_pays_the_owner(world: World) -> None:
    alice, bob = world.person(), world.person()
    before = world.chain.balance(alice)
    world.join(person=alice, amount=10)
    world.join(person=bob, amount=10)
    assert world.chain.balance(alice) < before
    world.leave(alice)
    assert world.chain.balance(alice) == before
    world.chain.set_time(END)
    world.finish(bob)
    assert world.chain.balance(bob) == before
    assert world.chain.account(world.member(alice)) is None
    assert world.chain.account(world.member(bob)) is None
    with pytest.raises(TransactionFailed):
        world.finish(bob)


def test_a_closed_member_cannot_be_kept_alive(world: World) -> None:
    alice, bob = world.person(), world.person()
    world.join(person=alice, amount=1000)
    world.join(person=bob, amount=1000)
    program, accounts = world.program, world.accounts(alice)
    refill = transfer(source=alice, target=world.member(alice), lamports=10_000_000).with_keypairs([alice])
    with pytest.raises(TransactionFailed):
        world.chain.send(program.leave.instruction(**accounts), refill, program.leave.instruction(**accounts))


def test_times(world: World) -> None:
    alice, bob = world.person(), world.person()
    world.join(person=alice, amount=10)
    world.chain.set_time(END - 1)
    with pytest.raises(TransactionFailed, match="has not ended"):
        world.finish(alice)
    world.join(person=bob, amount=10)
    world.chain.set_time(END)
    with pytest.raises(TransactionFailed, match="the pool has ended"):
        world.join(person=bob, amount=10)
    with pytest.raises(TransactionFailed, match="use finish"):
        world.leave(alice)
    assert world.finish(alice) == 10


def test_smallest_amounts(world: World) -> None:
    alice, bob = world.person(), world.person()
    with pytest.raises(TransactionFailed, match="deposit something"):
        world.join(person=alice, amount=0)
    world.join(person=alice, amount=1)
    world.join(person=bob, amount=1)
    assert world.leave(alice) == 0  # the penalty is rounded up
    assert world.leave(bob) == 2


def test_any_token_account_of_the_owner(world: World) -> None:
    """Not only the associated one."""
    alice = world.person()
    other = Keypair().address
    info = world.chain.account(token_address(owner=alice, mint=world.mint))
    assert info is not None
    world.chain.set_account(address=other, account=info)
    world.join(person=alice, amount=100, owner_tokens=other)
    world.leave(alice, owner_tokens=other)
    assert world.chain.token_account(other).amount == 10**9


@pytest.mark.parametrize("name", ["leave", "finish"])
def test_thieves(world: World, name: str) -> None:
    alice, mallory = world.person(), world.person()
    world.join(person=alice, amount=1000)
    world.join(person=mallory, amount=10)
    first_pool = world.pool
    world.pool = world.create(id=8)
    other_pool, other_vault, other_member = world.pool, world.vault, world.member(mallory)
    world.join(person=mallory, amount=500)
    world.pool = first_pool
    if name == "finish":
        world.chain.set_time(END)
    pay = getattr(world, name)
    with pytest.raises(TransactionFailed, match="not your membership"):
        pay(mallory, member=world.member(alice))
    with pytest.raises(TransactionFailed, match="belongs to another pool"):
        pay(mallory, member=other_member)
    with pytest.raises(TransactionFailed, match="belongs to another pool"):
        pay(mallory, pool=other_pool, vault=other_vault)
    with pytest.raises(TransactionFailed, match="not the token account of the pool"):
        pay(mallory, vault=other_vault)
    with pytest.raises(TransactionFailed, match="not your token account"):
        pay(alice, owner_tokens=token_address(owner=mallory, mint=world.mint))
    with pytest.raises(TransactionFailed, match="not your token account"):
        pay(alice, owner_tokens=world.vault)
    with pytest.raises(TransactionFailed, match="must sign"):
        accounts = world.accounts(alice, owner=alice.address)
        call = getattr(world.program, name).instruction(**accounts)
        unsigned = [type(meta)(address=meta.address, signer=False, writable=meta.writable) for meta in call.accounts]
        world.chain.send(type(call)(program=call.program, accounts=unsigned, data=call.data, keypairs=()))


def test_forged_accounts(world: World) -> None:
    alice, mallory = world.person(), world.person()
    world.join(person=alice, amount=1000)
    fake = Keypair().address
    data = world.program.Member.encode(pool=world.pool, owner=mallory.address, amount=1000, earned=0,
                                       settled_per_token=0, bump=255)
    for owner in (mallory.address, world.program.address):
        world.chain.set_account(address=fake,
                                account=AccountInfo(lamports=10**9, owner=owner, data=data, executable=False))
        with pytest.raises(TransactionFailed):
            world.leave(mallory, member=fake)


def test_join_misuse(world: World) -> None:
    alice, mallory = world.person(), world.person()
    worthless = world.chain.create_mint(mallory)
    bad = world.chain.mint_tokens(mint=worthless, owner=mallory, authority=mallory, amount=100)
    with pytest.raises(TransactionFailed, match="wrong token"):
        world.join(person=mallory, amount=100, owner_tokens=bad)
    with pytest.raises(TransactionFailed, match="not the token account of the pool"):
        world.join(person=mallory, amount=100, vault=token_address(owner=alice, mint=world.mint))
    with pytest.raises(TransactionFailed, match="not your token account"):
        world.join(person=mallory, amount=100, owner_tokens=token_address(owner=alice, mint=world.mint))
    with pytest.raises(TransactionFailed, match="not your token account"):
        world.join(person=mallory, amount=100, owner_tokens=world.vault)
    with pytest.raises(TransactionFailed):
        world.join(person=mallory, amount=100, member=world.member(alice))
    with pytest.raises(TransactionFailed):
        world.join(person=mallory, amount=10**9 + 1)


def test_gifts_to_the_vault_change_nothing(world: World) -> None:
    alice, bob = world.person(), world.person()
    world.join(person=alice, amount=1000)
    world.chain.mint_tokens(mint=world.mint, owner=world.pool, authority=world.creator, amount=5000)
    world.join(person=bob, amount=1000)
    assert world.leave(bob) == 900
    assert 1098 <= world.leave(alice) <= 1100


def test_huge_deposits_next_to_a_tiny_one_do_not_block(world: World) -> None:
    """``earned_per_token`` wraps around several times."""
    tiny = world.person(1)
    whale = world.person(MAX_U64 - 1)
    world.join(person=tiny, amount=1)
    earned = 0
    for _ in range(40):
        amount = world.tokens(whale)
        world.join(person=whale, amount=amount)
        penalty = -(-amount // 10)
        assert world.leave(whale) == amount - penalty
        earned += penalty
    assert earned > 0.9 * MAX_U64
    world.join(person=whale, amount=world.tokens(whale))
    world.chain.set_time(END)
    assert world.finish(tiny) == 1 + earned
    world.finish(whale)
    assert world.chain.token_account(world.vault).amount == 0


def test_the_sum_wraps_around(world: World) -> None:
    """The tiny member takes the tokens back into the game again and again."""
    whale = world.person(MAX_U64)
    helper = world.chain.wallet()
    world.chain.create_token_account(payer=helper, owner=helper, mint=world.mint)
    wrapped, last = 0, 0
    for _ in range(30):
        world.chain.transfer_tokens(mint=world.mint, source=whale, target=helper, amount=1)
        world.join(person=helper, amount=1)
        amount = world.tokens(whale)
        world.join(person=whale, amount=amount)
        assert world.leave(whale) == amount - -(-amount // 10)
        assert world.leave(helper) == 1 + -(-amount // 10)
        world.chain.transfer_tokens(mint=world.mint, source=helper, target=whale, amount=world.tokens(helper))
        current = world.program.Pool.get(creator=world.creator, id=7).earned_per_token
        wrapped += current < last
        last = current
    assert wrapped >= 2
    assert world.tokens(whale) == MAX_U64


@pytest.mark.parametrize("seed", range(6))
def test_random_use_like_exact_fractions(world: World, seed: int) -> None:
    rng = random.Random(seed)
    largest = rng.choice([3, 1000, 10**17])
    people = [world.person(10**18) for _ in range(5)]
    deposits = [0] * 5
    earned = [Fraction()] * 5
    penalties = [0] * 5

    def check(i: int, paid: int, penalty: int) -> None:
        exact = deposits[i] - penalty + earned[i]
        assert exact - 2 * penalties[i] <= paid <= exact
        deposits[i], earned[i], penalties[i] = 0, Fraction(), 0

    for _ in range(120):
        i = rng.randrange(5)
        if rng.random() < 0.6 or deposits[i] == 0:
            amount = rng.randint(1, largest)
            world.join(person=people[i], amount=amount)
            deposits[i] += amount
        else:
            others = sum(deposits) - deposits[i]
            penalty = -(-deposits[i] // 10) if others else 0
            check(i=i, paid=world.leave(people[i]), penalty=penalty)
            for k in range(5):
                if deposits[k]:
                    earned[k] += Fraction(penalty * deposits[k], others)
                    penalties[k] += 1
        assert world.program.Pool.get(creator=world.creator, id=7).total == sum(deposits)
    world.chain.set_time(END)
    for i in range(5):
        if deposits[i]:
            check(i=i, paid=world.finish(people[i]), penalty=0)
