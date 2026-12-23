//! `refund`: a buyer of a failed sale is paid back.

use anchor_lang::prelude::*;
use anchor_spl::token::{self, Token, TokenAccount, Transfer};

use crate::{
    constants::{ORDER_SEED, SALE_SEED},
    error::ErrorCode,
    state::{Order, Sale},
};

/// Accounts of `refund`.
#[derive(Accounts)]
pub struct Refund<'info> {
    #[account(mut)]
    pub buyer: Signer<'info>,
    #[account(
        seeds = [SALE_SEED, sale.seller.as_ref(), sale.id.to_le_bytes().as_ref()],
        bump = sale.bump
    )]
    pub sale: Box<Account<'info, Sale>>,
    // Closing the order also makes sure that it is paid back only once.
    #[account(
        mut,
        close = buyer,
        has_one = sale,
        has_one = buyer,
        seeds = [ORDER_SEED, sale.key().as_ref(), buyer.key().as_ref()],
        bump = order.bump
    )]
    pub order: Box<Account<'info, Order>>,
    #[account(mut, token::mint = sale.mint, token::authority = buyer)]
    pub buyer_tokens: Box<Account<'info, TokenAccount>>,
    #[account(
        mut,
        associated_token::mint = sale.mint,
        associated_token::authority = sale
    )]
    pub vault: Box<Account<'info, TokenAccount>>,
    pub token_program: Program<'info, Token>,
}

/// Pays the price of the buyer's units back; Anchor then closes the order.
pub fn handle_refund(ctx: Context<Refund>) -> Result<()> {
    let now: i64 = Clock::get()?.unix_timestamp;
    let sale: &Sale = &ctx.accounts.sale;
    require!(now >= sale.deadline, ErrorCode::DeadlineNotReached);
    require!(sale.units < sale.min_units, ErrorCode::MinUnitsReached);

    let payment: u64 = sale.price_of(ctx.accounts.order.units)?;

    let id_bytes: [u8; 8] = sale.id.to_le_bytes();
    let signer_seeds: &[&[u8]] = &[SALE_SEED, sale.seller.as_ref(), &id_bytes, &[sale.bump]];

    token::transfer(
        CpiContext::new_with_signer(
            ctx.accounts.token_program.key(),
            Transfer {
                from: ctx.accounts.vault.to_account_info(),
                to: ctx.accounts.buyer_tokens.to_account_info(),
                authority: ctx.accounts.sale.to_account_info(),
            },
            &[signer_seeds],
        ),
        payment,
    )
}
