//! `open_sale`: a seller offers units at a fixed price.

use anchor_lang::prelude::*;
use anchor_spl::{
    associated_token::AssociatedToken,
    token::{Mint, Token, TokenAccount},
};

use crate::{constants::SALE_SEED, error::ErrorCode, state::Sale};

/// Accounts of `open_sale`.
#[derive(Accounts)]
#[instruction(id: u64)]
pub struct OpenSale<'info> {
    #[account(mut)]
    pub seller: Signer<'info>,
    pub mint: Box<Account<'info, Mint>>,
    #[account(
        init,
        payer = seller,
        space = Sale::DISCRIMINATOR.len() + Sale::INIT_SPACE,
        seeds = [SALE_SEED, seller.key().as_ref(), id.to_le_bytes().as_ref()],
        bump
    )]
    pub sale: Box<Account<'info, Sale>>,
    // `init_if_needed`, because anybody can create this associated token
    // account in advance; with `init` that would block the sale.
    #[account(
        init_if_needed,
        payer = seller,
        associated_token::mint = mint,
        associated_token::authority = sale
    )]
    pub vault: Box<Account<'info, TokenAccount>>,
    pub token_program: Program<'info, Token>,
    pub associated_token_program: Program<'info, AssociatedToken>,
    pub system_program: Program<'info, System>,
}

/// Checks the terms and stores the sale.
pub fn handle_open_sale(
    ctx: Context<OpenSale>,
    id: u64,
    unit_price: u64,
    min_units: u64,
    max_units: u64,
    deadline: i64,
) -> Result<()> {
    require!(unit_price > 0, ErrorCode::ZeroPrice);
    require!(min_units > 0, ErrorCode::ZeroMinUnits);
    require!(max_units >= min_units, ErrorCode::MaxBelowMin);

    let now: i64 = Clock::get()?.unix_timestamp;
    require!(deadline > now, ErrorCode::DeadlineNotInFuture);

    ctx.accounts.sale.set_inner(Sale {
        seller: ctx.accounts.seller.key(),
        id,
        mint: ctx.accounts.mint.key(),
        unit_price,
        min_units,
        max_units,
        units: 0,
        deadline,
        claimed: false,
        bump: ctx.bumps.sale,
    });

    Ok(())
}
