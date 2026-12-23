//! A loan between two people, with other tokens as security.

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
pub mod p2p_loan {
    use super::*;

    /// Asks for a loan and locks the collateral.
    pub fn request(
        ctx: Context<Request>,
        id: u64,
        collateral: u64,
        principal: u64,
        repayment: u64,
        duration: i64,
    ) -> Result<()> {
        handle_request(ctx, id, collateral, principal, repayment, duration)
    }

    /// Pays the principal to the borrower. The loan is due after its duration.
    pub fn fund(ctx: Context<Fund>) -> Result<()> {
        handle_fund(ctx)
    }

    /// Pays the lender, up to and including the due time, and returns the collateral.
    pub fn repay(ctx: Context<Repay>) -> Result<()> {
        handle_repay(ctx)
    }

    /// Gives the collateral to the lender after the due time.
    pub fn claim(ctx: Context<Claim>) -> Result<()> {
        handle_claim(ctx)
    }

    /// Returns the collateral of a loan that is not funded.
    pub fn cancel(ctx: Context<Cancel>) -> Result<()> {
        handle_cancel(ctx)
    }
}
