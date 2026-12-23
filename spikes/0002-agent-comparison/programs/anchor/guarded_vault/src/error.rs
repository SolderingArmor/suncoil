//! Errors of the program.

use anchor_lang::prelude::*;

#[error_code]
pub enum VaultError {
    #[msg("The delay must not be negative")]
    NegativeDelay,
    #[msg("The guardian must be a person other than the owner")]
    InvalidGuardian,
    #[msg("The amount must be more than 0")]
    ZeroAmount,
    #[msg("Only the owner can do this")]
    NotOwner,
    #[msg("Only the guardian can do this")]
    NotGuardian,
    #[msg("Only the proposed owner can do this")]
    NotProposedOwner,
    #[msg("The vault is frozen")]
    Frozen,
    #[msg("There is no request")]
    NoRequest,
    #[msg("The time of the request has not come yet")]
    TooEarly,
    #[msg("This is not the recipient of the request")]
    WrongRecipient,
    #[msg("The vault cannot pay itself")]
    VaultIsRecipient,
    #[msg("The request is more than the balance")]
    InsufficientBalance,
    #[msg("The guardian cannot become the owner")]
    GuardianCannotOwn,
    #[msg("A number is out of range")]
    Overflow,
}
