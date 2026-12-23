//! `join`: deposits tokens, also for a present member.
use anchor_lang::prelude::*;
use anchor_spl::token::{self, Token, TokenAccount, Transfer};

use crate::{
    constants::{MEMBER_SEED, POOL_SEED},
    error::ErrorCode,
    state::{Member, Pool},
};

#[derive(Accounts)]
pub struct Join<'info> {
    #[account(mut)]
    pub owner: Signer<'info>,
    #[account(
        mut,
        seeds = [POOL_SEED, pool.creator.as_ref(), &pool.id.to_le_bytes()],
        bump = pool.bump
    )]
    pub pool: Account<'info, Pool>,
    #[account(
        init_if_needed,
        payer = owner,
        space = Member::DISCRIMINATOR.len() + Member::INIT_SPACE,
        seeds = [MEMBER_SEED, pool.key().as_ref(), owner.key().as_ref()],
        bump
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
    pub system_program: Program<'info, System>,
}

/// Takes the deposit and adds it to the member and the pool.
pub fn handle_join(ctx: Context<Join>, amount: u64) -> Result<()> {
    let now: i64 = Clock::get()?.unix_timestamp;
    require!(now < ctx.accounts.pool.end_time, ErrorCode::PoolEnded);
    require!(amount > 0, ErrorCode::ZeroAmount);

    // The same values again for a present member. A new one has no deposit, so that
    // settling gives nothing for penalties of the past.
    let pool_key: Pubkey = ctx.accounts.pool.key();
    let member: &mut Member = &mut ctx.accounts.member;
    member.pool = pool_key;
    member.owner = ctx.accounts.owner.key();
    member.bump = ctx.bumps.member;

    ctx.accounts.pool.deposit(member, amount)?;

    let accounts = Transfer {
        from: ctx.accounts.owner_tokens.to_account_info(),
        to: ctx.accounts.vault.to_account_info(),
        authority: ctx.accounts.owner.to_account_info(),
    };
    token::transfer(CpiContext::new(token::ID, accounts), amount)
}
