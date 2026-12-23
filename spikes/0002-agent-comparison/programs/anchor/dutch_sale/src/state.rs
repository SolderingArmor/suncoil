//! Account types of the program and the price calculation.
use anchor_lang::prelude::*;

use crate::{constants::PRICE_UNIT, error::SaleError};

/// Tokens on sale at a price that falls over time.
#[account]
#[derive(InitSpace, Debug)]
pub struct Sale {
    /// Gets the lamports, and may cancel the sale.
    pub seller: Pubkey,
    /// Chosen by the seller, distinguishes their sales.
    pub id: u64,
    /// Mint of the tokens on sale.
    pub mint: Pubkey,
    /// Lamports for `PRICE_UNIT` base units at `start_time`.
    pub start_price: u64,
    /// Lamports for `PRICE_UNIT` base units from `end_time` on.
    pub end_price: u64,
    /// Unix time at which buying becomes possible.
    pub start_time: i64,
    /// Unix time at which the price stops falling.
    pub end_time: i64,
    /// Base units that are not sold yet.
    pub remaining: u64,
    /// Bump of the address of this account.
    pub bump: u8,
}

impl Sale {
    /// Price at `now`, in lamports for `PRICE_UNIT` base units.
    pub fn price_at(&self, now: i64) -> Result<u64> {
        require!(now >= self.start_time, SaleError::NotStarted);

        if now >= self.end_time {
            return Ok(self.end_price);
        }

        // The differences are not negative and fit into 64 bits, so the
        // product fits into 128 bits.
        let elapsed: u128 = u128::from(now.abs_diff(self.start_time));
        let duration: u128 = u128::from(self.end_time.abs_diff(self.start_time));
        let price_range: u64 = self.start_price - self.end_price;
        let discount: u128 = u128::from(price_range) * elapsed / duration;

        // elapsed < duration, so the discount is at most price_range.
        Ok(self.start_price - discount as u64)
    }

    /// Lamports for `amount` base units at `now`, rounded up.
    pub fn cost_at(&self, amount: u64, now: i64) -> Result<u64> {
        let price: u64 = self.price_at(now)?;
        let product: u128 = u128::from(amount) * u128::from(price);
        let cost: u128 = product.div_ceil(u128::from(PRICE_UNIT));

        u64::try_from(cost).map_err(|_| error!(SaleError::CostOverflow))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sale(start_price: u64, end_price: u64, start_time: i64, end_time: i64) -> Sale {
        Sale {
            seller: Pubkey::default(),
            id: 0,
            mint: Pubkey::default(),
            start_price,
            end_price,
            start_time,
            end_time,
            remaining: u64::MAX,
            bump: 0,
        }
    }

    #[test]
    fn price_falls_with_discount_rounded_down() {
        let sale = sale(100, 90, 1000, 1003);

        assert!(sale.price_at(999).is_err());
        assert_eq!(sale.price_at(1000).unwrap(), 100);
        assert_eq!(sale.price_at(1001).unwrap(), 97);
        assert_eq!(sale.price_at(1002).unwrap(), 94);
        assert_eq!(sale.price_at(1003).unwrap(), 90);
        assert_eq!(sale.price_at(i64::MAX).unwrap(), 90);
    }

    #[test]
    fn extreme_values_do_not_overflow() {
        let sale = sale(u64::MAX, 1, i64::MIN, i64::MAX);

        assert_eq!(sale.price_at(i64::MIN).unwrap(), u64::MAX);
        assert_eq!(sale.price_at(i64::MAX - 1).unwrap(), 2);
        assert_eq!(sale.price_at(i64::MAX).unwrap(), 1);

        assert_eq!(sale.cost_at(1_000_000, i64::MIN).unwrap(), u64::MAX);
        assert!(sale.cost_at(1_000_001, i64::MIN).is_err());
        assert!(sale.cost_at(u64::MAX, i64::MIN).is_err());
    }

    #[test]
    fn cost_is_rounded_up() {
        let sale = sale(3, 1, 0, 10);

        assert_eq!(sale.cost_at(1, 0).unwrap(), 1);
        assert_eq!(sale.cost_at(333_333, 0).unwrap(), 1);
        assert_eq!(sale.cost_at(333_334, 0).unwrap(), 2);
        assert_eq!(sale.cost_at(1_000_000, 0).unwrap(), 3);
        assert_eq!(sale.cost_at(u64::MAX, 10).unwrap(), u64::MAX / 1_000_000 + 1);
    }
}
