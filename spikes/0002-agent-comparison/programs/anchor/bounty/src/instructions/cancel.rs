//! `cancel`: the poster withdraws a bounty that nobody has accepted.

use anchor_lang::prelude::*;

use crate::{
    error::BountyError,
    state::{Bounty, BOUNTY_SEED},
};

/// Accounts of `cancel`.
#[derive(Accounts)]
pub struct Cancel<'info> {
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

/// Checks that nobody has accepted; closing pays reward and storage to the poster.
pub fn handle_cancel(ctx: Context<Cancel>) -> Result<()> {
    require!(
        !ctx.accounts.bounty.is_accepted(),
        BountyError::AlreadyAccepted
    );

    Ok(())
}
