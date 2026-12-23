//! Tokens for SOL, at a price that falls until somebody buys.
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
pub mod dutch_sale {
    use super::*;

    /// Puts `amount` tokens on sale. Prices are lamports for 1,000,000 base units.
    pub fn open(
        ctx: Context<Open>,
        id: u64,
        amount: u64,
        start_price: u64,
        end_price: u64,
        start_time: i64,
        end_time: i64,
    ) -> Result<()> {
        crate::instructions::open::handle_open(
            ctx,
            id,
            amount,
            start_price,
            end_price,
            start_time,
            end_time,
        )
    }

    /// Buys `amount` tokens at the current price, for at most `max_cost` lamports.
    pub fn buy(ctx: Context<Buy>, amount: u64, max_cost: u64) -> Result<()> {
        crate::instructions::buy::handle_buy(ctx, amount, max_cost)
    }

    /// Returns the tokens that are left to the seller and closes the sale.
    pub fn cancel(ctx: Context<Cancel>) -> Result<()> {
        crate::instructions::cancel::handle_cancel(ctx)
    }
}
