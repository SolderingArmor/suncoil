//! `top_up`: more SOL for a card.

use anchor_lang::{
    prelude::*,
    system_program::{transfer, Transfer},
};

use crate::{constants::CARD_SEED, error::ErrorCode, state::GiftCard};

#[derive(Accounts)]
pub struct TopUp<'info> {
    #[account(mut)]
    pub payer: Signer<'info>,
    #[account(
        mut,
        seeds = [CARD_SEED, card.issuer.as_ref(), &card.id.to_le_bytes()],
        bump = card.bump
    )]
    pub card: Account<'info, GiftCard>,
    pub system_program: Program<'info, System>,
}

pub fn handle_top_up(ctx: Context<TopUp>, amount: u64) -> Result<()> {
    require!(amount > 0, ErrorCode::ZeroAmount);
    ctx.accounts.card.require_usable()?;

    let card: &mut Account<GiftCard> = &mut ctx.accounts.card;
    card.balance = card
        .balance
        .checked_add(amount)
        .ok_or(ErrorCode::BalanceOverflow)?;

    let transfer_accounts = Transfer {
        from: ctx.accounts.payer.to_account_info(),
        to: ctx.accounts.card.to_account_info(),
    };
    transfer(
        CpiContext::new(ctx.accounts.system_program.key(), transfer_accounts),
        amount,
    )
}
