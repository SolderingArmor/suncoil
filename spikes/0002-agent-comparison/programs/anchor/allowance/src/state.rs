//! Accounts of the program.

use anchor_lang::prelude::*;

use crate::{constants::*, removed::RECORD_SIZE};

/// A treasury. Its tokens are in its associated token account.
///
/// Behind these fields the account holds records of removed spenders, see `removed.rs`.
#[account]
#[derive(InitSpace)]
pub struct Treasury {
    pub owner: Pubkey,
    pub id: u64,
    pub mint: Pubkey,
    pub bump: u8,
}

impl Treasury {
    /// Bytes of the discriminator and the fields; the records of removed spenders start here.
    pub const FIELDS_SIZE: usize = 8 + Treasury::INIT_SPACE;

    /// Bytes of a new account.
    pub const INITIAL_SIZE: usize = Self::FIELDS_SIZE + INITIAL_REMOVED_RECORDS * RECORD_SIZE;
}

/// The permission of one person to spend from one treasury.
#[account]
#[derive(InitSpace)]
pub struct Spender {
    pub treasury: Pubkey,
    pub spender: Pubkey,
    pub daily_limit: u64,
    /// The day that `spent` belongs to.
    pub day: i64,
    pub spent: u64,
    pub bump: u8,
}

impl Spender {
    /// What was spent on the day `today`.
    pub fn spent_on(&self, today: i64) -> u64 {
        if self.day == today {
            self.spent
        } else {
            0
        }
    }
}

/// The current day: Unix time divided by the length of a day, rounded down.
pub fn current_day() -> Result<i64> {
    let now: i64 = Clock::get()?.unix_timestamp;
    Ok(now.div_euclid(SECONDS_PER_DAY))
}
