//! The state account and its bookkeeping.

use anchor_lang::prelude::*;

use crate::{constants::MAX_BPS, error::ErrorCode};

/// A tip jar. It holds its rent plus at least `creator_due + partner_due` lamports.
#[account]
#[derive(InitSpace)]
pub struct Jar {
    pub creator: Pubkey,
    pub partner: Pubkey,
    pub id: u64,
    pub partner_bps: u16,
    pub creator_due: u64,
    pub partner_due: u64,
    pub bump: u8,
}

impl Jar {
    /// Sets the partner's part of later tips.
    pub fn set_split(&mut self, partner_bps: u16) -> Result<()> {
        require_gte!(MAX_BPS, partner_bps, ErrorCode::InvalidSplit);

        self.partner_bps = partner_bps;
        Ok(())
    }

    /// Credits a tip: the partner's part is rounded down, the creator is due the rest.
    pub fn credit(&mut self, amount: u64) -> Result<()> {
        // u128, because amount * bps can be more than a u64.
        let scaled_amount: u128 = u128::from(amount) * u128::from(self.partner_bps);
        let partner_part: u64 = u64::try_from(scaled_amount / u128::from(MAX_BPS))
            .map_err(|_| error!(ErrorCode::AmountOutOfRange))?;
        let creator_part: u64 = amount
            .checked_sub(partner_part)
            .ok_or(ErrorCode::AmountOutOfRange)?;

        self.partner_due = self
            .partner_due
            .checked_add(partner_part)
            .ok_or(ErrorCode::AmountOutOfRange)?;
        self.creator_due = self
            .creator_due
            .checked_add(creator_part)
            .ok_or(ErrorCode::AmountOutOfRange)?;
        Ok(())
    }

    /// Sets what `member` is due to zero and returns what it was.
    pub fn take_due(&mut self, member: &Pubkey) -> Result<u64> {
        let due: &mut u64 = if *member == self.creator {
            &mut self.creator_due
        } else if *member == self.partner {
            &mut self.partner_due
        } else {
            return err!(ErrorCode::NotMember);
        };
        require_gt!(*due, 0, ErrorCode::NothingDue);

        Ok(std::mem::take(due))
    }
}
