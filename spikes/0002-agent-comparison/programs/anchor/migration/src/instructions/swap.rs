//! `swap`: burns old tokens of a holder and pays new ones.
use anchor_lang::prelude::*;
use anchor_spl::{
    associated_token::get_associated_token_address,
    token::{self, Burn, Mint, Token, TokenAccount, Transfer},
};

use crate::{constants::MIGRATION_SEED, error::MigrationError, state::Migration};

/// Accounts of `swap`.
#[derive(Accounts)]
pub struct Swap<'info> {
    pub holder: Signer<'info>,
    #[account(
        seeds = [MIGRATION_SEED, migration.admin.as_ref(), &migration.id.to_le_bytes()],
        bump = migration.bump,
        has_one = old_mint
    )]
    pub migration: Box<Account<'info, Migration>>,
    #[account(mut)]
    pub old_mint: Box<Account<'info, Mint>>,
    #[account(mut, token::mint = old_mint, token::authority = holder)]
    pub holder_old: Box<Account<'info, TokenAccount>>,
    #[account(mut, token::mint = migration.new_mint, token::authority = holder)]
    pub holder_new: Box<Account<'info, TokenAccount>>,
    #[account(
        mut,
        address = get_associated_token_address(&migration.key(), &migration.new_mint)
    )]
    pub vault: Box<Account<'info, TokenAccount>>,
    pub token_program: Program<'info, Token>,
}

/// Exchanges `amount` old tokens.
pub fn handle_swap(ctx: Context<Swap>, amount: u64) -> Result<()> {
    let migration: &Migration = &ctx.accounts.migration;
    let now: i64 = Clock::get()?.unix_timestamp;
    require!(now < migration.ends_at, MigrationError::Ended);
    require!(!migration.paused, MigrationError::Paused);

    let payout: u64 = migration.payout(amount)?;

    let burn_accounts: Burn = Burn {
        mint: ctx.accounts.old_mint.to_account_info(),
        from: ctx.accounts.holder_old.to_account_info(),
        authority: ctx.accounts.holder.to_account_info(),
    };
    token::burn(
        CpiContext::new(ctx.accounts.token_program.key(), burn_accounts),
        amount,
    )?;

    let id_bytes: [u8; 8] = migration.id.to_le_bytes();
    let seeds: &[&[u8]] = &[
        MIGRATION_SEED,
        migration.admin.as_ref(),
        &id_bytes,
        &[migration.bump],
    ];
    let transfer_accounts: Transfer = Transfer {
        from: ctx.accounts.vault.to_account_info(),
        to: ctx.accounts.holder_new.to_account_info(),
        authority: ctx.accounts.migration.to_account_info(),
    };
    token::transfer(
        CpiContext::new_with_signer(
            ctx.accounts.token_program.key(),
            transfer_accounts,
            &[seeds],
        ),
        payout,
    )
}
