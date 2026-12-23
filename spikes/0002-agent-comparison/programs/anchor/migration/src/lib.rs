//! Holders exchange an old token for a new one at a fixed ratio.
pub mod constants;
pub mod error;
pub mod instructions;
pub mod state;

use anchor_lang::prelude::*;

pub use constants::*;
pub use instructions::*;

declare_id!("C7pvsRF6otsibY5Kb94LqL575Pk1cvP1juRyVz88W2Pw");

#[program]
pub mod migration {
    use super::*;

    /// Opens a migration. The admin then fills the vault with an ordinary token transfer.
    pub fn start(
        ctx: Context<Start>,
        id: u64,
        numerator: u64,
        denominator: u64,
        ends_at: i64,
    ) -> Result<()> {
        crate::instructions::start::handle_start(ctx, id, numerator, denominator, ends_at)
    }

    /// Burns `amount` old tokens of the holder and pays `amount * numerator / denominator` new ones.
    pub fn swap(ctx: Context<Swap>, amount: u64) -> Result<()> {
        crate::instructions::swap::handle_swap(ctx, amount)
    }

    /// Stops or resumes swaps.
    pub fn set_paused(ctx: Context<SetPaused>, paused: bool) -> Result<()> {
        crate::instructions::set_paused::handle_set_paused(ctx, paused)
    }

    /// Returns the new tokens that are left to the admin and closes the vault and the migration.
    pub fn finish(ctx: Context<Finish>) -> Result<()> {
        crate::instructions::finish::handle_finish(ctx)
    }
}
