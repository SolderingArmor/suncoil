"""Tests for migration.py. Run them with ``suncoil test`` or ``pytest``."""

from pathlib import Path
from typing import Any

import pytest

from suncoil.addresses import SYSTEM_PROGRAM, TOKEN_2022_PROGRAM, TOKEN_PROGRAM, WRAPPED_SOL_MINT
from suncoil.client import (
    AccountInfo, AccountMeta, Address, Instruction, Keypair, LocalChain, Program, TransactionFailed, create_account,
    token_address, transfer,
)

U64_MAX: int = 2**64 - 1
END: int = 2_000_000_000


def approve(source: Address, delegate: Address, owner: Keypair, amount: int) -> Instruction:
    """SPL Token's `Approve`."""
    return Instruction(
        program=TOKEN_PROGRAM,
        accounts=[AccountMeta(address=source, signer=False, writable=True),
                  AccountMeta(address=delegate, signer=False, writable=False),
                  AccountMeta(address=owner.address, signer=True, writable=False)],
        data=b"\x04" + amount.to_bytes(8, "little"), keypairs=[owner])


class World:
    """A migration that pays 3 new tokens for 2 old ones, and a holder with 1000 old ones."""

    def __init__(self, chain: LocalChain) -> None:
        self.chain = chain
        chain.set_time(END - 1000)
        self.program: Program = chain.load(Path(__file__).parents[1] / "migration.py")
        self.admin, self.holder, self.mallory, self.minter = (chain.wallet() for _ in range(4))
        self.old: Address = chain.create_mint(self.minter)
        self.new: Address = chain.create_mint(self.minter)
        self.holder_old = self.give(mint=self.old, owner=self.holder, amount=1000)
        self.holder_new = self.give(mint=self.new, owner=self.holder, amount=0)
        self.admin_new = self.give(mint=self.new, owner=self.admin, amount=0)
        self.migration: Address = self.program.Migration.address(admin=self.admin, id=1)
        self.vault = token_address(owner=self.migration, mint=self.new)

    def give(self, mint: Address, owner: Any, amount: int) -> Address:
        self.chain.create_token_account(payer=self.minter, owner=owner, mint=mint)
        return self.chain.mint_tokens(mint=mint, owner=owner, authority=self.minter, amount=amount)

    def start(self, funds: int = 10_000, **changes: Any) -> None:
        values: dict[str, Any] = {
            "admin": self.admin, "old_mint": self.old, "new_mint": self.new, "migration": self.migration,
            "vault": self.vault, "id": 1, "numerator": 3, "denominator": 2, "ends_at": END}
        self.program.start(**{**values, **changes})
        if funds > 0:
            self.chain.mint_tokens(mint=self.new, owner=self.migration, authority=self.minter, amount=funds)

    def swap(self, amount: int, **changes: Any) -> None:
        values: dict[str, Any] = {
            "holder": self.holder, "migration": self.migration, "old_mint": self.old, "holder_old": self.holder_old,
            "holder_new": self.holder_new, "vault": self.vault, "amount": amount}
        self.program.swap(**{**values, **changes})

    def finish(self, **changes: Any) -> None:
        values: dict[str, Any] = {
            "admin": self.admin, "migration": self.migration, "admin_new": self.admin_new, "vault": self.vault}
        self.program.finish(**{**values, **changes})

    def amount(self, address: Address) -> int:
        return self.chain.token_account(address).amount

    def second_account(self, mint: Address, owner: Any) -> Address:
        """A token account that is not the associated one."""
        new: Keypair = Keypair()
        rent: int = self.chain.minimum_balance(165)
        initialize = Instruction(
            program=TOKEN_PROGRAM,
            accounts=[AccountMeta(address=new.address, signer=False, writable=True),
                      AccountMeta(address=mint, signer=False, writable=False)],
            data=b"\x12" + bytes(getattr(owner, "address", owner)), keypairs=[])
        create = create_account(payer=self.minter, account=new, lamports=rent, size=165, owner=TOKEN_PROGRAM)
        self.chain.send(create, initialize, signers=[self.minter, new])
        return new.address


@pytest.fixture
def world(chain: LocalChain) -> World:
    return World(chain)


def test_whole_life(world: World) -> None:
    world.start()
    state = world.program.Migration.get(admin=world.admin, id=1)
    assert (state.admin, state.id, state.old_mint, state.new_mint) == (world.admin.address, 1, world.old, world.new)
    assert (state.numerator, state.denominator, state.ends_at, state.paused) == (3, 2, END, False)

    world.swap(amount=101)
    assert world.amount(world.holder_old) == 899
    assert world.chain.mint(world.old).supply == 899
    assert world.amount(world.holder_new) == 151
    assert world.amount(world.vault) == 9849

    world.chain.set_time(END)
    storage: int = world.chain.balance(world.migration) + world.chain.balance(world.vault)
    before: int = world.chain.balance(world.admin)
    world.finish()
    assert world.amount(world.admin_new) == 9849
    assert world.chain.balance(world.admin) == before + storage
    assert world.chain.account(world.migration) is None
    assert world.chain.account(world.vault) is None
    with pytest.raises(TransactionFailed):
        world.finish()


@pytest.mark.parametrize(("changes", "message"), [
    ({"numerator": 0}, "numerator"),
    ({"denominator": 0}, "denominator"),
    ({"ends_at": END - 1000}, "in the future"),
    ({"ends_at": -1}, "in the future"),
])
def test_start_with_wrong_values(world: World, changes: dict[str, int], message: str) -> None:
    with pytest.raises(TransactionFailed, match=message):
        world.start(**changes)


def test_start_with_wrong_accounts(world: World) -> None:
    same: Address = token_address(owner=world.migration, mint=world.old)
    with pytest.raises(TransactionFailed, match="must be different"):
        world.start(new_mint=world.old, vault=same)
    with pytest.raises(TransactionFailed, match="wrong vault"):
        world.start(vault=world.second_account(mint=world.new, owner=world.migration))
    with pytest.raises(TransactionFailed, match="wrong vault"):
        world.start(vault=world.admin_new)
    with pytest.raises(TransactionFailed):
        world.start(old_mint=world.holder_old)
    with pytest.raises(TransactionFailed, match="seeds"):
        world.start(admin=world.mallory)
    world.start()
    with pytest.raises(TransactionFailed, match="already exists"):
        world.start(numerator=1)


def test_only_classic_tokens(world: World) -> None:
    other: Address = world.chain.create_mint(authority=world.minter, token_program=TOKEN_2022_PROGRAM)
    with pytest.raises(TransactionFailed, match="old token must be of SPL Token"):
        world.start(old_mint=other)
    vault: Address = token_address(owner=world.migration, mint=other, token_program=TOKEN_2022_PROGRAM)
    with pytest.raises(TransactionFailed, match="new token must be of SPL Token"):
        world.start(new_mint=other, vault=vault)


def test_nobody_blocks_the_start(world: World) -> None:
    """Strangers can send lamports to the address and create the vault before."""
    world.chain.transfer(source=world.mallory, target=world.migration, lamports=1_000_000)
    world.chain.create_token_account(payer=world.mallory, owner=world.migration, mint=world.new)
    world.start()
    world.swap(amount=2)
    assert world.amount(world.holder_new) == 3


def test_time(world: World) -> None:
    world.start()
    world.chain.set_time(END - 1)
    world.swap(amount=2)
    with pytest.raises(TransactionFailed, match="has not ended"):
        world.finish()
    world.chain.set_time(END)
    with pytest.raises(TransactionFailed, match="has ended"):
        world.swap(amount=2)
    world.finish()


def test_pause(world: World) -> None:
    world.start()
    with pytest.raises(TransactionFailed, match="not your migration"):
        world.program.set_paused(admin=world.mallory, migration=world.migration, paused=True)
    world.program.set_paused(admin=world.admin, migration=world.migration, paused=True)
    with pytest.raises(TransactionFailed, match="is paused"):
        world.swap(amount=2)
    world.program.set_paused(admin=world.admin, migration=world.migration, paused=False)
    world.swap(amount=2)
    world.program.set_paused(admin=world.admin, migration=world.migration, paused=True)
    world.chain.set_time(END)
    world.finish()


@pytest.mark.parametrize(("amount", "numerator", "denominator"), [
    (U64_MAX, 1, 1),
    (U64_MAX, U64_MAX, U64_MAX),
    (U64_MAX, U64_MAX - 1, U64_MAX),
    (U64_MAX, 1, U64_MAX),
    (U64_MAX, 1, 3),
    (1, U64_MAX, 1),
    (2, U64_MAX, 2),
    (3, U64_MAX, 7),
    (U64_MAX - 1, 10**18, 10**18 + 1),
])
def test_large_numbers(world: World, amount: int, numerator: int, denominator: int) -> None:
    world.give(mint=world.old, owner=world.holder, amount=U64_MAX - 1000)
    world.start(funds=U64_MAX, numerator=numerator, denominator=denominator)
    world.swap(amount=amount)
    assert world.amount(world.holder_new) == amount * numerator // denominator
    assert world.amount(world.holder_old) == U64_MAX - amount


def test_result_too_large(world: World) -> None:
    world.start(funds=U64_MAX, numerator=U64_MAX, denominator=2)
    with pytest.raises(TransactionFailed):
        world.swap(amount=3)
    assert world.amount(world.holder_old) == 1000


def test_result_of_zero(world: World) -> None:
    world.start(numerator=1, denominator=10)
    for amount in (0, 9):
        with pytest.raises(TransactionFailed, match="too small"):
            world.swap(amount=amount)
    world.swap(amount=19)
    assert world.amount(world.holder_new) == 1


def test_not_enough_tokens(world: World) -> None:
    world.start(funds=10)
    with pytest.raises(TransactionFailed):
        world.swap(amount=8)
    assert world.amount(world.holder_old) == 1000
    world.give(mint=world.new, owner=world.migration, amount=10_000)
    with pytest.raises(TransactionFailed):
        world.swap(amount=1001)


def test_signatures_are_needed(world: World) -> None:
    """The client refuses to send this, so the calls are changed by hand."""
    world.start()
    swap: Instruction = world.program.swap.instruction(
        holder=world.holder, migration=world.migration, old_mint=world.old, holder_old=world.holder_old,
        holder_new=world.holder_new, vault=world.vault, amount=2)
    pause: Instruction = world.program.set_paused.instruction(
        admin=world.admin, migration=world.migration, paused=True)
    finish: Instruction = world.program.finish.instruction(
        admin=world.admin, migration=world.migration, admin_new=world.admin_new, vault=world.vault)
    for call in (swap, pause, finish):
        accounts = [AccountMeta(address=meta.address, signer=False, writable=meta.writable) for meta in call.accounts]
        with pytest.raises(TransactionFailed, match="must sign"):
            world.chain.send(Instruction(program=call.program, accounts=accounts, data=call.data, keypairs=[]))


def test_accounts_that_are_not_associated(world: World) -> None:
    world.start()
    holder_new: Address = world.second_account(mint=world.new, owner=world.holder)
    world.swap(amount=10, holder_new=holder_new)
    assert world.amount(holder_new) == 15
    admin_new: Address = world.second_account(mint=world.new, owner=world.admin)
    world.chain.set_time(END)
    world.finish(admin_new=admin_new)
    assert world.amount(admin_new) == 9985


def test_swap_with_wrong_accounts(world: World) -> None:
    world.start()
    mallory_new: Address = world.give(mint=world.new, owner=world.mallory, amount=0)
    fake: Address = world.chain.create_mint(world.mallory)
    fake_tokens: Address = world.chain.mint_tokens(mint=fake, owner=world.holder, authority=world.mallory, amount=50)
    with pytest.raises(TransactionFailed, match="old tokens belong to somebody else"):
        world.swap(amount=2, holder=world.mallory, holder_new=mallory_new)
    with pytest.raises(TransactionFailed, match="wrong old mint"):
        world.swap(amount=2, old_mint=fake, holder_old=fake_tokens)
    with pytest.raises(TransactionFailed, match="not an account for the old token"):
        world.swap(amount=2, holder_old=fake_tokens)
    with pytest.raises(TransactionFailed, match="new tokens belongs to somebody else"):
        world.swap(amount=2, holder_new=mallory_new)
    with pytest.raises(TransactionFailed, match="not an account for the new token"):
        world.swap(amount=2, holder_new=fake_tokens)
    with pytest.raises(TransactionFailed, match="wrong vault"):
        world.swap(amount=2, vault=world.admin_new)
    with pytest.raises(TransactionFailed):
        world.swap(amount=2, holder_new=world.vault)


def test_a_delegate_cannot_swap(world: World) -> None:
    world.start()
    mallory_new: Address = world.give(mint=world.new, owner=world.mallory, amount=0)
    world.chain.send(approve(source=world.holder_old, delegate=world.mallory.address, owner=world.holder, amount=500))
    with pytest.raises(TransactionFailed, match="old tokens belong to somebody else"):
        world.swap(amount=2, holder=world.mallory, holder_new=mallory_new)


def test_forged_migration(world: World) -> None:
    """The same bytes in an account of another program, or at another address, are worth nothing."""
    world.start()
    real: AccountInfo | None = world.chain.account(world.migration)
    assert real is not None
    forged: Keypair = Keypair()
    for owner in (SYSTEM_PROGRAM, real.owner):
        copy = AccountInfo(lamports=real.lamports, owner=owner, data=real.data, executable=False)
        world.chain.set_account(address=forged, account=copy)
        with pytest.raises(TransactionFailed):
            world.swap(amount=2, migration=forged.address)


def test_vault_of_another_migration(world: World) -> None:
    """Mallory's migration with a better rate cannot pay from the vault of the admin."""
    world.start()
    mine: Address = world.program.Migration.address(admin=world.mallory, id=1)
    own_vault: Address = token_address(owner=mine, mint=world.new)
    world.start(funds=0, admin=world.mallory, migration=mine, vault=own_vault, numerator=1000)
    with pytest.raises(TransactionFailed, match="wrong vault"):
        world.swap(amount=2, migration=mine)
    world.chain.set_time(END)
    mallory_new: Address = world.give(mint=world.new, owner=world.mallory, amount=0)
    with pytest.raises(TransactionFailed, match="wrong vault"):
        world.finish(admin=world.mallory, migration=mine, admin_new=mallory_new)


def test_finish_with_wrong_accounts(world: World) -> None:
    world.start()
    world.chain.set_time(END)
    mallory_new: Address = world.give(mint=world.new, owner=world.mallory, amount=0)
    admin_old: Address = world.give(mint=world.old, owner=world.admin, amount=0)
    old_vault: Address = world.give(mint=world.old, owner=world.migration, amount=5)
    second_vault: Address = world.second_account(mint=world.new, owner=world.migration)
    with pytest.raises(TransactionFailed, match="not your migration"):
        world.finish(admin=world.mallory, admin_new=mallory_new)
    with pytest.raises(TransactionFailed, match="belongs to somebody else"):
        world.finish(admin_new=mallory_new)
    with pytest.raises(TransactionFailed, match="belongs to somebody else"):
        world.finish(admin_new=second_vault)
    with pytest.raises(TransactionFailed, match="not an account for the new token"):
        world.finish(admin_new=admin_old)
    for vault in (second_vault, old_vault):
        with pytest.raises(TransactionFailed, match="wrong vault"):
            world.finish(vault=vault)
    world.finish()
    assert world.amount(world.admin_new) == 10_000


def test_finish_with_an_empty_vault(world: World) -> None:
    world.start(funds=0)
    world.chain.set_time(END)
    world.finish()
    assert world.chain.account(world.vault) is None


def test_start_again_after_the_end(world: World) -> None:
    world.start()
    world.program.set_paused(admin=world.admin, migration=world.migration, paused=True)
    world.chain.set_time(END)
    world.finish()
    world.start(funds=50, ends_at=END + 10, numerator=1)
    world.swap(amount=10)
    assert world.amount(world.holder_new) == 5


def test_a_closed_migration_stays_closed(world: World) -> None:
    """Lamports sent in the same transaction do not bring its data back."""
    world.start()
    world.chain.set_time(END)
    finish: Instruction = world.program.finish.instruction(
        admin=world.admin, migration=world.migration, admin_new=world.admin_new, vault=world.vault)
    refund: Instruction = transfer(source=world.admin, target=world.migration, lamports=10_000_000)
    world.chain.send(finish, refund, signers=[world.admin])
    left: AccountInfo | None = world.chain.account(world.migration)
    assert left is not None
    assert (left.owner, left.data) == (SYSTEM_PROGRAM, b"")
    world.start(ends_at=END + 10)


def test_wrapped_sol_as_new_token(world: World) -> None:
    """All SOL leaves the vault, also what was sent without telling the token program."""
    # The local chain has no such mint: no authorities, 9 decimals, initialized.
    mint_data: bytes = bytes(44) + b"\x09\x01" + bytes(36)
    world.chain.set_account(address=WRAPPED_SOL_MINT, account=AccountInfo(
        lamports=world.chain.minimum_balance(82), owner=TOKEN_PROGRAM, data=mint_data, executable=False))
    world.chain.create_token_account(payer=world.holder, owner=world.holder, mint=WRAPPED_SOL_MINT)
    admin_sol: Address = world.chain.create_token_account(
        payer=world.admin, owner=world.admin, mint=WRAPPED_SOL_MINT)
    holder_sol: Address = token_address(owner=world.holder, mint=WRAPPED_SOL_MINT)
    vault: Address = token_address(owner=world.migration, mint=WRAPPED_SOL_MINT)
    world.start(funds=0, new_mint=WRAPPED_SOL_MINT, vault=vault)
    world.chain.transfer(source=world.admin, target=vault, lamports=1000)
    sync = Instruction(program=TOKEN_PROGRAM, accounts=[AccountMeta(address=vault, signer=False, writable=True)],
                       data=b"\x11", keypairs=[])
    world.chain.send(sync)
    world.chain.transfer(source=world.admin, target=vault, lamports=77)
    world.swap(amount=100, holder_new=holder_sol, vault=vault)
    assert world.amount(holder_sol) == 150
    world.chain.set_time(END)
    storage: int = world.chain.balance(world.migration) + world.chain.balance(vault) - 850
    before: int = world.chain.balance(world.admin)
    world.finish(admin_new=admin_sol, vault=vault)
    assert world.amount(admin_sol) == 850
    assert world.chain.balance(world.admin) == before + storage
