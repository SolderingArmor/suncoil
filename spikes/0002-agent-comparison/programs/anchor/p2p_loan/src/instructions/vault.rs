//! What the last instruction of every loan does with the vault.

use anchor_lang::prelude::*;
use anchor_spl::token::{self, CloseAccount, Token, TokenAccount, Transfer};

use crate::{constants::LOAN_SEED, state::Loan};

/// Moves all tokens of the vault to `receiver` and closes the vault. The SOL
/// for its storage goes to the loan, which has to be closed to the borrower.
///
/// The SOL must not go to the borrower directly: the runtime does not hand back changes that
/// a called program makes to an executable account. A borrower could turn the own address into a
/// program, and the lender could never claim.
///
/// The whole balance moves, not `loan.collateral`: anybody can send tokens to the vault, and a
/// vault that is not empty cannot be closed, which would block the loan.
pub fn empty_and_close_vault<'info>(
    loan: &Account<'info, Loan>,
    vault: &Account<'info, TokenAccount>,
    receiver: &Account<'info, TokenAccount>,
    token_program: &Program<'info, Token>,
) -> Result<()> {
    let id: [u8; 8] = loan.id.to_le_bytes();
    let bump: [u8; 1] = [loan.bump];
    let seeds: &[&[u8]] = &[LOAN_SEED, loan.borrower.as_ref(), &id, &bump];
    let signer_seeds: &[&[&[u8]]] = &[seeds];

    let transfer_accounts = Transfer {
        from: vault.to_account_info(),
        to: receiver.to_account_info(),
        authority: loan.to_account_info(),
    };
    token::transfer(
        CpiContext::new_with_signer(token_program.key(), transfer_accounts, signer_seeds),
        vault.amount,
    )?;

    let close_accounts = CloseAccount {
        account: vault.to_account_info(),
        destination: loan.to_account_info(),
        authority: loan.to_account_info(),
    };
    token::close_account(CpiContext::new_with_signer(
        token_program.key(),
        close_accounts,
        signer_seeds,
    ))
}
