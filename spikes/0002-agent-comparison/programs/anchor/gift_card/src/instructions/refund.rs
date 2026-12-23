//! `refund`: the end of an expired card.

use anchor_lang::prelude::*;

use crate::{constants::CARD_SEED, error::ErrorCode, state::GiftCard};

#[derive(Accounts)]
pub struct Refund<'info> {
    #[account(mut)]
    pub issuer: Signer<'info>,
    /// `close` moves all lamports, the balance and those for the storage, to
    /// the issuer after the handler has succeeded.
    #[account(
        mut,
        seeds = [CARD_SEED, card.issuer.as_ref(), &card.id.to_le_bytes()],
        bump = card.bump,
        has_one = issuer @ ErrorCode::NotIssuer,
        close = issuer
    )]
    pub card: Account<'info, GiftCard>,
}

pub fn handle_refund(ctx: Context<Refund>) -> Result<()> {
    let now: i64 = Clock::get()?.unix_timestamp;
    require!(now > ctx.accounts.card.expires_at, ErrorCode::NotExpired);
    Ok(())
}
