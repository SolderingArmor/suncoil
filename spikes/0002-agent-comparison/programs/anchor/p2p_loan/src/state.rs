//! The account that the program stores for each loan.

use anchor_lang::prelude::*;
use anchor_spl::associated_token::get_associated_token_address;

/// A loan from its request until it is repaid, claimed or cancelled.
#[account]
#[derive(InitSpace)]
pub struct Loan {
    pub borrower: Pubkey,
    /// All zeros until the loan is funded.
    pub lender: Pubkey,
    pub id: u64,
    pub collateral_mint: Pubkey,
    pub loan_mint: Pubkey,
    pub collateral: u64,
    pub principal: u64,
    pub repayment: u64,
    /// Seconds between funding and the due time.
    pub duration: i64,
    /// Last second at which the loan can be repaid; 0 until it is funded.
    pub due_at: i64,
    pub bump: u8,
}

impl Loan {
    /// Whether a lender has paid out the principal.
    pub fn is_funded(&self) -> bool {
        self.lender != Pubkey::default()
    }

    /// Address of the token account with the collateral of the loan at `loan_address`.
    ///
    /// Anybody can create more token accounts that the loan owns, so mint and
    /// owner do not identify the vault; only this address does.
    pub fn vault_address(&self, loan_address: &Pubkey) -> Pubkey {
        get_associated_token_address(loan_address, &self.collateral_mint)
    }
}
