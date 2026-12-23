//! Ends a sale and returns what is left.
use anchor_lang::prelude::*;
use anchor_spl::{
    associated_token::get_associated_token_address,
    token::{self, CloseAccount, Token, TokenAccount, Transfer},
};

use crate::{constants::SALE_SEED, error::SaleError, state::Sale};

/// Accounts of `cancel`.
#[derive(Accounts)]
pub struct Cancel<'info> {
    #[account(mut)]
    pub seller: Signer<'info>,
    #[account(
        mut,
        close = seller,
        has_one = seller,
        seeds = [SALE_SEED, sale.seller.as_ref(), &sale.id.to_le_bytes()],
        bump = sale.bump
    )]
    pub sale: Box<Account<'info, Sale>>,
    #[account(mut, token::mint = sale.mint)]
    pub seller_tokens: Box<Account<'info, TokenAccount>>,
    #[account(
        mut,
        constraint = vault.key() == get_associated_token_address(&sale.key(), &sale.mint)
            @ SaleError::WrongVault,
        token::mint = sale.mint,
        token::authority = sale
    )]
    pub vault: Box<Account<'info, TokenAccount>>,
    pub token_program: Program<'info, Token>,
}

/// Empties and closes the vault. Anchor closes the sale afterwards.
pub fn handle_cancel(ctx: Context<Cancel>) -> Result<()> {
    let sale: &Sale = &ctx.accounts.sale;
    let id_bytes: [u8; 8] = sale.id.to_le_bytes();
    let sale_seeds: &[&[u8]] = &[SALE_SEED, sale.seller.as_ref(), &id_bytes, &[sale.bump]];
    let signer_seeds: &[&[&[u8]]] = &[sale_seeds];

    // The balance and not `remaining`: anybody can send tokens to the vault,
    // and only an empty token account can be closed.
    let vault_balance: u64 = ctx.accounts.vault.amount;

    if vault_balance > 0 {
        let transfer_accounts = Transfer {
            from: ctx.accounts.vault.to_account_info(),
            to: ctx.accounts.seller_tokens.to_account_info(),
            authority: ctx.accounts.sale.to_account_info(),
        };
        token::transfer(
            CpiContext::new_with_signer(token::ID, transfer_accounts, signer_seeds),
            vault_balance,
        )?;
    }

    let close_accounts = CloseAccount {
        account: ctx.accounts.vault.to_account_info(),
        destination: ctx.accounts.seller.to_account_info(),
        authority: ctx.accounts.sale.to_account_info(),
    };
    token::close_account(CpiContext::new_with_signer(
        token::ID,
        close_accounts,
        signer_seeds,
    ))
}
