//! Accounts of the program.
use anchor_lang::prelude::*;

use crate::error::MigrationError;

/// An offer to exchange an old token for a new one at a fixed ratio.
#[account]
#[derive(InitSpace)]
pub struct Migration {
    pub admin: Pubkey,
    pub id: u64,
    pub old_mint: Pubkey,
    pub new_mint: Pubkey,
    pub numerator: u64,
    pub denominator: u64,
    pub ends_at: i64,
    pub paused: bool,
    /// Bump of this account's address.
    pub bump: u8,
}

impl Migration {
    /// New tokens for `amount` old ones, rounded down. Fails if that is 0 or does not fit into `u64`.
    pub fn payout(&self, amount: u64) -> Result<u64> {
        // The product of two u64 always fits into u128.
        let product: u128 = u128::from(amount) * u128::from(self.numerator);
        let quotient: u128 = product
            .checked_div(u128::from(self.denominator))
            .ok_or(MigrationError::ZeroRatio)?;
        let payout: u64 = u64::try_from(quotient).map_err(|_| MigrationError::PayoutOverflow)?;

        require!(payout > 0, MigrationError::ZeroPayout);
        Ok(payout)
    }
}
