//! The account of a bounty.

use anchor_lang::prelude::*;

use crate::error::BountyError;

/// First seed of the address of every bounty.
#[constant]
pub const BOUNTY_SEED: &[u8] = b"bounty";

/// One bounty. The account also holds the reward and the bond.
#[account]
#[derive(InitSpace)]
pub struct Bounty {
    /// Who offers the reward.
    pub poster: Pubkey,
    /// Who may divide the money up to the deadline.
    pub judge: Pubkey,
    /// Who does the work; all zeros while nobody has accepted.
    pub worker: Pubkey,
    /// Number chosen by the poster, part of the address.
    pub id: u64,
    /// Lamports for the work.
    pub reward: u64,
    /// Lamports that the worker deposits.
    pub bond: u64,
    /// Time for the work, from the moment of acceptance.
    pub work_seconds: i64,
    /// Last second in which the judge can decide; 0 while nobody has accepted.
    pub deadline: i64,
    /// Bump of the address.
    pub bump: u8,
}

impl Bounty {
    /// Whether somebody has accepted. The zero address cannot sign, so it is never a worker.
    pub fn is_accepted(&self) -> bool {
        self.worker != Pubkey::default()
    }

    /// Reward and bond together: what the bounty holds after acceptance.
    pub fn total(&self) -> Result<u64> {
        let total: u64 = self
            .reward
            .checked_add(self.bond)
            .ok_or(BountyError::Overflow)?;

        Ok(total)
    }
}
