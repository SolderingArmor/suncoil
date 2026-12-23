//! `open`: creates a jar.

use anchor_lang::prelude::*;

use crate::{constants::JAR_SEED, error::ErrorCode, state::Jar};

#[derive(Accounts)]
#[instruction(id: u64)]
pub struct Open<'info> {
    #[account(mut)]
    pub creator: Signer<'info>,
    /// CHECK: only its address is stored; any address other than the creator's may be the partner.
    #[account(constraint = partner.key() != creator.key() @ ErrorCode::SamePerson)]
    pub partner: UncheckedAccount<'info>,
    #[account(
        init,
        payer = creator,
        space = 8 + Jar::INIT_SPACE,
        seeds = [JAR_SEED, creator.key().as_ref(), &id.to_le_bytes()],
        bump
    )]
    pub jar: Account<'info, Jar>,
    pub system_program: Program<'info, System>,
}

pub fn handle_open(ctx: Context<Open>, id: u64, partner_bps: u16) -> Result<()> {
    let jar: &mut Account<Jar> = &mut ctx.accounts.jar;

    jar.creator = ctx.accounts.creator.key();
    jar.partner = ctx.accounts.partner.key();
    jar.id = id;
    jar.creator_due = 0;
    jar.partner_due = 0;
    jar.bump = ctx.bumps.jar;
    jar.set_split(partner_bps)
}
