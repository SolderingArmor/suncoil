//! `withdraw`: pays a member all that they are due.

use anchor_lang::prelude::*;

use crate::{constants::JAR_SEED, state::Jar};

#[derive(Accounts)]
pub struct Withdraw<'info> {
    /// The creator or the partner; `Jar::take_due` refuses anybody else.
    #[account(mut)]
    pub member: Signer<'info>,
    #[account(
        mut,
        seeds = [JAR_SEED, jar.creator.as_ref(), &jar.id.to_le_bytes()],
        bump = jar.bump
    )]
    pub jar: Account<'info, Jar>,
}

pub fn handle_withdraw(ctx: Context<Withdraw>) -> Result<()> {
    let member_address: Pubkey = ctx.accounts.member.key();
    let amount: u64 = ctx.accounts.jar.take_due(&member_address)?;

    // The rent stays: the jar holds it in addition to what both members are due.
    ctx.accounts.jar.sub_lamports(amount)?;
    ctx.accounts.member.add_lamports(amount)?;
    Ok(())
}
