//! `create_treasury`

use anchor_lang::prelude::*;
use anchor_spl::{
    associated_token::AssociatedToken,
    token::{Mint, Token, TokenAccount},
};

use crate::{constants::*, state::Treasury};

#[derive(Accounts)]
#[instruction(id: u64)]
pub struct CreateTreasury<'info> {
    #[account(mut)]
    pub owner: Signer<'info>,
    pub mint: Account<'info, Mint>,
    #[account(
        init,
        payer = owner,
        space = Treasury::INITIAL_SIZE,
        seeds = [TREASURY_SEED, owner.key().as_ref(), &id.to_le_bytes()],
        bump
    )]
    pub treasury: Account<'info, Treasury>,
    // Anybody can create this token account in advance. With `init` that would block the treasury.
    #[account(
        init_if_needed,
        payer = owner,
        associated_token::mint = mint,
        associated_token::authority = treasury
    )]
    pub vault: Account<'info, TokenAccount>,
    pub token_program: Program<'info, Token>,
    pub associated_token_program: Program<'info, AssociatedToken>,
    pub system_program: Program<'info, System>,
}

pub fn handle_create_treasury(ctx: Context<CreateTreasury>, id: u64) -> Result<()> {
    ctx.accounts.treasury.set_inner(Treasury {
        owner: ctx.accounts.owner.key(),
        id,
        mint: ctx.accounts.mint.key(),
        bump: ctx.bumps.treasury,
    });

    Ok(())
}
