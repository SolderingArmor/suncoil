//! `spend`

use anchor_lang::prelude::*;
use anchor_spl::token::{self, Token, TokenAccount, Transfer};

use crate::{
    constants::*,
    error::ErrorCode,
    state::{current_day, Spender, Treasury},
};

#[derive(Accounts)]
pub struct Spend<'info> {
    pub spender: Signer<'info>,
    #[account(
        seeds = [TREASURY_SEED, treasury.owner.as_ref(), &treasury.id.to_le_bytes()],
        bump = treasury.bump
    )]
    pub treasury: Account<'info, Treasury>,
    #[account(
        mut,
        seeds = [SPENDER_SEED, treasury.key().as_ref(), spender.key().as_ref()],
        bump = permission.bump
    )]
    pub permission: Account<'info, Spender>,
    #[account(
        mut,
        associated_token::mint = treasury.mint,
        associated_token::authority = treasury
    )]
    pub vault: Account<'info, TokenAccount>,
    #[account(
        mut,
        token::mint = treasury.mint,
        constraint = recipient_tokens.key() != vault.key() @ ErrorCode::PaymentToVault
    )]
    pub recipient_tokens: Account<'info, TokenAccount>,
    pub token_program: Program<'info, Token>,
}

pub fn handle_spend(ctx: Context<Spend>, amount: u64) -> Result<()> {
    require!(amount > 0, ErrorCode::ZeroAmount);

    let today: i64 = current_day()?;
    let permission: &mut Account<Spender> = &mut ctx.accounts.permission;
    let spent: u64 = permission
        .spent_on(today)
        .checked_add(amount)
        .ok_or(ErrorCode::DailyLimitExceeded)?;
    require!(
        spent <= permission.daily_limit,
        ErrorCode::DailyLimitExceeded
    );

    permission.day = today;
    permission.spent = spent;

    let treasury: &Account<Treasury> = &ctx.accounts.treasury;
    let id_bytes: [u8; 8] = treasury.id.to_le_bytes();
    let bump: [u8; 1] = [treasury.bump];
    let seeds: [&[u8]; 4] = [TREASURY_SEED, treasury.owner.as_ref(), &id_bytes, &bump];
    let transfer = Transfer {
        from: ctx.accounts.vault.to_account_info(),
        to: ctx.accounts.recipient_tokens.to_account_info(),
        authority: treasury.to_account_info(),
    };

    token::transfer(
        CpiContext::new_with_signer(ctx.accounts.token_program.key(), transfer, &[&seeds]),
        amount,
    )
}
