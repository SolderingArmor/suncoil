//! Accounts that the program stores.

use anchor_lang::prelude::*;

use crate::error::ErrorCode;

/// A sale that happens only if at least `min_units` are ordered.
#[account]
#[derive(InitSpace)]
pub struct Sale {
    pub seller: Pubkey,
    pub id: u64,
    pub mint: Pubkey,
    /// Price of one unit in base units of the token.
    pub unit_price: u64,
    pub min_units: u64,
    pub max_units: u64,
    /// Units ordered until the deadline. Refunds do not change it.
    pub units: u64,
    /// Orders are accepted before this time, claims and refunds from it on.
    pub deadline: i64,
    pub claimed: bool,
    pub bump: u8,
}

impl Sale {
    /// Price of `units` units in base units of the token.
    pub fn price_of(&self, units: u64) -> Result<u64> {
        let price: u64 = units
            .checked_mul(self.unit_price)
            .ok_or(ErrorCode::AmountOverflow)?;

        Ok(price)
    }
}

/// All units that one buyer ordered in one sale.
#[account]
#[derive(InitSpace)]
pub struct Order {
    pub sale: Pubkey,
    pub buyer: Pubkey,
    pub units: u64,
    pub bump: u8,
}
