//! `accept`: somebody takes the work.

use anchor_lang::{prelude::*, system_program};

use crate::{
    error::BountyError,
    state::{Bounty, BOUNTY_SEED},
};

/// Accounts of `accept`.
#[derive(Accounts)]
pub struct Accept<'info> {
    #[account(mut)]
    pub worker: Signer<'info>,
    #[account(
        mut,
        seeds = [BOUNTY_SEED, bounty.poster.as_ref(), &bounty.id.to_le_bytes()],
        bump = bounty.bump
    )]
    pub bounty: Account<'info, Bounty>,
    pub system_program: Program<'info, System>,
}

/// Stores the worker and the deadline and moves the bond into the bounty.
pub fn handle_accept(ctx: Context<Accept>) -> Result<()> {
    let worker: Pubkey = ctx.accounts.worker.key();
    let bounty: &mut Account<Bounty> = &mut ctx.accounts.bounty;

    require!(!bounty.is_accepted(), BountyError::AlreadyAccepted);
    require_keys_neq!(worker, bounty.poster, BountyError::PosterCannotBeWorker);

    let now: i64 = Clock::get()?.unix_timestamp;
    let deadline: i64 = now
        .checked_add(bounty.work_seconds)
        .ok_or(BountyError::Overflow)?;

    bounty.worker = worker;
    bounty.deadline = deadline;

    let transfer = system_program::Transfer {
        from: ctx.accounts.worker.to_account_info(),
        to: ctx.accounts.bounty.to_account_info(),
    };

    system_program::transfer(
        CpiContext::new(system_program::ID, transfer),
        ctx.accounts.bounty.bond,
    )
}
