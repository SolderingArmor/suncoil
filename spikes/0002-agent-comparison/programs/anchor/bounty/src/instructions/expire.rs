//! `expire`: the poster takes everything after the deadline.

use anchor_lang::prelude::*;

use crate::{
    error::BountyError,
    state::{Bounty, BOUNTY_SEED},
};

/// Accounts of `expire`.
#[derive(Accounts)]
pub struct Expire<'info> {
    #[account(mut)]
    pub poster: Signer<'info>,
    #[account(
        mut,
        close = poster,
        seeds = [BOUNTY_SEED, bounty.poster.as_ref(), &bounty.id.to_le_bytes()],
        bump = bounty.bump,
        has_one = poster @ BountyError::WrongPoster
    )]
    pub bounty: Account<'info, Bounty>,
}

/// Checks the time; closing pays reward, bond and storage to the poster.
pub fn handle_expire(ctx: Context<Expire>) -> Result<()> {
    let bounty: &Account<Bounty> = &ctx.accounts.bounty;

    require!(bounty.is_accepted(), BountyError::NotAccepted);

    let now: i64 = Clock::get()?.unix_timestamp;
    require!(now > bounty.deadline, BountyError::DeadlineNotPassed);

    Ok(())
}
