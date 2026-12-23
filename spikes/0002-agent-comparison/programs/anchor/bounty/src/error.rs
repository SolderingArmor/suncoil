//! Errors of the program.

use anchor_lang::prelude::*;

/// What can be wrong with a call.
#[error_code]
pub enum BountyError {
    #[msg("The reward must be more than 0")]
    RewardIsZero,
    #[msg("The work time must be more than 0 seconds")]
    WorkTimeNotPositive,
    #[msg("Somebody has already accepted this bounty")]
    AlreadyAccepted,
    #[msg("Nobody has accepted this bounty yet")]
    NotAccepted,
    #[msg("The poster cannot be the worker")]
    PosterCannotBeWorker,
    #[msg("Only the poster of this bounty can do this")]
    WrongPoster,
    #[msg("This is not the worker of this bounty")]
    WrongWorker,
    #[msg("Only the judge of this bounty can do this")]
    WrongJudge,
    #[msg("The deadline has passed")]
    DeadlinePassed,
    #[msg("The deadline has not passed yet")]
    DeadlineNotPassed,
    #[msg("The part of the worker is more than reward and bond together")]
    PartTooLarge,
    #[msg("The result does not fit into the number type")]
    Overflow,
}
