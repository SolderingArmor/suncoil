//! `set_spender`

use anchor_lang::prelude::*;

use crate::{
    constants::*,
    error::ErrorCode,
    removed::find_spent,
    state::{current_day, Spender, Treasury},
};

#[derive(Accounts)]
pub struct SetSpender<'info> {
    #[account(mut)]
    pub owner: Signer<'info>,
    /// CHECK: Any address can be allowed to spend; it is only stored.
    pub spender: UncheckedAccount<'info>,
    #[account(
        has_one = owner @ ErrorCode::NotTheOwner,
        seeds = [TREASURY_SEED, treasury.owner.as_ref(), &treasury.id.to_le_bytes()],
        bump = treasury.bump
    )]
    pub treasury: Account<'info, Treasury>,
    #[account(
        init_if_needed,
        payer = owner,
        space = 8 + Spender::INIT_SPACE,
        seeds = [SPENDER_SEED, treasury.key().as_ref(), spender.key().as_ref()],
        bump
    )]
    pub permission: Account<'info, Spender>,
    pub system_program: Program<'info, System>,
}

pub fn handle_set_spender(ctx: Context<SetSpender>, daily_limit: u64) -> Result<()> {
    let treasury_key: Pubkey = ctx.accounts.treasury.key();
    let spender_key: Pubkey = ctx.accounts.spender.key();
    let permission: &mut Account<Spender> = &mut ctx.accounts.permission;

    // The treasury is never the zero address, so this account was created just now.
    let is_new: bool = permission.treasury == Pubkey::default();

    if is_new {
        let today: i64 = current_day()?;
        let treasury_info: AccountInfo = ctx.accounts.treasury.to_account_info();
        let treasury_data = treasury_info.try_borrow_data()?;
        let records: &[u8] = &treasury_data[Treasury::FIELDS_SIZE..];

        permission.treasury = treasury_key;
        permission.spender = spender_key;
        permission.day = today;
        permission.spent = find_spent(records, &spender_key, today);
        permission.bump = ctx.bumps.permission;
    }

    permission.daily_limit = daily_limit;

    Ok(())
}
