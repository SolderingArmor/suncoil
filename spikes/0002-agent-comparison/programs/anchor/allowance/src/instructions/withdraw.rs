//! `withdraw`

use anchor_lang::prelude::*;
use anchor_spl::token::{self, Token, TokenAccount, Transfer};

use crate::{constants::*, error::ErrorCode, state::Treasury};

#[derive(Accounts)]
pub struct Withdraw<'info> {
    pub owner: Signer<'info>,
    #[account(
        has_one = owner @ ErrorCode::NotTheOwner,
        seeds = [TREASURY_SEED, treasury.owner.as_ref(), &treasury.id.to_le_bytes()],
        bump = treasury.bump
    )]
    pub treasury: Account<'info, Treasury>,
    #[account(
        mut,
        associated_token::mint = treasury.mint,
        associated_token::authority = treasury
    )]
    pub vault: Account<'info, TokenAccount>,
    #[account(mut, token::mint = treasury.mint, token::authority = owner)]
    pub owner_tokens: Account<'info, TokenAccount>,
    pub token_program: Program<'info, Token>,
}

pub fn handle_withdraw(ctx: Context<Withdraw>, amount: u64) -> Result<()> {
    let treasury: &Account<Treasury> = &ctx.accounts.treasury;
    let id_bytes: [u8; 8] = treasury.id.to_le_bytes();
    let bump: [u8; 1] = [treasury.bump];
    let seeds: [&[u8]; 4] = [TREASURY_SEED, treasury.owner.as_ref(), &id_bytes, &bump];
    let transfer = Transfer {
        from: ctx.accounts.vault.to_account_info(),
        to: ctx.accounts.owner_tokens.to_account_info(),
        authority: treasury.to_account_info(),
    };

    token::transfer(
        CpiContext::new_with_signer(ctx.accounts.token_program.key(), transfer, &[&seeds]),
        amount,
    )
}
