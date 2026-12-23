"""A loan between two people, with other tokens as security.

The borrower locks collateral, a lender pays out the principal, and the
collateral goes back to the borrower for the repayment, or to the lender if the
repayment is late.
"""

from suncoil import (
    Address, AnyAccount, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of, close_account,
    close_token_account, create_token_account, find_address, i64, instruction, now, owner_of, require, transfer_tokens,
    u64,
)
from suncoil.addresses import ASSOCIATED_TOKEN_PROGRAM, TOKEN_PROGRAM

NOBODY: Address = Address("11111111111111111111111111111111")  # 32 zero bytes


@account
class Loan:
    """One loan, from the request until it is repaid, claimed or cancelled."""

    borrower: Address
    lender: Address  # NOBODY until funded
    id: u64
    collateral_mint: Address
    loan_mint: Address
    collateral: u64
    principal: u64
    repayment: u64
    duration: i64
    due_at: i64  # 0 until funded

    def seeds(self) -> tuple[Seed, ...]:
        """One loan per borrower and id."""
        return ("loan", self.borrower, self.id)

    def is_funded(self) -> bool:
        """True once a lender paid out the principal."""
        return self.lender != NOBODY


def check_tokens(tokens: TokenAccount, owner: Address, mint: Address) -> None:
    """The token account belongs to `owner` and holds tokens of `mint`."""
    require(tokens.owner == owner, "token account of the wrong owner")
    require(tokens.mint == mint, "token account of the wrong mint")


def vault_address(loan: Address, mint: Address) -> Address:
    """The associated token account of a loan."""
    return find_address(loan, TOKEN_PROGRAM, mint, program=ASSOCIATED_TOKEN_PROGRAM)


def empty_vault(loan: Mut[Loan], vault: Mut[TokenAccount], target: Mut[TokenAccount], borrower: Mut[AnyAccount]) -> None:
    """Moves the collateral to `target`, and closes the vault."""
    # Checking only its owner is not enough: anybody can create more token
    # accounts for the loan, and the collateral would stay in the real one.
    require(vault.key == vault_address(loan=address_of(loan), mint=loan.collateral_mint), "wrong vault")

    # Everything, as tokens that somebody sent to the vault would block closing it.
    transfer_tokens(source=vault, target=target, authority=loan, amount=vault.amount)
    close_token_account(account=vault, target=borrower, authority=loan)


@instruction
def request(
    borrower: Payer, collateral_mint: Mint, loan_mint: Mint, loan: Init[Loan], borrower_collateral: Mut[TokenAccount],
    vault: Mut[AnyAccount], id: u64, collateral: u64, principal: u64, repayment: u64, duration: i64,
) -> None:
    """Asks for a loan and locks the collateral."""
    require(collateral > 0, "the collateral must be more than 0")
    require(principal > 0, "the principal must be more than 0")
    require(repayment >= principal, "the repayment must be at least the principal")
    require(duration > 0, "the duration must be more than 0")
    require(collateral_mint.key != loan_mint.key, "the mints must be different")
    # Token-2022 mints can take fees or tokens away.
    require(owner_of(collateral_mint) == TOKEN_PROGRAM, "the collateral must be a classic SPL token")
    require(owner_of(loan_mint) == TOKEN_PROGRAM, "the loan must be in a classic SPL token")
    check_tokens(tokens=borrower_collateral, owner=borrower.key, mint=collateral_mint.key)

    loan.borrower = borrower.key
    loan.lender = NOBODY
    loan.id = id
    loan.collateral_mint = collateral_mint.key
    loan.loan_mint = loan_mint.key
    loan.collateral = collateral
    loan.principal = principal
    loan.repayment = repayment
    loan.duration = duration
    loan.due_at = 0

    require(vault.key == vault_address(loan=address_of(loan), mint=collateral_mint.key), "wrong vault")
    create_token_account(payer=borrower, account=vault, owner=loan, mint=collateral_mint)
    transfer_tokens(source=borrower_collateral, target=vault, authority=borrower, amount=collateral)


@instruction
def fund(lender: Signer, loan: Mut[Loan], lender_tokens: Mut[TokenAccount], borrower_tokens: Mut[TokenAccount]) -> None:
    """Pays the principal to the borrower; the time starts now."""
    require(not loan.is_funded(), "the loan is already funded")
    check_tokens(tokens=lender_tokens, owner=lender.key, mint=loan.loan_mint)
    check_tokens(tokens=borrower_tokens, owner=loan.borrower, mint=loan.loan_mint)

    loan.lender = lender.key
    loan.due_at = now() + loan.duration
    transfer_tokens(source=lender_tokens, target=borrower_tokens, authority=lender, amount=loan.principal)


@instruction
def repay(
    borrower: Mut[Signer], loan: Mut[Loan], borrower_tokens: Mut[TokenAccount], lender_tokens: Mut[TokenAccount],
    borrower_collateral: Mut[TokenAccount], vault: Mut[TokenAccount],
) -> None:
    """Pays the lender back in time and returns the collateral."""
    require(loan.borrower == borrower.key, "not your loan")
    require(loan.is_funded(), "the loan is not funded")
    require(now() <= loan.due_at, "too late to repay")
    check_tokens(tokens=borrower_tokens, owner=borrower.key, mint=loan.loan_mint)
    check_tokens(tokens=lender_tokens, owner=loan.lender, mint=loan.loan_mint)
    check_tokens(tokens=borrower_collateral, owner=borrower.key, mint=loan.collateral_mint)

    transfer_tokens(source=borrower_tokens, target=lender_tokens, authority=borrower, amount=loan.repayment)
    empty_vault(loan=loan, vault=vault, target=borrower_collateral, borrower=borrower)
    close_account(account=loan, target=borrower)


@instruction
def claim(
    lender: Signer, borrower: Mut[AnyAccount], loan: Mut[Loan], lender_collateral: Mut[TokenAccount],
    vault: Mut[TokenAccount],
) -> None:
    """Gives the collateral of an overdue loan to the lender."""
    require(loan.is_funded(), "the loan is not funded")
    require(loan.lender == lender.key, "not your loan")
    require(loan.borrower == borrower.key, "wrong borrower")
    require(now() > loan.due_at, "the loan is not overdue")
    check_tokens(tokens=lender_collateral, owner=lender.key, mint=loan.collateral_mint)

    empty_vault(loan=loan, vault=vault, target=lender_collateral, borrower=borrower)
    close_account(account=loan, target=borrower)


@instruction
def cancel(
    borrower: Mut[Signer], loan: Mut[Loan], borrower_collateral: Mut[TokenAccount], vault: Mut[TokenAccount],
) -> None:
    """Takes back a request that nobody funded."""
    require(loan.borrower == borrower.key, "not your loan")
    require(not loan.is_funded(), "the loan is already funded")
    check_tokens(tokens=borrower_collateral, owner=borrower.key, mint=loan.collateral_mint)

    empty_vault(loan=loan, vault=vault, target=borrower_collateral, borrower=borrower)
    close_account(account=loan, target=borrower)
