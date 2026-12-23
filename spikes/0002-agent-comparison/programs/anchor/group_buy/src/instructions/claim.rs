//! `claim`: the seller of a successful sale is paid.

use anchor_lang::prelude::*;
use anchor_spl::token::{self, Token, TokenAccount, Transfer};

use crate::{constants::SALE_SEED, error::ErrorCode, state::Sale};

/// Accounts of `claim`.
#[derive(Accounts)]
pub struct Claim<'info> {
    pub seller: Signer<'info>,
    #[account(
        mut,
        has_one = seller,
        seeds = [SALE_SEED, seller.key().as_ref(), sale.id.to_le_bytes().as_ref()],
        bump = sale.bump
    )]
    pub sale: Box<Account<'info, Sale>>,
    #[account(mut, token::mint = sale.mint, token::authority = seller)]
    pub seller_tokens: Box<Account<'info, TokenAccount>>,
    #[account(
        mut,
        associated_token::mint = sale.mint,
        associated_token::authority = sale
    )]
    pub vault: Box<Account<'info, TokenAccount>>,
    pub token_program: Program<'info, Token>,
}

/// Marks the sale as claimed and pays the price of all ordered units.
pub fn handle_claim(ctx: Context<Claim>) -> Result<()> {
    let now: i64 = Clock::get()?.unix_timestamp;
    let sale: &mut Sale = &mut ctx.accounts.sale;
    require!(now >= sale.deadline, ErrorCode::DeadlineNotReached);
    require!(sale.units >= sale.min_units, ErrorCode::MinUnitsNotReached);
    require!(!sale.claimed, ErrorCode::AlreadyClaimed);

    sale.claimed = true;
    let payment: u64 = sale.price_of(sale.units)?;

    let sale: &Sale = &ctx.accounts.sale;
    let id_bytes: [u8; 8] = sale.id.to_le_bytes();
    let signer_seeds: &[&[u8]] = &[SALE_SEED, sale.seller.as_ref(), &id_bytes, &[sale.bump]];

    token::transfer(
        CpiContext::new_with_signer(
            ctx.accounts.token_program.key(),
            Transfer {
                from: ctx.accounts.vault.to_account_info(),
                to: ctx.accounts.seller_tokens.to_account_info(),
                authority: ctx.accounts.sale.to_account_info(),
            },
            &[signer_seeds],
        ),
        payment,
    )
}
