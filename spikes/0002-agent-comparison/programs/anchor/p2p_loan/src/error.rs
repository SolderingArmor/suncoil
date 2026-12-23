//! Errors of the program.

use anchor_lang::prelude::*;

/// Reasons for the program to refuse an instruction.
#[error_code]
pub enum ErrorCode {
    #[msg("Every number of a loan has to be more than 0")]
    NotPositive,
    #[msg("The repayment has to be at least the principal")]
    RepaymentTooSmall,
    #[msg("The collateral and the loan need different mints")]
    SameMint,
    #[msg("The loan is already funded")]
    AlreadyFunded,
    #[msg("The loan is not funded yet")]
    NotFunded,
    #[msg("The due time is too far in the future")]
    DueTimeOverflow,
    #[msg("The loan is overdue and can no longer be repaid")]
    Overdue,
    #[msg("The loan is not overdue yet")]
    NotOverdue,
    #[msg("Only the borrower of the loan can do this")]
    NotBorrower,
    #[msg("Only the lender of the loan can do this")]
    NotLender,
    #[msg("This is not the vault of the loan")]
    WrongVault,
}
