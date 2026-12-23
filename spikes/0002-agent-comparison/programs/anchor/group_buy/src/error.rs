//! Errors of the program.

use anchor_lang::prelude::*;

/// Why an instruction failed.
#[error_code]
pub enum ErrorCode {
    #[msg("The unit price must be more than 0")]
    ZeroPrice,
    #[msg("The minimum number of units must be more than 0")]
    ZeroMinUnits,
    #[msg("The maximum number of units must be at least the minimum")]
    MaxBelowMin,
    #[msg("The deadline must be in the future")]
    DeadlineNotInFuture,
    #[msg("The number of ordered units must be more than 0")]
    ZeroUnits,
    #[msg("The deadline has passed")]
    DeadlinePassed,
    #[msg("The deadline has not been reached yet")]
    DeadlineNotReached,
    #[msg("All orders together would exceed the maximum number of units")]
    TooManyUnits,
    #[msg("The amount is too large")]
    AmountOverflow,
    #[msg("Fewer than the minimum number of units are ordered")]
    MinUnitsNotReached,
    #[msg("Enough units are ordered: the sale happens, there are no refunds")]
    MinUnitsReached,
    #[msg("The seller has already claimed")]
    AlreadyClaimed,
}
