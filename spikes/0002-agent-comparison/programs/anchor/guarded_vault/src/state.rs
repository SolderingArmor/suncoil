//! Accounts of the program.

use anchor_lang::prelude::*;

/// SOL of an owner, held by the account itself on top of its rent.
///
/// The account always holds at least its rent-exempt minimum plus `balance`.
/// SOL that arrives by other ways than `deposit` is not counted.
#[account]
#[derive(InitSpace)]
pub struct Vault {
    pub creator: Pubkey,
    pub id: u64,
    pub owner: Pubkey,
    /// All zeros if nobody is proposed.
    pub pending_owner: Pubkey,
    /// Never the same as `owner` or `pending_owner`.
    pub guardian: Pubkey,
    /// Seconds between a request and its payment.
    pub delay: i64,
    pub frozen: bool,
    pub balance: u64,
    /// 0 if there is no request.
    pub request_amount: u64,
    pub request_to: Pubkey,
    pub request_ready_at: i64,
    pub bump: u8,
}

impl Vault {
    /// Deletes the request, if there is one.
    pub fn clear_request(&mut self) {
        self.request_amount = 0;
        self.request_to = Pubkey::default();
        self.request_ready_at = 0;
    }
}
