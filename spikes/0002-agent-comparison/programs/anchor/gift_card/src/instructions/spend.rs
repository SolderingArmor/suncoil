//! `spend`: a payment from a card to a shop.

use anchor_lang::prelude::*;

use crate::{constants::CARD_SEED, error::ErrorCode, state::GiftCard};

#[derive(Accounts)]
pub struct Spend<'info> {
    pub recipient: Signer<'info>,
    /// CHECK: the recipient can pay any address. It only receives lamports.
    /// The card itself is no shop: its balance would shrink without a payment.
    #[account(mut, constraint = shop.key() != card.key() @ ErrorCode::ShopIsCard)]
    pub shop: UncheckedAccount<'info>,
    #[account(
        mut,
        seeds = [CARD_SEED, card.issuer.as_ref(), &card.id.to_le_bytes()],
        bump = card.bump,
        has_one = recipient @ ErrorCode::NotRecipient
    )]
    pub card: Account<'info, GiftCard>,
}

pub fn handle_spend(ctx: Context<Spend>, amount: u64) -> Result<()> {
    require!(amount > 0, ErrorCode::ZeroAmount);
    ctx.accounts.card.require_usable()?;

    let card: &mut Account<GiftCard> = &mut ctx.accounts.card;
    card.balance = card
        .balance
        .checked_sub(amount)
        .ok_or(ErrorCode::InsufficientBalance)?;

    // The program owns the card, so it can take the lamports without a CPI.
    card.sub_lamports(amount)?;
    ctx.accounts.shop.add_lamports(amount)?;
    Ok(())
}
