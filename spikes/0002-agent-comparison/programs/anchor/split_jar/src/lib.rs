//! A tip jar that two people share.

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
pub mod split_jar {
    use super::*;

    /// Creates a jar; `partner_bps` is the partner's part of tips in 1/10000.
    pub fn open(ctx: Context<Open>, id: u64, partner_bps: u16) -> Result<()> {
        crate::instructions::open::handle_open(ctx, id, partner_bps)
    }

    /// Moves `amount` lamports from the tipper into the jar.
    pub fn tip(ctx: Context<Tip>, amount: u64) -> Result<()> {
        crate::instructions::tip::handle_tip(ctx, amount)
    }

    /// Pays the creator or the partner all that they are due.
    pub fn withdraw(ctx: Context<Withdraw>) -> Result<()> {
        crate::instructions::withdraw::handle_withdraw(ctx)
    }

    /// Changes the partner's part of later tips; both members sign.
    pub fn change_split(ctx: Context<ChangeSplit>, partner_bps: u16) -> Result<()> {
        crate::instructions::change_split::handle_change_split(ctx, partner_bps)
    }
}
