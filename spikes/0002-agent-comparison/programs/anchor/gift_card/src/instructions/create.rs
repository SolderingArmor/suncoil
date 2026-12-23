//! `create`: a new card.

use anchor_lang::{
    prelude::*,
    system_program::{transfer, Transfer},
};

use crate::{constants::CARD_SEED, error::ErrorCode, state::GiftCard};

#[derive(Accounts)]
#[instruction(id: u64)]
pub struct Create<'info> {
    #[account(mut)]
    pub issuer: Signer<'info>,
    /// CHECK: only its address is stored; any address can be the recipient.
    pub recipient: UncheckedAccount<'info>,
    #[account(
        init,
        payer = issuer,
        space = GiftCard::DISCRIMINATOR.len() + GiftCard::INIT_SPACE,
        seeds = [CARD_SEED, issuer.key().as_ref(), &id.to_le_bytes()],
        bump
    )]
    pub card: Account<'info, GiftCard>,
    pub system_program: Program<'info, System>,
}

pub fn handle_create(ctx: Context<Create>, id: u64, amount: u64, expires_at: i64) -> Result<()> {
    require!(amount > 0, ErrorCode::ZeroAmount);

    let now: i64 = Clock::get()?.unix_timestamp;
    require!(expires_at > now, ErrorCode::ExpiryNotInFuture);

    ctx.accounts.card.set_inner(GiftCard {
        issuer: ctx.accounts.issuer.key(),
        recipient: ctx.accounts.recipient.key(),
        id,
        balance: amount,
        expires_at,
        bump: ctx.bumps.card,
    });

    let transfer_accounts = Transfer {
        from: ctx.accounts.issuer.to_account_info(),
        to: ctx.accounts.card.to_account_info(),
    };
    transfer(
        CpiContext::new(ctx.accounts.system_program.key(), transfer_accounts),
        amount,
    )
}
