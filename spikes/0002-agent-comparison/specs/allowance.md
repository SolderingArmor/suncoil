# allowance

A treasury whose owner lets others spend a little every day.

`Treasury`, seeds `"treasury", owner, id`: `owner: address`, `id: u64`, `mint: address`. It has a token account, which anybody can fill with an ordinary token transfer.
`Spender`, seeds `"spender", treasury, spender`: `treasury: address`, `spender: address`, `daily_limit: u64`, `day: i64`, `spent: u64` (on that day).

- `create_treasury(id: u64)` — accounts `owner` (signer), `mint`, `treasury`, `vault`.
- `set_spender(daily_limit: u64)` — accounts `owner` (signer), `spender`, `treasury`, `permission`. Creates the `Spender` account, here named `permission`, or changes its limit. What was already spent today still counts.
- `remove_spender()` — accounts `owner` (signer), `spender`, `treasury`, `permission`. Closes it; the SOL for its storage goes to the owner.
- `spend(amount: u64)` — accounts `spender` (signer), `treasury`, `permission`, `vault`, `recipient_tokens`. Pays tokens (more than 0) to anybody. All payments of one spender on one day (Unix time divided by 86400, rounded down) are at most `daily_limit`.
- `withdraw(amount: u64)` — accounts `owner` (signer), `treasury`, `vault`, `owner_tokens`. The owner takes any amount.
