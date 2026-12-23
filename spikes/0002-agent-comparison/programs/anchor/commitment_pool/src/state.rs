//! Accounts of the program and the arithmetic of penalties.
//!
//! `Pool::earned_per_token` is what one deposited base unit has earned since the pool was
//! created, as a fixed-point number with 64 fractional bits. A member remembers its value at
//! the last settlement; the difference times the deposit is what the member earned since.
//!
//! The value wraps around at 2^128 on purpose. It can grow without limit, because the same tokens
//! can join and leave again and again, and an overflow error would lock everybody's tokens.
//! Differences stay exact: a member's earnings lie in the vault, so they are below 2^64, and
//! therefore `difference * amount < 2^128` for every member (`amount` is at least 1).
use anchor_lang::prelude::*;

use crate::{constants::PENALTY_DIVISOR, error::ErrorCode};

/// Number of fractional bits of `earned_per_token`.
const FRACTION_BITS: u32 = 64;

/// Tokens locked until a date.
#[account]
#[derive(InitSpace)]
pub struct Pool {
    pub creator: Pubkey,
    pub id: u64,
    pub mint: Pubkey,
    pub end_time: i64,
    /// Deposits of the present members, without penalties.
    pub total: u64,
    /// Earnings of one base unit since the creation, 64.64 fixed point, wrapping.
    pub earned_per_token: u128,
    pub bump: u8,
}

/// The deposit of one person in one pool.
#[account]
#[derive(InitSpace)]
pub struct Member {
    pub pool: Pubkey,
    pub owner: Pubkey,
    /// Own deposits.
    pub amount: u64,
    /// Earnings up to the last settlement.
    pub earned: u64,
    /// `Pool::earned_per_token` at the last settlement.
    pub settled_earned_per_token: u128,
    pub bump: u8,
}

impl Pool {
    /// Adds a deposit. What the member has earned so far is settled first and kept.
    pub fn deposit(&mut self, member: &mut Member, amount: u64) -> Result<()> {
        member.settle(self.earned_per_token)?;
        member.amount = member
            .amount
            .checked_add(amount)
            .ok_or(ErrorCode::Overflow)?;
        self.total = self.total.checked_add(amount).ok_or(ErrorCode::Overflow)?;

        Ok(())
    }

    /// Removes a member before the end, shares the penalty among the others and
    /// returns the payout.
    pub fn withdraw_early(&mut self, member: &mut Member) -> Result<u64> {
        let full_payout: u64 = self.withdraw(member)?;

        // `total` no longer includes the one who leaves; every member has at least 1.
        if self.total == 0 {
            return Ok(full_payout);
        }

        let penalty: u64 = member.amount.div_ceil(PENALTY_DIVISOR);
        let earned_per_token: u128 =
            (u128::from(penalty) << FRACTION_BITS) / u128::from(self.total);
        self.earned_per_token = self.earned_per_token.wrapping_add(earned_per_token);

        full_payout
            .checked_sub(penalty)
            .ok_or_else(|| error!(ErrorCode::Overflow))
    }

    /// Removes a member and returns the deposit plus everything the member has earned.
    pub fn withdraw(&mut self, member: &mut Member) -> Result<u64> {
        member.settle(self.earned_per_token)?;
        self.total = self
            .total
            .checked_sub(member.amount)
            .ok_or(ErrorCode::Overflow)?;

        member
            .amount
            .checked_add(member.earned)
            .ok_or_else(|| error!(ErrorCode::Overflow))
    }
}

impl Member {
    /// Moves the earnings since the last settlement to `earned`, rounded down.
    fn settle(&mut self, earned_per_token: u128) -> Result<()> {
        let difference: u128 = earned_per_token.wrapping_sub(self.settled_earned_per_token);
        let product: u128 = difference
            .checked_mul(u128::from(self.amount))
            .ok_or(ErrorCode::Overflow)?;
        let newly_earned: u64 =
            u64::try_from(product >> FRACTION_BITS).map_err(|_| ErrorCode::Overflow)?;

        self.earned = self
            .earned
            .checked_add(newly_earned)
            .ok_or(ErrorCode::Overflow)?;
        self.settled_earned_per_token = earned_per_token;

        Ok(())
    }
}
