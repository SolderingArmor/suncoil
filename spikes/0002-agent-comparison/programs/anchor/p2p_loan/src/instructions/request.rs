//! `request`: a borrower asks for a loan and locks the collateral.

use anchor_lang::prelude::*;
use anchor_spl::{
    associated_token::AssociatedToken,
    token::{self, Mint, Token, TokenAccount, Transfer},
};

use crate::{constants::LOAN_SEED, error::ErrorCode, state::Loan};

/// Accounts of `request`.
#[derive(Accounts)]
#[instruction(id: u64)]
pub struct Request<'info> {
    #[account(mut)]
    pub borrower: Signer<'info>,
    pub collateral_mint: Box<Account<'info, Mint>>,
    #[account(constraint = loan_mint.key() != collateral_mint.key() @ ErrorCode::SameMint)]
    pub loan_mint: Box<Account<'info, Mint>>,
    #[account(
        init,
        payer = borrower,
        space = 8 + Loan::INIT_SPACE,
        seeds = [LOAN_SEED, borrower.key().as_ref(), &id.to_le_bytes()],
        bump
    )]
    pub loan: Box<Account<'info, Loan>>,
    #[account(mut, token::mint = collateral_mint, token::authority = borrower)]
    pub borrower_collateral: Box<Account<'info, TokenAccount>>,
    // `init` would let anybody block the request: everyone can create the
    // associated token account of any address in advance.
    #[account(
        init_if_needed,
        payer = borrower,
        associated_token::mint = collateral_mint,
        associated_token::authority = loan
    )]
    pub vault: Box<Account<'info, TokenAccount>>,
    pub token_program: Program<'info, Token>,
    pub associated_token_program: Program<'info, AssociatedToken>,
    pub system_program: Program<'info, System>,
}

/// Stores the terms of the loan and moves the collateral into the vault.
pub fn handle_request(
    ctx: Context<Request>,
    id: u64,
    collateral: u64,
    principal: u64,
    repayment: u64,
    duration: i64,
) -> Result<()> {
    // The id is one of the numbers that have to be more than 0.
    require!(id > 0, ErrorCode::NotPositive);
    require!(collateral > 0, ErrorCode::NotPositive);
    require!(principal > 0, ErrorCode::NotPositive);
    require!(duration > 0, ErrorCode::NotPositive);
    require!(repayment >= principal, ErrorCode::RepaymentTooSmall);

    ctx.accounts.loan.set_inner(Loan {
        borrower: ctx.accounts.borrower.key(),
        lender: Pubkey::default(),
        id,
        collateral_mint: ctx.accounts.collateral_mint.key(),
        loan_mint: ctx.accounts.loan_mint.key(),
        collateral,
        principal,
        repayment,
        duration,
        due_at: 0,
        bump: ctx.bumps.loan,
    });

    let transfer_accounts = Transfer {
        from: ctx.accounts.borrower_collateral.to_account_info(),
        to: ctx.accounts.vault.to_account_info(),
        authority: ctx.accounts.borrower.to_account_info(),
    };
    token::transfer(
        CpiContext::new(ctx.accounts.token_program.key(), transfer_accounts),
        collateral,
    )
}
