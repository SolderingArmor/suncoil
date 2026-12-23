//! Errors of the program.
use anchor_lang::prelude::*;

/// Why an instruction was refused.
#[error_code]
pub enum MigrationError {
    #[msg("Numerator and denominator must be more than 0")]
    ZeroRatio,
    #[msg("The old and the new mint must be different")]
    SameMint,
    #[msg("The end must be in the future")]
    EndNotInFuture,
    #[msg("The migration has ended")]
    Ended,
    #[msg("The migration has not ended yet")]
    NotEnded,
    #[msg("The migration is paused")]
    Paused,
    #[msg("The amount is worth no new tokens")]
    ZeroPayout,
    #[msg("The payout does not fit into u64")]
    PayoutOverflow,
}
