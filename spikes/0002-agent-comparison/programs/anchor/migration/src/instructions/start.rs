//! `start`: opens a migration.
use anchor_lang::prelude::*;
use anchor_spl::{
    associated_token::AssociatedToken,
    token::{Mint, Token, TokenAccount},
};

use crate::{constants::MIGRATION_SEED, error::MigrationError, state::Migration};

/// Accounts of `start`.
#[derive(Accounts)]
#[instruction(id: u64)]
pub struct Start<'info> {
    #[account(mut)]
    pub admin: Signer<'info>,
    pub old_mint: Box<Account<'info, Mint>>,
    #[account(constraint = new_mint.key() != old_mint.key() @ MigrationError::SameMint)]
    pub new_mint: Box<Account<'info, Mint>>,
    #[account(
        init,
        payer = admin,
        space = 8 + Migration::INIT_SPACE,
        seeds = [MIGRATION_SEED, admin.key().as_ref(), &id.to_le_bytes()],
        bump
    )]
    pub migration: Box<Account<'info, Migration>>,
    // Anybody can create this associated token account in advance; with a plain `init` that
    // would block the migration.
    #[account(
        init_if_needed,
        payer = admin,
        associated_token::mint = new_mint,
        associated_token::authority = migration,
        associated_token::token_program = token_program
    )]
    pub vault: Box<Account<'info, TokenAccount>>,
    pub token_program: Program<'info, Token>,
    pub associated_token_program: Program<'info, AssociatedToken>,
    pub system_program: Program<'info, System>,
}

/// Checks the terms and stores them.
pub fn handle_start(
    ctx: Context<Start>,
    id: u64,
    numerator: u64,
    denominator: u64,
    ends_at: i64,
) -> Result<()> {
    require!(numerator > 0, MigrationError::ZeroRatio);
    require!(denominator > 0, MigrationError::ZeroRatio);

    let now: i64 = Clock::get()?.unix_timestamp;
    require!(ends_at > now, MigrationError::EndNotInFuture);

    ctx.accounts.migration.set_inner(Migration {
        admin: ctx.accounts.admin.key(),
        id,
        old_mint: ctx.accounts.old_mint.key(),
        new_mint: ctx.accounts.new_mint.key(),
        numerator,
        denominator,
        ends_at,
        paused: false,
        bump: ctx.bumps.migration,
    });
    Ok(())
}
