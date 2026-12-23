//! People lock tokens until a date. Those who leave early pay those who stay.
pub mod constants;
pub mod error;
pub mod instructions;
pub mod state;

use anchor_lang::prelude::*;

pub use constants::*;
pub use instructions::*;
pub use state::*;

declare_id!("C7pvsRF6otsibY5Kb94LqL575Pk1cvP1juRyVz88W2Pw");

#[program]
pub mod commitment_pool {
    use super::*;

    /// Opens a pool that ends at `end_time`, which is in the future.
    pub fn create_pool(ctx: Context<CreatePool>, id: u64, end_time: i64) -> Result<()> {
        handle_create_pool(ctx, id, end_time)
    }

    /// Deposits tokens before the end. Joining again adds to the deposit.
    pub fn join(ctx: Context<Join>, amount: u64) -> Result<()> {
        handle_join(ctx, amount)
    }

    /// Leaves before the end, for a penalty of 10 % that the other members share.
    pub fn leave(ctx: Context<Exit>) -> Result<()> {
        handle_leave(ctx)
    }

    /// Takes the deposit and the earnings from the end on.
    pub fn finish(ctx: Context<Exit>) -> Result<()> {
        handle_finish(ctx)
    }
}
