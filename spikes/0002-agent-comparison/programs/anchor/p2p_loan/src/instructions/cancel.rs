//! `cancel`: the borrower takes back a request that nobody has funded.

use anchor_lang::prelude::*;
use anchor_spl::token::{Token, TokenAccount};

use super::vault::empty_and_close_vault;
use crate::{constants::LOAN_SEED, error::ErrorCode, state::Loan};

/// Accounts of `cancel`.
#[derive(Accounts)]
pub struct Cancel<'info> {
    #[account(mut)]
    pub borrower: Signer<'info>,
    #[account(
        mut,
        close = borrower,
        has_one = borrower @ ErrorCode::NotBorrower,
        seeds = [LOAN_SEED, loan.borrower.as_ref(), &loan.id.to_le_bytes()],
        bump = loan.bump,
        constraint = !loan.is_funded() @ ErrorCode::AlreadyFunded
    )]
    pub loan: Box<Account<'info, Loan>>,
    #[account(mut, token::mint = loan.collateral_mint, token::authority = borrower)]
    pub borrower_collateral: Box<Account<'info, TokenAccount>>,
    #[account(mut, address = loan.vault_address(&loan.key()) @ ErrorCode::WrongVault)]
    pub vault: Box<Account<'info, TokenAccount>>,
    pub token_program: Program<'info, Token>,
}

/// Moves the collateral back to the borrower.
pub fn handle_cancel(ctx: Context<Cancel>) -> Result<()> {
    empty_and_close_vault(
        &ctx.accounts.loan,
        &ctx.accounts.vault,
        &ctx.accounts.borrower_collateral,
        &ctx.accounts.token_program,
    )
}
