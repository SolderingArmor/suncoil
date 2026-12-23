//! Accounts and logic of every instruction.

use anchor_lang::{prelude::*, system_program};

use crate::{constants::VAULT_SEED, error::VaultError, state::Vault};

#[derive(Accounts)]
#[instruction(id: u64)]
pub struct Create<'info> {
    #[account(mut)]
    pub creator: Signer<'info>,
    /// CHECK: only the address is stored; it is compared with the creator below.
    #[account(
        constraint = guardian.key() != creator.key() @ VaultError::InvalidGuardian,
        constraint = guardian.key() != Pubkey::default() @ VaultError::InvalidGuardian,
    )]
    pub guardian: UncheckedAccount<'info>,
    #[account(
        init,
        payer = creator,
        space = Vault::DISCRIMINATOR.len() + Vault::INIT_SPACE,
        seeds = [VAULT_SEED, creator.key().as_ref(), &id.to_le_bytes()],
        bump,
    )]
    pub vault: Account<'info, Vault>,
    pub system_program: Program<'info, System>,
}

pub fn handle_create(ctx: Context<Create>, id: u64, delay: i64) -> Result<()> {
    require!(delay >= 0, VaultError::NegativeDelay);

    let creator: Pubkey = ctx.accounts.creator.key();
    ctx.accounts.vault.set_inner(Vault {
        creator,
        id,
        owner: creator,
        pending_owner: Pubkey::default(),
        guardian: ctx.accounts.guardian.key(),
        delay,
        frozen: false,
        balance: 0,
        request_amount: 0,
        request_to: Pubkey::default(),
        request_ready_at: 0,
        bump: ctx.bumps.vault,
    });

    Ok(())
}

#[derive(Accounts)]
pub struct Deposit<'info> {
    #[account(mut)]
    pub payer: Signer<'info>,
    #[account(
        mut,
        seeds = [VAULT_SEED, vault.creator.as_ref(), &vault.id.to_le_bytes()],
        bump = vault.bump,
    )]
    pub vault: Account<'info, Vault>,
    pub system_program: Program<'info, System>,
}

pub fn handle_deposit(ctx: Context<Deposit>, amount: u64) -> Result<()> {
    require!(amount > 0, VaultError::ZeroAmount);

    let transfer_accounts = system_program::Transfer {
        from: ctx.accounts.payer.to_account_info(),
        to: ctx.accounts.vault.to_account_info(),
    };
    system_program::transfer(
        CpiContext::new(system_program::ID, transfer_accounts),
        amount,
    )?;

    let vault: &mut Vault = &mut ctx.accounts.vault;
    vault.balance = vault
        .balance
        .checked_add(amount)
        .ok_or(VaultError::Overflow)?;

    Ok(())
}

/// Accounts of the instructions that the owner alone signs: `request` and
/// `propose_owner`.
#[derive(Accounts)]
pub struct OwnerOnly<'info> {
    pub owner: Signer<'info>,
    #[account(
        mut,
        has_one = owner @ VaultError::NotOwner,
        seeds = [VAULT_SEED, vault.creator.as_ref(), &vault.id.to_le_bytes()],
        bump = vault.bump,
    )]
    pub vault: Account<'info, Vault>,
}

pub fn handle_request(ctx: Context<OwnerOnly>, amount: u64, to: Pubkey) -> Result<()> {
    let vault_address: Pubkey = ctx.accounts.vault.key();
    let vault: &mut Vault = &mut ctx.accounts.vault;

    require!(!vault.frozen, VaultError::Frozen);
    require!(amount > 0, VaultError::ZeroAmount);
    // The SOL would stay in the account but no longer count in `balance`.
    require_keys_neq!(to, vault_address, VaultError::VaultIsRecipient);

    let now: i64 = Clock::get()?.unix_timestamp;
    vault.request_amount = amount;
    vault.request_to = to;
    vault.request_ready_at = now.checked_add(vault.delay).ok_or(VaultError::Overflow)?;

    Ok(())
}

pub fn handle_propose_owner(ctx: Context<OwnerOnly>, new_owner: Pubkey) -> Result<()> {
    let vault: &mut Vault = &mut ctx.accounts.vault;
    require_keys_neq!(new_owner, vault.guardian, VaultError::GuardianCannotOwn);

    vault.pending_owner = new_owner;

    Ok(())
}

#[derive(Accounts)]
pub struct Execute<'info> {
    pub owner: Signer<'info>,
    /// CHECK: any account can be paid; `handle_execute` compares it with the request.
    #[account(mut)]
    pub to: UncheckedAccount<'info>,
    #[account(
        mut,
        has_one = owner @ VaultError::NotOwner,
        seeds = [VAULT_SEED, vault.creator.as_ref(), &vault.id.to_le_bytes()],
        bump = vault.bump,
    )]
    pub vault: Account<'info, Vault>,
}

pub fn handle_execute(ctx: Context<Execute>) -> Result<()> {
    let to: Pubkey = ctx.accounts.to.key();
    let vault: &mut Vault = &mut ctx.accounts.vault;
    let amount: u64 = vault.request_amount;

    require!(!vault.frozen, VaultError::Frozen);
    require!(amount > 0, VaultError::NoRequest);
    require_keys_eq!(to, vault.request_to, VaultError::WrongRecipient);

    let now: i64 = Clock::get()?.unix_timestamp;
    require!(now >= vault.request_ready_at, VaultError::TooEarly);

    vault.balance = vault
        .balance
        .checked_sub(amount)
        .ok_or(VaultError::InsufficientBalance)?;
    vault.clear_request();

    // The rent stays, because the account holds it on top of `balance`.
    ctx.accounts.vault.sub_lamports(amount)?;
    ctx.accounts.to.add_lamports(amount)?;

    Ok(())
}

#[derive(Accounts)]
pub struct Freeze<'info> {
    pub guardian: Signer<'info>,
    #[account(
        mut,
        has_one = guardian @ VaultError::NotGuardian,
        seeds = [VAULT_SEED, vault.creator.as_ref(), &vault.id.to_le_bytes()],
        bump = vault.bump,
    )]
    pub vault: Account<'info, Vault>,
}

pub fn handle_freeze(ctx: Context<Freeze>) -> Result<()> {
    let vault: &mut Vault = &mut ctx.accounts.vault;
    vault.frozen = true;
    vault.clear_request();

    Ok(())
}

#[derive(Accounts)]
pub struct Unfreeze<'info> {
    pub owner: Signer<'info>,
    pub guardian: Signer<'info>,
    #[account(
        mut,
        has_one = owner @ VaultError::NotOwner,
        has_one = guardian @ VaultError::NotGuardian,
        seeds = [VAULT_SEED, vault.creator.as_ref(), &vault.id.to_le_bytes()],
        bump = vault.bump,
    )]
    pub vault: Account<'info, Vault>,
}

pub fn handle_unfreeze(ctx: Context<Unfreeze>) -> Result<()> {
    ctx.accounts.vault.frozen = false;

    Ok(())
}

#[derive(Accounts)]
pub struct AcceptOwner<'info> {
    pub new_owner: Signer<'info>,
    #[account(
        mut,
        constraint = vault.pending_owner != Pubkey::default() @ VaultError::NotProposedOwner,
        constraint = vault.pending_owner == new_owner.key() @ VaultError::NotProposedOwner,
        seeds = [VAULT_SEED, vault.creator.as_ref(), &vault.id.to_le_bytes()],
        bump = vault.bump,
    )]
    pub vault: Account<'info, Vault>,
}

pub fn handle_accept_owner(ctx: Context<AcceptOwner>) -> Result<()> {
    let vault: &mut Vault = &mut ctx.accounts.vault;
    vault.owner = vault.pending_owner;
    vault.pending_owner = Pubkey::default();
    vault.clear_request();

    Ok(())
}
