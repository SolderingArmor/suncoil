//! `post`: creates a bounty.

use anchor_lang::{prelude::*, system_program};

use crate::{
    error::BountyError,
    state::{Bounty, BOUNTY_SEED},
};

/// Accounts of `post`.
#[derive(Accounts)]
#[instruction(id: u64)]
pub struct Post<'info> {
    #[account(mut)]
    pub poster: Signer<'info>,
    /// CHECK: any address can be the judge; only its key is stored.
    pub judge: UncheckedAccount<'info>,
    #[account(
        init,
        payer = poster,
        space = 8 + Bounty::INIT_SPACE,
        seeds = [BOUNTY_SEED, poster.key().as_ref(), &id.to_le_bytes()],
        bump
    )]
    pub bounty: Account<'info, Bounty>,
    pub system_program: Program<'info, System>,
}

/// Stores the terms and moves the reward into the bounty.
pub fn handle_post(
    ctx: Context<Post>,
    id: u64,
    reward: u64,
    bond: u64,
    work_seconds: i64,
) -> Result<()> {
    require!(reward > 0, BountyError::RewardIsZero);
    require!(work_seconds > 0, BountyError::WorkTimeNotPositive);

    ctx.accounts.bounty.set_inner(Bounty {
        poster: ctx.accounts.poster.key(),
        judge: ctx.accounts.judge.key(),
        worker: Pubkey::default(),
        id,
        reward,
        bond,
        work_seconds,
        deadline: 0,
        bump: ctx.bumps.bounty,
    });

    let transfer = system_program::Transfer {
        from: ctx.accounts.poster.to_account_info(),
        to: ctx.accounts.bounty.to_account_info(),
    };

    system_program::transfer(CpiContext::new(system_program::ID, transfer), reward)
}
