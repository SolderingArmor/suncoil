//! Errors of the program.
use anchor_lang::prelude::*;

/// Reasons why an instruction fails.
#[error_code]
pub enum SaleError {
    #[msg("The amount must be more than 0")]
    ZeroAmount,
    #[msg("The end price must be more than 0 and at most the start price")]
    InvalidPrices,
    #[msg("The start time must be before the end time")]
    InvalidTimes,
    #[msg("The sale has not started yet")]
    NotStarted,
    #[msg("The sale has fewer tokens left than requested")]
    NotEnoughTokens,
    #[msg("The cost does not fit into 64 bits")]
    CostOverflow,
    #[msg("The cost is more than the given maximum")]
    CostTooHigh,
    #[msg("The vault is not the associated token account of the sale")]
    WrongVault,
}
