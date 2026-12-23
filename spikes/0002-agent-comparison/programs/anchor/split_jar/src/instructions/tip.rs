//! `tip`: moves SOL into a jar.

use anchor_lang::{
    prelude::*,
    system_program::{transfer, Transfer},
};

use crate::{constants::JAR_SEED, error::ErrorCode, state::Jar};

#[derive(Accounts)]
pub struct Tip<'info> {
    #[account(mut)]
    pub tipper: Signer<'info>,
    #[account(
        mut,
        seeds = [JAR_SEED, jar.creator.as_ref(), &jar.id.to_le_bytes()],
        bump = jar.bump
    )]
    pub jar: Account<'info, Jar>,
    pub system_program: Program<'info, System>,
}

pub fn handle_tip(ctx: Context<Tip>, amount: u64) -> Result<()> {
    require_gt!(amount, 0, ErrorCode::ZeroTip);

    ctx.accounts.jar.credit(amount)?;

    let transfer_accounts = Transfer {
        from: ctx.accounts.tipper.to_account_info(),
        to: ctx.accounts.jar.to_account_info(),
    };
    transfer(
        CpiContext::new(ctx.accounts.system_program.key(), transfer_accounts),
        amount,
    )
}
