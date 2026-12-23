//! Errors of the program.

use anchor_lang::prelude::*;

#[error_code]
pub enum ErrorCode {
    #[msg("The amount must be more than 0")]
    ZeroAmount,
    #[msg("The expiry date must be in the future")]
    ExpiryNotInFuture,
    #[msg("The card has expired")]
    Expired,
    #[msg("The card has not expired yet")]
    NotExpired,
    #[msg("The card does not hold that much")]
    InsufficientBalance,
    #[msg("The balance of the card would become too large")]
    BalanceOverflow,
    #[msg("Only the recipient of the card can spend from it")]
    NotRecipient,
    #[msg("Only the issuer of the card can get a refund")]
    NotIssuer,
    #[msg("A card cannot pay itself")]
    ShopIsCard,
}
