//! Buys tokens at the price of the moment.
use anchor_lang::{prelude::*, system_program};
use anchor_spl::{
    associated_token::get_associated_token_address,
    token::{self, Token, TokenAccount, Transfer},
};

use crate::{constants::SALE_SEED, error::SaleError, state::Sale};

/// Accounts of `buy`.
#[derive(Accounts)]
pub struct Buy<'info> {
    #[account(mut)]
    pub buyer: Signer<'info>,
    /// CHECK: only receives lamports; `has_one` of the sale checks the address.
    #[account(mut)]
    pub seller: UncheckedAccount<'info>,
    #[account(
        mut,
        has_one = seller,
        seeds = [SALE_SEED, sale.seller.as_ref(), &sale.id.to_le_bytes()],
        bump = sale.bump
    )]
    pub sale: Box<Account<'info, Sale>>,
    /// Any token account of the mint. Anchor rejects the vault here, because
    /// the same writable account may not be given twice.
    #[account(mut, token::mint = sale.mint)]
    pub buyer_tokens: Box<Account<'info, TokenAccount>>,
    #[account(
        mut,
        constraint = vault.key() == get_associated_token_address(&sale.key(), &sale.mint)
            @ SaleError::WrongVault,
        token::mint = sale.mint,
        token::authority = sale
    )]
    pub vault: Box<Account<'info, TokenAccount>>,
    pub token_program: Program<'info, Token>,
    pub system_program: Program<'info, System>,
}

/// Pays the seller and gives the tokens to the buyer.
pub fn handle_buy(ctx: Context<Buy>, amount: u64, max_cost: u64) -> Result<()> {
    let sale: &mut Sale = &mut ctx.accounts.sale;

    require!(amount > 0, SaleError::ZeroAmount);
    require!(amount <= sale.remaining, SaleError::NotEnoughTokens);

    let now: i64 = Clock::get()?.unix_timestamp;
    let cost: u64 = sale.cost_at(amount, now)?;
    require!(cost <= max_cost, SaleError::CostTooHigh);

    sale.remaining -= amount;

    let payment_accounts = system_program::Transfer {
        from: ctx.accounts.buyer.to_account_info(),
        to: ctx.accounts.seller.to_account_info(),
    };
    system_program::transfer(
        CpiContext::new(system_program::ID, payment_accounts),
        cost,
    )?;

    let sale: &Sale = &ctx.accounts.sale;
    let id_bytes: [u8; 8] = sale.id.to_le_bytes();
    let sale_seeds: &[&[u8]] = &[SALE_SEED, sale.seller.as_ref(), &id_bytes, &[sale.bump]];
    let signer_seeds: &[&[&[u8]]] = &[sale_seeds];

    let transfer_accounts = Transfer {
        from: ctx.accounts.vault.to_account_info(),
        to: ctx.accounts.buyer_tokens.to_account_info(),
        authority: ctx.accounts.sale.to_account_info(),
    };
    token::transfer(
        CpiContext::new_with_signer(token::ID, transfer_accounts, signer_seeds),
        amount,
    )
}
