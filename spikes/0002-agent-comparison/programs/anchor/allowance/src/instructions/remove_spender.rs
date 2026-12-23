//! `remove_spender`

use anchor_lang::prelude::*;

use crate::{
    constants::*,
    error::ErrorCode,
    removed::{find_slot, write_record, RECORD_SIZE},
    state::{current_day, Spender, Treasury},
};

#[derive(Accounts)]
pub struct RemoveSpender<'info> {
    #[account(mut)]
    pub owner: Signer<'info>,
    /// CHECK: Only its address is used, in the seeds of `permission`.
    pub spender: UncheckedAccount<'info>,
    #[account(
        mut,
        has_one = owner @ ErrorCode::NotTheOwner,
        seeds = [TREASURY_SEED, treasury.owner.as_ref(), &treasury.id.to_le_bytes()],
        bump = treasury.bump
    )]
    pub treasury: Account<'info, Treasury>,
    #[account(
        mut,
        close = owner,
        seeds = [SPENDER_SEED, treasury.key().as_ref(), spender.key().as_ref()],
        bump = permission.bump
    )]
    pub permission: Account<'info, Spender>,
}

pub fn handle_remove_spender(ctx: Context<RemoveSpender>) -> Result<()> {
    let today: i64 = current_day()?;
    let spent: u64 = ctx.accounts.permission.spent_on(today);

    if spent > 0 {
        remember_spent(ctx.accounts, today, spent)?;
    }

    Ok(())
}

/// Keeps what was spent today in the treasury, in case the spender is added again today.
fn remember_spent(accounts: &RemoveSpender, today: i64, spent: u64) -> Result<()> {
    let treasury_info: AccountInfo = accounts.treasury.to_account_info();
    let spender_key: Pubkey = accounts.spender.key();

    let slot: usize = {
        let data = treasury_info.try_borrow_data()?;
        find_slot(&data[Treasury::FIELDS_SIZE..], &spender_key, today)
    };
    let start: usize = Treasury::FIELDS_SIZE + slot * RECORD_SIZE;
    let end: usize = start + RECORD_SIZE;

    if end > treasury_info.data_len() {
        treasury_info.resize(end)?;

        // The owner pays for the larger treasury, out of what the closed account returns:
        // that is always enough, so an owner without SOL can still remove a spender.
        let required: u64 = Rent::get()?.minimum_balance(end);
        let missing: u64 = required.saturating_sub(treasury_info.lamports());
        accounts.permission.sub_lamports(missing)?;
        accounts.treasury.add_lamports(missing)?;
    }

    let mut data = treasury_info.try_borrow_mut_data()?;
    write_record(&mut data[start..end], &spender_key, today, spent);

    Ok(())
}
