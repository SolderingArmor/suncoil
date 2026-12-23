//! Puts tokens on sale.
use anchor_lang::prelude::*;
use anchor_spl::{
    associated_token::AssociatedToken,
    token::{self, Mint, Token, TokenAccount, Transfer},
};

use crate::{constants::SALE_SEED, error::SaleError, state::Sale};

/// Accounts of `open`.
#[derive(Accounts)]
#[instruction(id: u64)]
pub struct Open<'info> {
    #[account(mut)]
    pub seller: Signer<'info>,
    pub mint: Box<Account<'info, Mint>>,
    #[account(
        init,
        payer = seller,
        space = 8 + Sale::INIT_SPACE,
        seeds = [SALE_SEED, seller.key().as_ref(), &id.to_le_bytes()],
        bump
    )]
    pub sale: Box<Account<'info, Sale>>,
    /// The token program checks that the seller may spend from it.
    #[account(mut, token::mint = mint)]
    pub seller_tokens: Box<Account<'info, TokenAccount>>,
    /// Anybody can create this account in advance, which must not block the
    /// sale: hence `init_if_needed`.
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

/// Checks the terms, stores them and moves the tokens into the vault.
pub fn handle_open(
    ctx: Context<Open>,
    id: u64,
    amount: u64,
    start_price: u64,
    end_price: u64,
    start_time: i64,
    end_time: i64,
) -> Result<()> {
    require!(amount > 0, SaleError::ZeroAmount);
    require!(end_price > 0, SaleError::InvalidPrices);
    require!(end_price <= start_price, SaleError::InvalidPrices);
    require!(start_time < end_time, SaleError::InvalidTimes);

    ctx.accounts.sale.set_inner(Sale {
        seller: ctx.accounts.seller.key(),
        id,
        mint: ctx.accounts.mint.key(),
        start_price,
        end_price,
        start_time,
        end_time,
        remaining: amount,
        bump: ctx.bumps.sale,
    });

    let transfer_accounts = Transfer {
        from: ctx.accounts.seller_tokens.to_account_info(),
        to: ctx.accounts.vault.to_account_info(),
        authority: ctx.accounts.seller.to_account_info(),
    };
    token::transfer(CpiContext::new(token::ID, transfer_accounts), amount)
}
