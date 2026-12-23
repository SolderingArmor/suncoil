//! `order`: a buyer orders units and pays for them.

use anchor_lang::prelude::*;
use anchor_spl::token::{self, Token, TokenAccount, Transfer};

use crate::{
    constants::{ORDER_SEED, SALE_SEED},
    error::ErrorCode,
    state::{Order, Sale},
};

/// Accounts of `order`.
#[derive(Accounts)]
pub struct PlaceOrder<'info> {
    #[account(mut)]
    pub buyer: Signer<'info>,
    #[account(
        mut,
        seeds = [SALE_SEED, sale.seller.as_ref(), sale.id.to_le_bytes().as_ref()],
        bump = sale.bump
    )]
    pub sale: Box<Account<'info, Sale>>,
    // A closed order cannot come back: refunds start when orders end.
    #[account(
        init_if_needed,
        payer = buyer,
        space = Order::DISCRIMINATOR.len() + Order::INIT_SPACE,
        seeds = [ORDER_SEED, sale.key().as_ref(), buyer.key().as_ref()],
        bump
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
    pub system_program: Program<'info, System>,
}

/// Records the units and moves their price into the vault.
pub fn handle_order(ctx: Context<PlaceOrder>, units: u64) -> Result<()> {
    require!(units > 0, ErrorCode::ZeroUnits);

    let now: i64 = Clock::get()?.unix_timestamp;
    require!(now < ctx.accounts.sale.deadline, ErrorCode::DeadlinePassed);

    let sale: &mut Sale = &mut ctx.accounts.sale;
    let total_units: u64 = sale
        .units
        .checked_add(units)
        .ok_or(ErrorCode::TooManyUnits)?;
    require!(total_units <= sale.max_units, ErrorCode::TooManyUnits);

    // The price of all units has to fit too, or the seller could not claim.
    sale.price_of(total_units)?;
    let payment: u64 = sale.price_of(units)?;
    sale.units = total_units;

    let order: &mut Order = &mut ctx.accounts.order;
    order.sale = ctx.accounts.sale.key();
    order.buyer = ctx.accounts.buyer.key();
    order.bump = ctx.bumps.order;
    order.units = order
        .units
        .checked_add(units)
        .ok_or(ErrorCode::TooManyUnits)?;

    token::transfer(
        CpiContext::new(
            ctx.accounts.token_program.key(),
            Transfer {
                from: ctx.accounts.buyer_tokens.to_account_info(),
                to: ctx.accounts.vault.to_account_info(),
                authority: ctx.accounts.buyer.to_account_info(),
            },
        ),
        payment,
    )
}
