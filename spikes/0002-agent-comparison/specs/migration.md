# migration

Holders exchange an old token for a new one.

`Migration`, seeds `"migration", admin, id`: `admin: address`, `id: u64`, `old_mint: address`, `new_mint: address`, `numerator: u64`,
`denominator: u64`, `ends_at: i64`, `paused: bool`. It has a token account for the new token.

- `start(id: u64, numerator: u64, denominator: u64, ends_at: i64)` — accounts `admin` (signer), `old_mint`, `new_mint`, `migration`, `vault`. Both numbers
  are more than 0, the mints are different, `ends_at` is in the future. The admin then fills the vault with an ordinary token transfer.
- `swap(amount: u64)` — accounts `holder` (signer), `migration`, `old_mint`, `holder_old`, `holder_new`, `vault`. Before `ends_at` and not while paused. Burns `amount` old tokens of the holder
  and pays `amount * numerator / denominator` new ones, rounded down, for every `u64` amount for which the result fits into `u64`. Fails if the result is 0.
- `set_paused(paused: bool)` — accounts `admin` (signer), `migration`.
- `finish()` — accounts `admin` (signer), `migration`, `admin_new`, `vault`. From `ends_at` on. The admin gets the new tokens that are left; the vault and the migration are closed, also for the admin.
