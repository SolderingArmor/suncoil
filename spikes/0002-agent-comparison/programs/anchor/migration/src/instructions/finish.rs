//! `finish`: returns the rest to the admin and closes the migration.
use anchor_lang::prelude::*;
use anchor_spl::{
    associated_token::get_associated_token_address,
    token::{self, CloseAccount, Token, TokenAccount, Transfer},
};

use crate::{constants::MIGRATION_SEED, error::MigrationError, state::Migration};

/// Accounts of `finish`.
#[derive(Accounts)]
pub struct Finish<'info> {
    #[account(mut)]
    pub admin: Signer<'info>,
    #[account(
        mut,
        close = admin,
        seeds = [MIGRATION_SEED, admin.key().as_ref(), &migration.id.to_le_bytes()],
        bump = migration.bump,
        has_one = admin
    )]
    pub migration: Box<Account<'info, Migration>>,
    #[account(mut, token::mint = migration.new_mint, token::authority = admin)]
    pub admin_new: Box<Account<'info, TokenAccount>>,
    #[account(
        mut,
        address = get_associated_token_address(&migration.key(), &migration.new_mint)
    )]
    pub vault: Box<Account<'info, TokenAccount>>,
    pub token_program: Program<'info, Token>,
}

/// Pays out the vault and closes it; Anchor closes the migration afterwards.
pub fn handle_finish(ctx: Context<Finish>) -> Result<()> {
    let migration: &Migration = &ctx.accounts.migration;
    let now: i64 = Clock::get()?.unix_timestamp;
    require!(now >= migration.ends_at, MigrationError::NotEnded);

    let id_bytes: [u8; 8] = migration.id.to_le_bytes();
    let seeds: &[&[u8]] = &[
        MIGRATION_SEED,
        migration.admin.as_ref(),
        &id_bytes,
        &[migration.bump],
    ];

    // Without this check a frozen account would make even an empty migration impossible to close.
    let rest: u64 = ctx.accounts.vault.amount;
    if rest > 0 {
        let transfer_accounts: Transfer = Transfer {
            from: ctx.accounts.vault.to_account_info(),
            to: ctx.accounts.admin_new.to_account_info(),
            authority: ctx.accounts.migration.to_account_info(),
        };
        token::transfer(
            CpiContext::new_with_signer(
                ctx.accounts.token_program.key(),
                transfer_accounts,
                &[seeds],
            ),
            rest,
        )?;
    }

    let close_accounts: CloseAccount = CloseAccount {
        account: ctx.accounts.vault.to_account_info(),
        destination: ctx.accounts.admin.to_account_info(),
        authority: ctx.accounts.migration.to_account_info(),
    };
    token::close_account(CpiContext::new_with_signer(
        ctx.accounts.token_program.key(),
        close_accounts,
        &[seeds],
    ))
}
