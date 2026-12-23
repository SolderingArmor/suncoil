//! `fund`: a lender pays out the principal.

use anchor_lang::prelude::*;
use anchor_spl::token::{self, Token, TokenAccount, Transfer};

use crate::{constants::LOAN_SEED, error::ErrorCode, state::Loan};

/// Accounts of `fund`.
#[derive(Accounts)]
pub struct Fund<'info> {
    pub lender: Signer<'info>,
    #[account(
        mut,
        seeds = [LOAN_SEED, loan.borrower.as_ref(), &loan.id.to_le_bytes()],
        bump = loan.bump,
        constraint = !loan.is_funded() @ ErrorCode::AlreadyFunded
    )]
    pub loan: Box<Account<'info, Loan>>,
    #[account(mut, token::mint = loan.loan_mint, token::authority = lender)]
    pub lender_tokens: Box<Account<'info, TokenAccount>>,
    #[account(mut, token::mint = loan.loan_mint, token::authority = loan.borrower)]
    pub borrower_tokens: Box<Account<'info, TokenAccount>>,
    pub token_program: Program<'info, Token>,
}

/// Records the lender and the due time, and moves the principal to the borrower.
pub fn handle_fund(ctx: Context<Fund>) -> Result<()> {
    let now: i64 = Clock::get()?.unix_timestamp;
    let loan: &mut Account<Loan> = &mut ctx.accounts.loan;

    loan.lender = ctx.accounts.lender.key();
    loan.due_at = now
        .checked_add(loan.duration)
        .ok_or(ErrorCode::DueTimeOverflow)?;

    let transfer_accounts = Transfer {
        from: ctx.accounts.lender_tokens.to_account_info(),
        to: ctx.accounts.borrower_tokens.to_account_info(),
        authority: ctx.accounts.lender.to_account_info(),
    };
    token::transfer(
        CpiContext::new(ctx.accounts.token_program.key(), transfer_accounts),
        ctx.accounts.loan.principal,
    )
}
