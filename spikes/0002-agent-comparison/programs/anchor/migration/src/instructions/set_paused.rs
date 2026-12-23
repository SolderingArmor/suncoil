//! `set_paused`: stops and resumes swaps.
use anchor_lang::prelude::*;

use crate::{constants::MIGRATION_SEED, state::Migration};

/// Accounts of `set_paused`.
#[derive(Accounts)]
pub struct SetPaused<'info> {
    pub admin: Signer<'info>,
    #[account(
        mut,
        seeds = [MIGRATION_SEED, admin.key().as_ref(), &migration.id.to_le_bytes()],
        bump = migration.bump,
        has_one = admin
    )]
    pub migration: Account<'info, Migration>,
}

/// Stores whether swaps are paused.
pub fn handle_set_paused(ctx: Context<SetPaused>, paused: bool) -> Result<()> {
    ctx.accounts.migration.paused = paused;
    Ok(())
}
