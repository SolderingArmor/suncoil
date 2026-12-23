"""Holders exchange an old token for a new one at a fixed rate."""

from suncoil import (
    Address, AnyAccount, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of, burn_tokens,
    close_account, close_token_account, create_token_account, find_address, i64, instruction, mul_div, now, owner_of,
    require, transfer_tokens, u64,
)
from suncoil.addresses import ASSOCIATED_TOKEN_PROGRAM, TOKEN_PROGRAM


@account
class Migration:
    admin: Address
    id: u64
    old_mint: Address
    new_mint: Address
    numerator: u64
    denominator: u64
    ends_at: i64
    paused: bool

    def seeds(self) -> tuple[Seed, ...]:
        return ("migration", self.admin, self.id)


def vault_address(migration: Address, new_mint: Address) -> Address:
    """The associated token account of a migration for the new token."""
    return find_address(migration, TOKEN_PROGRAM, new_mint, program=ASSOCIATED_TOKEN_PROGRAM)


@instruction
def start(admin: Payer, old_mint: Mint, new_mint: Mint, migration: Init[Migration], vault: Mut[AnyAccount], id: u64,
          numerator: u64, denominator: u64, ends_at: i64) -> None:
    """Open a migration. The admin fills the vault afterwards with a token transfer."""
    require(numerator > 0, "the numerator must be more than 0")
    require(denominator > 0, "the denominator must be more than 0")
    require(old_mint.key != new_mint.key, "the mints must be different")
    require(ends_at > now(), "the end must be in the future")
    # Token-2022 mints can have fees, hooks or a delegate that takes tokens out of the vault.
    require(owner_of(old_mint) == TOKEN_PROGRAM, "the old token must be of SPL Token")
    require(owner_of(new_mint) == TOKEN_PROGRAM, "the new token must be of SPL Token")
    require(vault.key == vault_address(migration=address_of(migration), new_mint=new_mint.key), "wrong vault")

    migration.admin = admin.key
    migration.id = id
    migration.old_mint = old_mint.key
    migration.new_mint = new_mint.key
    migration.numerator = numerator
    migration.denominator = denominator
    migration.ends_at = ends_at
    migration.paused = False

    # Anybody can create the vault before; then it is used as it is.
    create_token_account(payer=admin, account=vault, owner=migration, mint=new_mint)


@instruction
def swap(holder: Signer, migration: Migration, old_mint: Mut[Mint], holder_old: Mut[TokenAccount],
         holder_new: Mut[TokenAccount], vault: Mut[TokenAccount], amount: u64) -> None:
    """Burn old tokens of the holder and pay new ones, rounded down."""
    require(now() < migration.ends_at, "the migration has ended")
    require(not migration.paused, "the migration is paused")
    require(old_mint.key == migration.old_mint, "wrong old mint")
    # The token program would also accept a delegate, who must not swap tokens of somebody else.
    require(holder_old.owner == holder.key, "the old tokens belong to somebody else")
    require(holder_old.mint == migration.old_mint, "not an account for the old token")
    require(holder_new.owner == holder.key, "the account for the new tokens belongs to somebody else")
    require(holder_new.mint == migration.new_mint, "not an account for the new token")
    require(vault.key == vault_address(migration=address_of(migration), new_mint=migration.new_mint), "wrong vault")

    payout: u64 = mul_div(a=amount, b=migration.numerator, divisor=migration.denominator)
    require(payout > 0, "the amount is too small")

    burn_tokens(source=holder_old, mint=old_mint, authority=holder, amount=amount)
    transfer_tokens(source=vault, target=holder_new, authority=migration, amount=payout)


@instruction
def set_paused(admin: Signer, migration: Mut[Migration], paused: bool) -> None:
    """Stop swaps, or allow them again."""
    require(migration.admin == admin.key, "not your migration")
    migration.paused = paused


@instruction
def finish(admin: Mut[Signer], migration: Mut[Migration], admin_new: Mut[TokenAccount],
           vault: Mut[TokenAccount]) -> None:
    """Give the rest of the new tokens to the admin and close the vault and the migration."""
    require(migration.admin == admin.key, "not your migration")
    require(now() >= migration.ends_at, "the migration has not ended")
    require(admin_new.owner == admin.key, "the account for the new tokens belongs to somebody else")
    require(admin_new.mint == migration.new_mint, "not an account for the new token")
    # With another account of the migration, the tokens in the vault would be locked forever.
    require(vault.key == vault_address(migration=address_of(migration), new_mint=migration.new_mint), "wrong vault")

    transfer_tokens(source=vault, target=admin_new, authority=migration, amount=vault.amount)
    close_token_account(account=vault, target=admin, authority=migration)
    close_account(account=migration, target=admin)
