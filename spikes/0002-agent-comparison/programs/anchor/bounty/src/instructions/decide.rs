//! `decide`: the judge divides the money.

use anchor_lang::prelude::*;

use crate::{
    error::BountyError,
    state::{Bounty, BOUNTY_SEED},
};

/// Accounts of `decide`.
#[derive(Accounts)]
pub struct Decide<'info> {
    pub judge: Signer<'info>,
    /// CHECK: must be the stored poster; it only receives lamports.
    #[account(mut)]
    pub poster: UncheckedAccount<'info>,
    /// CHECK: must be the stored worker; it only receives lamports.
    #[account(mut)]
    pub worker: UncheckedAccount<'info>,
    #[account(
        mut,
        close = poster,
        seeds = [BOUNTY_SEED, bounty.poster.as_ref(), &bounty.id.to_le_bytes()],
        bump = bounty.bump,
        has_one = judge @ BountyError::WrongJudge,
        has_one = poster @ BountyError::WrongPoster,
        has_one = worker @ BountyError::WrongWorker
    )]
    pub bounty: Account<'info, Bounty>,
}

/// Pays `worker_part` to the worker; closing pays the rest and the storage to the poster.
pub fn handle_decide(ctx: Context<Decide>, worker_part: u64) -> Result<()> {
    let bounty: &Account<Bounty> = &ctx.accounts.bounty;

    require!(bounty.is_accepted(), BountyError::NotAccepted);

    let now: i64 = Clock::get()?.unix_timestamp;
    require!(now <= bounty.deadline, BountyError::DeadlinePassed);
    require!(worker_part <= bounty.total()?, BountyError::PartTooLarge);

    bounty.sub_lamports(worker_part)?;
    ctx.accounts.worker.add_lamports(worker_part)?;

    Ok(())
}
