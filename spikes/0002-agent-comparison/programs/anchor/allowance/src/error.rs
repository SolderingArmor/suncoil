//! Errors of the program.

use anchor_lang::prelude::*;

#[error_code]
pub enum ErrorCode {
    #[msg("Only the owner of the treasury can do this")]
    NotTheOwner,
    #[msg("The amount has to be more than 0")]
    ZeroAmount,
    #[msg("The payment exceeds the daily limit of the spender")]
    DailyLimitExceeded,
    #[msg("The tokens cannot be paid to the vault itself")]
    PaymentToVault,
}
