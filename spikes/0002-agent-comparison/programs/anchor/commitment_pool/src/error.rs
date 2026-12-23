//! Errors of the program.
use anchor_lang::prelude::*;

#[error_code]
pub enum ErrorCode {
    #[msg("The end time has to be in the future")]
    EndTimeNotInFuture,
    #[msg("The amount has to be more than zero")]
    ZeroAmount,
    #[msg("The pool has ended: use finish")]
    PoolEnded,
    #[msg("The pool has not ended yet: use leave")]
    PoolNotEnded,
    #[msg("Arithmetic overflow")]
    Overflow,
}
