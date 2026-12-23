"""A treasury whose owner lets others spend a little every day."""

from suncoil import (
    Address, AnyAccount, Init, InitIfNeeded, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    close_account, create_token_account, find_address, i64, instruction, now, owner_of, require, transfer_tokens, u64,
)
from suncoil.addresses import ASSOCIATED_TOKEN_PROGRAM, TOKEN_PROGRAM

SECONDS_PER_DAY: i64 = 86_400


@account
class Treasury:
    """Tokens of one mint, kept in the associated token account of this account."""

    owner: Address
    id: u64
    mint: Address

    def seeds(self) -> tuple[Seed, ...]:
        """Any number of treasuries per owner, told apart by ``id``."""
        return ("treasury", self.owner, self.id)

    def check_owner(self, signer: Address) -> None:
        """Only the owner may go on."""
        require(self.owner == signer, "not your treasury")

    def check_vault(self, vault: Address) -> None:
        """Only the associated token account counts, not others that belong to the treasury."""
        expected: Address = find_address(address_of(self), TOKEN_PROGRAM, self.mint, program=ASSOCIATED_TOKEN_PROGRAM)
        require(vault == expected, "not the vault of this treasury")


@account
class Spender:
    """What one person may spend from one treasury per day."""

    treasury: Address
    spender: Address
    daily_limit: u64
    day: i64
    spent: u64

    def seeds(self) -> tuple[Seed, ...]:
        """One permission per treasury and person."""
        return ("spender", self.treasury, self.spender)

    def check(self, treasury: Address, spender: Address) -> None:
        """The permission must be for this treasury and this person."""
        require(self.treasury == treasury, "permission for another treasury")
        require(self.spender == spender, "permission of another spender")

    def record(self, amount: u64) -> None:
        """Count a payment of today; fails if it is over the limit."""
        today: i64 = now() // SECONDS_PER_DAY
        # Only a later day starts from zero, so that a clock that steps back never refills the limit.
        if today > self.day:
            self.day = today
            self.spent = 0

        self.spent += amount
        require(self.spent <= self.daily_limit, "over the daily limit")


@instruction
def create_treasury(owner: Payer, mint: Mint, treasury: Init[Treasury], vault: Mut[AnyAccount], id: u64) -> None:
    """Create a treasury and its token account."""
    require(owner_of(mint) == TOKEN_PROGRAM, "only tokens of the classic token program")
    treasury.owner = owner.key
    treasury.id = id
    treasury.mint = mint.key
    treasury.check_vault(vault.key)
    # Does nothing if somebody created the token account before, so nobody can block this.
    create_token_account(payer=owner, account=vault, owner=treasury, mint=mint)


@instruction
def set_spender(
    owner: Payer, spender: AnyAccount, treasury: Treasury, permission: InitIfNeeded[Spender], daily_limit: u64,
) -> None:
    """Allow somebody to spend, or change their limit. What they spent today still counts."""
    treasury.check_owner(owner.key)
    permission.treasury = address_of(treasury)
    permission.spender = spender.key
    permission.daily_limit = daily_limit


@instruction
def remove_spender(
    owner: Mut[Signer], spender: AnyAccount, treasury: Treasury, permission: Mut[Spender],
) -> None:
    """Take the permission away; its rent goes to the owner."""
    treasury.check_owner(owner.key)
    permission.check(treasury=address_of(treasury), spender=spender.key)
    close_account(account=permission, target=owner)


@instruction
def spend(
    spender: Signer, treasury: Treasury, permission: Mut[Spender], vault: Mut[TokenAccount],
    recipient_tokens: Mut[TokenAccount], amount: u64,
) -> None:
    """Pay tokens to anybody, within the daily limit."""
    require(amount > 0, "pay more than 0")
    permission.check(treasury=address_of(treasury), spender=spender.key)
    treasury.check_vault(vault.key)
    permission.record(amount)
    transfer_tokens(source=vault, target=recipient_tokens, authority=treasury, amount=amount)


@instruction
def withdraw(
    owner: Signer, treasury: Treasury, vault: Mut[TokenAccount], owner_tokens: Mut[TokenAccount], amount: u64,
) -> None:
    """The owner takes any amount."""
    treasury.check_owner(owner.key)
    treasury.check_vault(vault.key)
    require(owner_tokens.owner == owner.key, "not a token account of the owner")
    transfer_tokens(source=vault, target=owner_tokens, authority=treasury, amount=amount)
