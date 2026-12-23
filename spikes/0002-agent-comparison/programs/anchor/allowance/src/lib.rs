//! A treasury whose owner lets others spend a little every day.

pub mod constants;
pub mod error;
pub mod instructions;
pub mod removed;
pub mod state;

use anchor_lang::prelude::*;

pub use constants::*;
pub use instructions::*;
pub use state::*;

declare_id!("C7pvsRF6otsibY5Kb94LqL575Pk1cvP1juRyVz88W2Pw");

#[program]
pub mod allowance {
    use super::*;

    /// Creates a treasury for tokens of `mint`, and its token account.
    pub fn create_treasury(ctx: Context<CreateTreasury>, id: u64) -> Result<()> {
        crate::instructions::create_treasury::handle_create_treasury(ctx, id)
    }

    /// Lets `spender` spend up to `daily_limit` a day, or changes the limit.
    pub fn set_spender(ctx: Context<SetSpender>, daily_limit: u64) -> Result<()> {
        crate::instructions::set_spender::handle_set_spender(ctx, daily_limit)
    }

    /// Takes the permission away and closes its account.
    pub fn remove_spender(ctx: Context<RemoveSpender>) -> Result<()> {
        crate::instructions::remove_spender::handle_remove_spender(ctx)
    }

    /// Pays tokens to anybody, within the daily limit of the spender.
    pub fn spend(ctx: Context<Spend>, amount: u64) -> Result<()> {
        crate::instructions::spend::handle_spend(ctx, amount)
    }

    /// Pays any amount to the owner.
    pub fn withdraw(ctx: Context<Withdraw>, amount: u64) -> Result<()> {
        crate::instructions::withdraw::handle_withdraw(ctx, amount)
    }
}
