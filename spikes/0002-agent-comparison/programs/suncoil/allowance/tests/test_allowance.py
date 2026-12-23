"""Tests for allowance.py. Run them with ``suncoil test`` or ``pytest``."""

from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.addresses import TOKEN_2022_PROGRAM, TOKEN_PROGRAM
from suncoil.client import (
    AccountInfo, Address, Keypair, LocalChain, Program, Receipt, TransactionFailed, sol, token_address,
)

DAY = 86_400
MIDNIGHT = 20_000 * DAY
U64_MAX = 2**64 - 1


@dataclass
class World:
    """A treasury with 1000 tokens, and a spender who may spend 100 per day."""

    chain: LocalChain
    program: Program
    owner: Keypair
    bob: Keypair
    mallory: Keypair
    mint: Address
    treasury: Address
    vault: Address
    shop: Address
    owner_tokens: Address

    def permission(self, spender: Keypair) -> Address:
        """The address of the permission of ``spender``."""
        return self.program.Spender.address(treasury=self.treasury, spender=spender)

    def set_limit(self, limit: int, spender: Keypair | None = None) -> Receipt:
        """The owner sets a limit, by default the one of Bob."""
        person = spender or self.bob
        return self.program.set_spender(
            owner=self.owner, spender=person.address, treasury=self.treasury, permission=self.permission(person),
            daily_limit=limit,
        )

    def remove(self) -> Receipt:
        """The owner removes Bob."""
        return self.program.remove_spender(
            owner=self.owner, spender=self.bob.address, treasury=self.treasury, permission=self.permission(self.bob),
        )

    def spend(self, amount: int, **changes: object) -> Receipt:
        """Bob pays the shop; ``changes`` replace accounts."""
        accounts: dict[str, object] = {
            "spender": self.bob, "treasury": self.treasury, "permission": self.permission(self.bob),
            "vault": self.vault, "recipient_tokens": self.shop,
        }
        return self.program.spend(**{**accounts, **changes}, amount=amount)

    def withdraw(self, amount: int, **changes: object) -> Receipt:
        """The owner takes tokens; ``changes`` replace accounts."""
        accounts: dict[str, object] = {
            "owner": self.owner, "treasury": self.treasury, "vault": self.vault, "owner_tokens": self.owner_tokens,
        }
        return self.program.withdraw(**{**accounts, **changes}, amount=amount)

    def amount(self, address: Address) -> int:
        """The tokens in an account."""
        return self.chain.token_account(address).amount


@pytest.fixture
def program(chain: LocalChain) -> Program:
    """The program on a new chain."""
    return chain.load(Path(__file__).parents[1] / "allowance.py")


@pytest.fixture
def world(chain: LocalChain, program: Program) -> World:
    """The usual situation."""
    chain.set_time(MIDNIGHT)
    owner, bob, mallory, seller = chain.wallet(), chain.wallet(), chain.wallet(), chain.wallet()
    mint = chain.create_mint(owner)
    treasury = program.Treasury.address(owner=owner, id=7)
    vault = token_address(owner=treasury, mint=mint)
    program.create_treasury(owner=owner, mint=mint, treasury=treasury, vault=vault, id=7)
    chain.mint_tokens(mint=mint, owner=treasury, authority=owner, amount=1000)
    result = World(
        chain=chain, program=program, owner=owner, bob=bob, mallory=mallory, mint=mint, treasury=treasury, vault=vault,
        shop=chain.create_token_account(payer=seller, owner=seller, mint=mint),
        owner_tokens=chain.create_token_account(payer=owner, owner=owner, mint=mint),
    )
    result.set_limit(100)
    return result


def test_addresses_and_fields(world: World) -> None:
    program_address = world.program.address
    seeds = ("treasury", bytes(world.owner.address), (7).to_bytes(8, "little"))
    assert world.treasury == Address.derive(program_address, *seeds)
    permission = Address.derive(program_address, "spender", bytes(world.treasury), bytes(world.bob.address))
    treasury = world.program.Treasury.at(world.treasury)
    assert (treasury.owner, treasury.id, treasury.mint) == (world.owner.address, 7, world.mint)
    world.spend(30)
    record = world.program.Spender.at(permission)
    assert (record.treasury, record.spender) == (world.treasury, world.bob.address)
    assert (record.daily_limit, record.day, record.spent) == (100, 20_000, 30)
    vault = world.chain.token_account(world.vault)
    assert (vault.owner, vault.mint, vault.amount) == (world.treasury, world.mint, 970)


def test_limit_per_day(world: World) -> None:
    world.spend(60)
    world.spend(40)
    with pytest.raises(TransactionFailed, match="over the daily limit"):
        world.spend(1)
    world.chain.set_time(MIDNIGHT + DAY - 1)
    with pytest.raises(TransactionFailed, match="over the daily limit"):
        world.spend(1)
    world.chain.set_time(MIDNIGHT + DAY)
    with pytest.raises(TransactionFailed, match="over the daily limit"):
        world.spend(101)
    world.spend(100)
    # Unused days are not saved up.
    world.chain.set_time(MIDNIGHT + 9 * DAY)
    with pytest.raises(TransactionFailed, match="over the daily limit"):
        world.spend(101)
    assert (world.amount(world.shop), world.amount(world.vault)) == (200, 800)


def test_amounts_at_the_edges(world: World) -> None:
    with pytest.raises(TransactionFailed, match="pay more than 0"):
        world.spend(0)
    world.set_limit(U64_MAX)
    world.spend(1)
    with pytest.raises(TransactionFailed):
        world.spend(U64_MAX)
    with pytest.raises(TransactionFailed):
        world.spend(1000)  # one more than there is
    # The failed payments do not count.
    assert world.program.Spender.at(world.permission(world.bob)).spent == 1
    world.spend(999)


def test_a_new_limit_keeps_what_was_spent(world: World) -> None:
    world.spend(80)
    world.set_limit(50)
    with pytest.raises(TransactionFailed, match="over the daily limit"):
        world.spend(1)
    world.set_limit(90)
    with pytest.raises(TransactionFailed, match="over the daily limit"):
        world.spend(11)
    world.spend(10)
    world.set_limit(0)
    world.chain.advance(seconds=DAY)
    with pytest.raises(TransactionFailed, match="over the daily limit"):
        world.spend(1)


def test_spenders_are_independent(world: World) -> None:
    world.set_limit(limit=20, spender=world.mallory)
    world.spend(100)
    theirs = world.permission(world.mallory)
    world.spend(20, spender=world.mallory, permission=theirs)
    with pytest.raises(TransactionFailed, match="over the daily limit"):
        world.spend(1, spender=world.mallory, permission=theirs)
    with pytest.raises(TransactionFailed, match="permission of another spender"):
        world.spend(1, spender=world.mallory, permission=world.permission(world.bob))


def test_owner_can_be_a_spender(world: World) -> None:
    world.set_limit(limit=5, spender=world.owner)
    permission = world.permission(world.owner)
    world.spend(5, spender=world.owner, permission=permission)
    world.program.remove_spender(
        owner=world.owner, spender=world.owner.address, treasury=world.treasury, permission=permission,
    )
    assert world.chain.account(permission) is None


def test_remove(world: World) -> None:
    permission = world.permission(world.bob)
    rent = world.chain.balance(permission)
    before = world.chain.balance(world.owner)
    world.remove()
    assert world.chain.account(permission) is None
    assert world.chain.balance(world.owner) == before + rent
    with pytest.raises(TransactionFailed):
        world.spend(1)
    with pytest.raises(TransactionFailed):
        world.remove()
    world.set_limit(10)
    world.spend(10)


def test_only_the_owner_manages(world: World) -> None:
    accounts = {
        "owner": world.mallory, "spender": world.mallory.address, "treasury": world.treasury,
        "permission": world.permission(world.mallory),
    }
    with pytest.raises(TransactionFailed, match="not your treasury"):
        world.program.set_spender(**accounts, daily_limit=5)
    accounts.update(spender=world.bob.address, permission=world.permission(world.bob))
    with pytest.raises(TransactionFailed, match="not your treasury"):
        world.program.remove_spender(**accounts)
    their_tokens = world.chain.create_token_account(payer=world.mallory, owner=world.mallory, mint=world.mint)
    with pytest.raises(TransactionFailed, match="not your treasury"):
        world.withdraw(1, owner=world.mallory, owner_tokens=their_tokens)


def test_another_treasury_opens_nothing(world: World) -> None:
    """Mallory has a treasury of the same mint and a permission in it."""
    program, mallory = world.program, world.mallory
    treasury = program.Treasury.address(owner=mallory, id=7)
    vault = token_address(owner=treasury, mint=world.mint)
    program.create_treasury(owner=mallory, mint=world.mint, treasury=treasury, vault=vault, id=7)
    permission = program.Spender.address(treasury=treasury, spender=mallory)
    program.set_spender(
        owner=mallory, spender=mallory.address, treasury=treasury, permission=permission, daily_limit=U64_MAX,
    )
    with pytest.raises(TransactionFailed, match="permission for another treasury"):
        world.spend(1, spender=mallory, permission=permission)
    with pytest.raises(TransactionFailed, match="not the vault"):
        world.spend(1, spender=mallory, permission=permission, treasury=treasury)
    their_tokens = world.chain.create_token_account(payer=mallory, owner=mallory, mint=world.mint)
    with pytest.raises(TransactionFailed, match="not the vault"):
        world.withdraw(1, owner=mallory, treasury=treasury, owner_tokens=their_tokens)
    with pytest.raises(TransactionFailed, match="permission for another treasury"):
        program.remove_spender(
            owner=mallory, spender=world.bob.address, treasury=treasury, permission=world.permission(world.bob),
        )
    with pytest.raises(TransactionFailed, match="permission of another spender"):
        program.remove_spender(
            owner=world.owner, spender=mallory.address, treasury=world.treasury, permission=world.permission(world.bob),
        )


def test_signatures_are_needed(world: World) -> None:
    accounts = {"treasury": world.treasury, "vault": world.vault}
    calls = [
        world.program.spend.instruction(
            spender=world.bob.address, permission=world.permission(world.bob), recipient_tokens=world.shop, amount=1,
            **accounts,
        ),
        world.program.withdraw.instruction(
            owner=world.owner.address, owner_tokens=world.owner_tokens, amount=1, **accounts,
        ),
    ]
    for call in calls:
        for meta in call.accounts:
            object.__setattr__(meta, "signer", False)
        with pytest.raises(TransactionFailed, match="sign"):
            world.chain.send(call)


def test_withdraw(world: World) -> None:
    world.withdraw(400)
    world.withdraw(0)
    with pytest.raises(TransactionFailed):
        world.withdraw(601)
    with pytest.raises(TransactionFailed, match="not a token account of the owner"):
        world.withdraw(1, owner_tokens=world.shop)
    world.withdraw(600)
    assert (world.amount(world.vault), world.amount(world.owner_tokens)) == (0, 1000)


def test_wrong_token_accounts(world: World) -> None:
    other_mint = world.chain.create_mint(world.mallory)
    other_vault = world.chain.mint_tokens(
        mint=other_mint, owner=world.treasury, authority=world.mallory, amount=1000,
    )
    other_tokens = world.chain.create_token_account(payer=world.bob, owner=world.bob, mint=other_mint)
    with pytest.raises(TransactionFailed, match="not the vault"):
        world.spend(1, vault=other_vault, recipient_tokens=other_tokens)
    with pytest.raises(TransactionFailed):
        world.spend(1, recipient_tokens=other_tokens)
    # A second account of the treasury, of the right mint, is not the vault.
    original = world.chain.account(world.vault)
    assert original is not None
    second = Keypair().address
    world.chain.set_account(second, original)
    with pytest.raises(TransactionFailed, match="not the vault"):
        world.spend(1, vault=second)
    with pytest.raises(TransactionFailed, match="not the vault"):
        world.withdraw(1, vault=second)
    # But anybody can be paid at an account that is not an associated one.
    data = world.chain.account(world.shop)
    assert data is not None
    world.chain.set_account(second, data)
    world.spend(1, recipient_tokens=second)
    assert world.amount(second) == 1


def test_nobody_can_block_new_accounts(chain: LocalChain, program: Program) -> None:
    """Strangers send SOL to the addresses and create the vault first."""
    owner, mallory, bob = chain.wallet(), chain.wallet(), chain.wallet()
    mint = chain.create_mint(owner)
    treasury = program.Treasury.address(owner=owner, id=U64_MAX)
    permission = program.Spender.address(treasury=treasury, spender=bob)
    chain.transfer(source=mallory, target=treasury, lamports=sol(1))
    chain.transfer(source=mallory, target=permission, lamports=sol(0.001))
    vault = chain.create_token_account(payer=mallory, owner=treasury, mint=mint)
    program.create_treasury(owner=owner, mint=mint, treasury=treasury, vault=vault, id=U64_MAX)
    program.set_spender(
        owner=owner, spender=bob.address, treasury=treasury, permission=permission, daily_limit=1,
    )
    assert program.Spender.at(permission).daily_limit == 1
    with pytest.raises(TransactionFailed):  # it exists already
        program.create_treasury(owner=owner, mint=mint, treasury=treasury, vault=vault, id=U64_MAX)


def test_create_with_wrong_accounts(chain: LocalChain, program: Program) -> None:
    owner, mallory = chain.wallet(), chain.wallet()
    mint = chain.create_mint(owner)
    treasury = program.Treasury.address(owner=owner, id=1)
    wrong_vault = chain.create_token_account(payer=mallory, owner=mallory, mint=mint)
    with pytest.raises(TransactionFailed, match="not the vault"):
        program.create_treasury(owner=owner, mint=mint, treasury=treasury, vault=wrong_vault, id=1)
    vault = token_address(owner=treasury, mint=mint)
    with pytest.raises(TransactionFailed):
        program.create_treasury(owner=mallory, mint=mint, treasury=treasury, vault=vault, id=1)
    new_mint = chain.create_mint(owner, token_program=TOKEN_2022_PROGRAM)
    new_vault = token_address(owner=treasury, mint=new_mint, token_program=TOKEN_2022_PROGRAM)
    with pytest.raises(TransactionFailed, match="classic token program"):
        program.create_treasury(owner=owner, mint=new_mint, treasury=treasury, vault=new_vault, id=1)


def test_forged_accounts(world: World) -> None:
    """A permission of another program, or at a wrong address, is worth nothing."""
    data = world.program.Spender.encode(
        treasury=world.treasury, spender=world.mallory.address, daily_limit=1000, day=0, spent=0, bump=255,
    )
    for owner in (TOKEN_PROGRAM, world.program.address):
        forged = Keypair().address
        world.chain.set_account(forged, AccountInfo(lamports=sol(1), owner=owner, data=data, executable=False))
        with pytest.raises(TransactionFailed):
            world.spend(1, spender=world.mallory, permission=forged)
