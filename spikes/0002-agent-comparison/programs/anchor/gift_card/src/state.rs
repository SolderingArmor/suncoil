//! Accounts of the program.

use anchor_lang::prelude::*;

use crate::error::ErrorCode;

/// SOL that `recipient` can spend up to and including `expires_at`.
///
/// The account always holds at least `balance` lamports on top of the
/// lamports for its storage. SOL that somebody sends to the address without
/// `top_up` is not part of `balance`; the issuer gets it with the refund.
#[account]
#[derive(InitSpace)]
pub struct GiftCard {
    pub issuer: Pubkey,
    pub recipient: Pubkey,
    pub id: u64,
    pub balance: u64,
    pub expires_at: i64,
    pub bump: u8,
}

impl GiftCard {
    /// Fails after the last second in which the card can be used.
    pub fn require_usable(&self) -> Result<()> {
        let now: i64 = Clock::get()?.unix_timestamp;
        require!(now <= self.expires_at, ErrorCode::Expired);
        Ok(())
    }
}
