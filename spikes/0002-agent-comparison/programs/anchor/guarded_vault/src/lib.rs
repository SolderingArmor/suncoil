//! SOL that leaves only after a delay, watched by a guardian.

pub mod constants;
pub mod error;
pub mod instructions;
pub mod state;

use anchor_lang::prelude::*;

pub use constants::*;
pub use instructions::*;
pub use state::*;

declare_id!("C7pvsRF6otsibY5Kb94LqL575Pk1cvP1juRyVz88W2Pw");

#[program]
pub mod guarded_vault {
    use super::*;

    /// Creates a vault. The creator is the first owner.
    pub fn create(ctx: Context<Create>, id: u64, delay: i64) -> Result<()> {
        handle_create(ctx, id, delay)
    }

    /// Adds SOL to the balance. Anybody can do this.
    pub fn deposit(ctx: Context<Deposit>, amount: u64) -> Result<()> {
        handle_deposit(ctx, amount)
    }

    /// Asks for a payment after the delay. Replaces an earlier request.
    pub fn request(ctx: Context<OwnerOnly>, amount: u64, to: Pubkey) -> Result<()> {
        handle_request(ctx, amount, to)
    }

    /// Pays the request, once, when its time has come.
    pub fn execute(ctx: Context<Execute>) -> Result<()> {
        handle_execute(ctx)
    }

    /// Freezes the vault and deletes the request.
    pub fn freeze(ctx: Context<Freeze>) -> Result<()> {
        handle_freeze(ctx)
    }

    /// Ends the freeze. Owner and guardian have to agree.
    pub fn unfreeze(ctx: Context<Unfreeze>) -> Result<()> {
        handle_unfreeze(ctx)
    }

    /// Proposes a new owner. All zeros takes the proposal back.
    pub fn propose_owner(ctx: Context<OwnerOnly>, new_owner: Pubkey) -> Result<()> {
        handle_propose_owner(ctx, new_owner)
    }

    /// Makes the proposed person the owner; deletes the proposal and the request.
    pub fn accept_owner(ctx: Context<AcceptOwner>) -> Result<()> {
        handle_accept_owner(ctx)
    }
}
