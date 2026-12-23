//! `repay`: the borrower pays back in time and gets the collateral.

use anchor_lang::prelude::*;
use anchor_spl::token::{self, Token, TokenAccount, Transfer};

use super::vault::empty_and_close_vault;
use crate::{constants::LOAN_SEED, error::ErrorCode, state::Loan};

/// Accounts of `repay`.
#[derive(Accounts)]
pub struct Repay<'info> {
    #[account(mut)]
    pub borrower: Signer<'info>,
    #[account(
        mut,
        close = borrower,
        has_one = borrower @ ErrorCode::NotBorrower,
        seeds = [LOAN_SEED, loan.borrower.as_ref(), &loan.id.to_le_bytes()],
        bump = loan.bump,
        constraint = loan.is_funded() @ ErrorCode::NotFunded
    )]
    pub loan: Box<Account<'info, Loan>>,
    #[account(mut, token::mint = loan.loan_mint, token::authority = borrower)]
    pub borrower_tokens: Box<Account<'info, TokenAccount>>,
    // Any account of the lender is fine, so that a lender cannot block the
    // repayment by closing or giving away a certain one.
    #[account(mut, token::mint = loan.loan_mint, token::authority = loan.lender)]
    pub lender_tokens: Box<Account<'info, TokenAccount>>,
    #[account(mut, token::mint = loan.collateral_mint, token::authority = borrower)]
    pub borrower_collateral: Box<Account<'info, TokenAccount>>,
    #[account(mut, address = loan.vault_address(&loan.key()) @ ErrorCode::WrongVault)]
    pub vault: Box<Account<'info, TokenAccount>>,
    pub token_program: Program<'info, Token>,
}

/// Moves the repayment to the lender and the collateral to the borrower.
pub fn handle_repay(ctx: Context<Repay>) -> Result<()> {
    let now: i64 = Clock::get()?.unix_timestamp;
    require!(now <= ctx.accounts.loan.due_at, ErrorCode::Overdue);

    let transfer_accounts = Transfer {
        from: ctx.accounts.borrower_tokens.to_account_info(),
        to: ctx.accounts.lender_tokens.to_account_info(),
        authority: ctx.accounts.borrower.to_account_info(),
    };
    token::transfer(
        CpiContext::new(ctx.accounts.token_program.key(), transfer_accounts),
        ctx.accounts.loan.repayment,
    )?;

    empty_and_close_vault(
        &ctx.accounts.loan,
        &ctx.accounts.vault,
        &ctx.accounts.borrower_collateral,
        &ctx.accounts.token_program,
    )
}
