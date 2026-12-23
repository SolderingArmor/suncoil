//! `leave` and `finish`: pay a member and close the member account.
use anchor_lang::prelude::*;
use anchor_spl::token::{self, Token, TokenAccount, Transfer};

use crate::{
    constants::{MEMBER_SEED, POOL_SEED},
    error::ErrorCode,
    state::{Member, Pool},
};

/// Accounts of both `leave` and `finish`.
#[derive(Accounts)]
pub struct Exit<'info> {
    #[account(mut)]
    pub owner: Signer<'info>,
    #[account(
        mut,
        seeds = [POOL_SEED, pool.creator.as_ref(), &pool.id.to_le_bytes()],
        bump = pool.bump
    )]
    pub pool: Account<'info, Pool>,
    #[account(
        mut,
        close = owner,
        seeds = [MEMBER_SEED, pool.key().as_ref(), owner.key().as_ref()],
        bump = member.bump,
        has_one = pool,
        has_one = owner
    )]
    pub member: Account<'info, Member>,
    #[account(mut, token::mint = pool.mint, token::authority = owner)]
    pub owner_tokens: Account<'info, TokenAccount>,
    #[account(
        mut,
        associated_token::mint = pool.mint,
        associated_token::authority = pool,
        associated_token::token_program = token_program
    )]
    pub vault: Account<'info, TokenAccount>,
    pub token_program: Program<'info, Token>,
}

impl<'info> Exit<'info> {
    /// Pays tokens of the pool to the owner.
    fn pay(&self, amount: u64) -> Result<()> {
        let id_bytes: [u8; 8] = self.pool.id.to_le_bytes();
        let seeds: &[&[u8]] = &[
            POOL_SEED,
            self.pool.creator.as_ref(),
            &id_bytes,
            &[self.pool.bump],
        ];
        let accounts = Transfer {
            from: self.vault.to_account_info(),
            to: self.owner_tokens.to_account_info(),
            authority: self.pool.to_account_info(),
        };

        token::transfer(
            CpiContext::new_with_signer(token::ID, accounts, &[seeds]),
            amount,
        )
    }
}

/// Before the end: pays the deposit less the penalty, plus the earnings.
pub fn handle_leave(ctx: Context<Exit>) -> Result<()> {
    let now: i64 = Clock::get()?.unix_timestamp;
    require!(now < ctx.accounts.pool.end_time, ErrorCode::PoolEnded);

    let payout: u64 = ctx.accounts.pool.withdraw_early(&mut ctx.accounts.member)?;
    ctx.accounts.pay(payout)
}

/// From the end on: pays the deposit plus the earnings.
pub fn handle_finish(ctx: Context<Exit>) -> Result<()> {
    let now: i64 = Clock::get()?.unix_timestamp;
    require!(now >= ctx.accounts.pool.end_time, ErrorCode::PoolNotEnded);

    let payout: u64 = ctx.accounts.pool.withdraw(&mut ctx.accounts.member)?;
    ctx.accounts.pay(payout)
}
