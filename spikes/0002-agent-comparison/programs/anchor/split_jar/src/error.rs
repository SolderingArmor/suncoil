//! Errors of the program.

use anchor_lang::prelude::*;

/// Reasons why an instruction fails.
#[error_code]
pub enum ErrorCode {
    #[msg("The partner's part is at most 10000 basis points")]
    InvalidSplit,
    #[msg("Creator and partner must be different people")]
    SamePerson,
    #[msg("A tip must be more than 0 lamports")]
    ZeroTip,
    #[msg("Only the creator or the partner of the jar can do this")]
    NotMember,
    #[msg("This member is due nothing")]
    NothingDue,
    #[msg("Amount is out of range")]
    AmountOutOfRange,
}
