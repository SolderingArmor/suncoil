//! Group buy: a sale that happens only if enough units are ordered.
//!
//! Buyers pay into the vault of the sale before the deadline. From the deadline
//! on, either the seller claims everything (enough units) or every buyer gets
//! their own payment back (too few units).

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
pub mod group_buy {
    use super::*;

    /// Opens a sale and creates its vault.
    pub fn open_sale(
        ctx: Context<OpenSale>,
        id: u64,
        unit_price: u64,
        min_units: u64,
        max_units: u64,
        deadline: i64,
    ) -> Result<()> {
        crate::instructions::open_sale::handle_open_sale(
            ctx, id, unit_price, min_units, max_units, deadline,
        )
    }

    /// Orders units and pays for them. Ordering again adds to the order.
    pub fn order(ctx: Context<PlaceOrder>, units: u64) -> Result<()> {
        crate::instructions::order::handle_order(ctx, units)
    }

    /// Pays the seller of a successful sale, once.
    pub fn claim(ctx: Context<Claim>) -> Result<()> {
        crate::instructions::claim::handle_claim(ctx)
    }

    /// Pays a buyer of a failed sale back and closes the order.
    pub fn refund(ctx: Context<Refund>) -> Result<()> {
        crate::instructions::refund::handle_refund(ctx)
    }
}
