//! Gift cards: SOL that one person can spend until a date.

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
pub mod gift_card {
    use super::*;

    /// Moves `amount` lamports from the issuer into a new card.
    pub fn create(ctx: Context<Create>, id: u64, amount: u64, expires_at: i64) -> Result<()> {
        crate::instructions::create::handle_create(ctx, id, amount, expires_at)
    }

    /// Adds `amount` lamports to a card that has not expired. Anybody can do it.
    pub fn top_up(ctx: Context<TopUp>, amount: u64) -> Result<()> {
        crate::instructions::top_up::handle_top_up(ctx, amount)
    }

    /// Pays `amount` lamports from a card that has not expired to a shop.
    pub fn spend(ctx: Context<Spend>, amount: u64) -> Result<()> {
        crate::instructions::spend::handle_spend(ctx, amount)
    }

    /// Closes an expired card. The issuer gets everything that is left.
    pub fn refund(ctx: Context<Refund>) -> Result<()> {
        crate::instructions::refund::handle_refund(ctx)
    }
}
