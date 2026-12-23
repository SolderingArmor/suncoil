//! `create_pool`: opens a pool for one mint.
use anchor_lang::prelude::*;
use anchor_spl::{
    associated_token::AssociatedToken,
    token::{Mint, Token, TokenAccount},
};

use crate::{constants::POOL_SEED, error::ErrorCode, state::Pool};

#[derive(Accounts)]
#[instruction(id: u64)]
pub struct CreatePool<'info> {
    #[account(mut)]
    pub creator: Signer<'info>,
    pub mint: Account<'info, Mint>,
    #[account(
        init,
        payer = creator,
        space = Pool::DISCRIMINATOR.len() + Pool::INIT_SPACE,
        seeds = [POOL_SEED, creator.key().as_ref(), &id.to_le_bytes()],
        bump
    )]
    pub pool: Account<'info, Pool>,
    // Anybody can create an associated token account for the pool in advance. `init` would let
    // them block the pool that way; an existing one is as good as a new one.
    #[account(
        init_if_needed,
        payer = creator,
        associated_token::mint = mint,
        associated_token::authority = pool,
        associated_token::token_program = token_program
    )]
    pub vault: Account<'info, TokenAccount>,
    pub token_program: Program<'info, Token>,
    pub associated_token_program: Program<'info, AssociatedToken>,
    pub system_program: Program<'info, System>,
}

/// Creates the pool and its token account.
pub fn handle_create_pool(ctx: Context<CreatePool>, id: u64, end_time: i64) -> Result<()> {
    let now: i64 = Clock::get()?.unix_timestamp;
    require!(end_time > now, ErrorCode::EndTimeNotInFuture);

    ctx.accounts.pool.set_inner(Pool {
        creator: ctx.accounts.creator.key(),
        id,
        mint: ctx.accounts.mint.key(),
        end_time,
        total: 0,
        earned_per_token: 0,
        bump: ctx.bumps.pool,
    });

    Ok(())
}
