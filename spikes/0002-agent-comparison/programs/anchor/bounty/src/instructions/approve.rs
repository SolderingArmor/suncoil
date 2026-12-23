//! `approve`: the poster pays the worker.

use anchor_lang::prelude::*;

use crate::{
    error::BountyError,
    state::{Bounty, BOUNTY_SEED},
};

/// Accounts of `approve`.
#[derive(Accounts)]
pub struct Approve<'info> {
    #[account(mut)]
    pub poster: Signer<'info>,
    /// CHECK: must be the stored worker; it only receives lamports.
    #[account(mut)]
    pub worker: UncheckedAccount<'info>,
    #[account(
        mut,
        close = poster,
        seeds = [BOUNTY_SEED, bounty.poster.as_ref(), &bounty.id.to_le_bytes()],
        bump = bounty.bump,
        has_one = poster @ BountyError::WrongPoster,
        has_one = worker @ BountyError::WrongWorker
    )]
    pub bounty: Account<'info, Bounty>,
}

/// Pays reward and bond to the worker; closing pays the storage to the poster.
pub fn handle_approve(ctx: Context<Approve>) -> Result<()> {
    let bounty: &Account<Bounty> = &ctx.accounts.bounty;

    require!(bounty.is_accepted(), BountyError::NotAccepted);

    let total: u64 = bounty.total()?;

    bounty.sub_lamports(total)?;
    ctx.accounts.worker.add_lamports(total)?;

    Ok(())
}
