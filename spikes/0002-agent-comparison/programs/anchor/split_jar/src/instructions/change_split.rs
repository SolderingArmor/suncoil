//! `change_split`: both members agree on a new split for later tips.

use anchor_lang::prelude::*;

use crate::{constants::JAR_SEED, error::ErrorCode, state::Jar};

#[derive(Accounts)]
pub struct ChangeSplit<'info> {
    pub creator: Signer<'info>,
    pub partner: Signer<'info>,
    #[account(
        mut,
        has_one = creator @ ErrorCode::NotMember,
        has_one = partner @ ErrorCode::NotMember,
        seeds = [JAR_SEED, jar.creator.as_ref(), &jar.id.to_le_bytes()],
        bump = jar.bump
    )]
    pub jar: Account<'info, Jar>,
}

pub fn handle_change_split(ctx: Context<ChangeSplit>, partner_bps: u16) -> Result<()> {
    ctx.accounts.jar.set_split(partner_bps)
}
