# p2p_loan

A loan between two people, with other tokens as security.

`Loan`, seeds `"loan", borrower, id`: `borrower: address`, `lender: address` (all zeros until funded), `id: u64`, `collateral_mint: address`, `loan_mint: address`,
`collateral: u64`, `principal: u64`, `repayment: u64`, `duration: i64`, `due_at: i64` (0 until funded). It has a token account for the collateral.

- `request(id: u64, collateral: u64, principal: u64, repayment: u64, duration: i64)` — accounts `borrower` (signer), `collateral_mint`, `loan_mint`, `loan`, `borrower_collateral`, `vault`.
  Locks the collateral. All numbers are more than 0, `repayment` is at least `principal`, the mints are different.
- `fund()` — accounts `lender` (signer), `loan`, `lender_tokens`, `borrower_tokens`. Once: moves the principal from the lender to a token account of the borrower. Due at now + `duration`.
- `repay()` — accounts `borrower` (signer), `loan`, `borrower_tokens`, `lender_tokens`, `borrower_collateral`, `vault`. Up to and including `due_at`: moves the repayment to a token account of the lender; the
  collateral goes back to the borrower.
- `claim()` — accounts `lender` (signer), `borrower`, `loan`, `lender_collateral`, `vault`. After `due_at`, if not repaid: the lender gets the collateral.
- `cancel()` — accounts `borrower` (signer), `loan`, `borrower_collateral`, `vault`. Before it is funded: the collateral goes back.

The last three close the vault and the loan; the SOL for their storage goes to the borrower.
