//! Bounty: a reward for work, with a bond of the worker and a judge.
//!
//! The bounty account itself holds the lamports: the SOL for its storage, the
//! reward and, after somebody accepted, the bond.

pub mod error;
pub mod instructions;
pub mod state;

use anchor_lang::prelude::*;

pub use error::*;
pub use instructions::*;
pub use state::*;

declare_id!("C7pvsRF6otsibY5Kb94LqL575Pk1cvP1juRyVz88W2Pw");

#[program]
pub mod bounty {
    use super::*;

    /// Creates a bounty and moves the reward into it.
    pub fn post(
        ctx: Context<Post>,
        id: u64,
        reward: u64,
        bond: u64,
        work_seconds: i64,
    ) -> Result<()> {
        instructions::post::handle_post(ctx, id, reward, bond, work_seconds)
    }

    /// Takes the work: moves the bond into the bounty and starts the time.
    pub fn accept(ctx: Context<Accept>) -> Result<()> {
        instructions::accept::handle_accept(ctx)
    }

    /// The poster is satisfied: the worker gets reward and bond.
    pub fn approve(ctx: Context<Approve>) -> Result<()> {
        instructions::approve::handle_approve(ctx)
    }

    /// The judge divides reward and bond, up to and including the deadline.
    pub fn decide(ctx: Context<Decide>, worker_part: u64) -> Result<()> {
        instructions::decide::handle_decide(ctx, worker_part)
    }

    /// After the deadline, the poster gets reward and bond.
    pub fn expire(ctx: Context<Expire>) -> Result<()> {
        instructions::expire::handle_expire(ctx)
    }

    /// While nobody has accepted, the poster gets the reward back.
    pub fn cancel(ctx: Context<Cancel>) -> Result<()> {
        instructions::cancel::handle_cancel(ctx)
    }
}
