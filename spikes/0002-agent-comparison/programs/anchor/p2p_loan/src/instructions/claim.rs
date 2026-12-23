//! `claim`: the lender takes the collateral of an overdue loan.

use anchor_lang::prelude::*;
use anchor_spl::token::{Token, TokenAccount};

use super::vault::empty_and_close_vault;
use crate::{constants::LOAN_SEED, error::ErrorCode, state::Loan};

/// Accounts of `claim`.
#[derive(Accounts)]
pub struct Claim<'info> {
    pub lender: Signer<'info>,
    /// CHECK: only receives SOL; `has_one` of the loan checks the address.
    #[account(mut)]
    pub borrower: UncheckedAccount<'info>,
    #[account(
        mut,
        close = borrower,
        has_one = borrower @ ErrorCode::NotBorrower,
        has_one = lender @ ErrorCode::NotLender,
        seeds = [LOAN_SEED, loan.borrower.as_ref(), &loan.id.to_le_bytes()],
        bump = loan.bump,
        constraint = loan.is_funded() @ ErrorCode::NotFunded
    )]
    pub loan: Box<Account<'info, Loan>>,
    #[account(mut, token::mint = loan.collateral_mint, token::authority = lender)]
    pub lender_collateral: Box<Account<'info, TokenAccount>>,
    #[account(mut, address = loan.vault_address(&loan.key()) @ ErrorCode::WrongVault)]
    pub vault: Box<Account<'info, TokenAccount>>,
    pub token_program: Program<'info, Token>,
}

/// Moves the collateral to the lender once the due time has passed.
pub fn handle_claim(ctx: Context<Claim>) -> Result<()> {
    let now: i64 = Clock::get()?.unix_timestamp;
    require!(now > ctx.accounts.loan.due_at, ErrorCode::NotOverdue);

    empty_and_close_vault(
        &ctx.accounts.loan,
        &ctx.accounts.vault,
        &ctx.accounts.lender_collateral,
        &ctx.accounts.token_program,
    )
}
