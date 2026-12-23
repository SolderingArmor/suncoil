# gift_card

SOL that one person can spend until a date.

`GiftCard`, seeds `"card", issuer, id`: `issuer: address`, `recipient: address`, `id: u64`,
`balance: u64`, `expires_at: i64`.

- `create(id: u64, amount: u64, expires_at: i64)` — accounts `issuer` (signer), `recipient`, `card`.
  Moves `amount` (more than 0) from the issuer into the new card. `expires_at` is in the future.
- `top_up(amount: u64)` — accounts `payer` (signer), `card`. Anybody adds SOL (more than 0), up to and including `expires_at`.
- `spend(amount: u64)` — accounts `recipient` (signer), `shop`, `card`. Pays `amount` (more than 0, at most the
  balance) to any `shop`, up to and including `expires_at`.
- `refund()` — accounts `issuer` (signer), `card`. After `expires_at` the issuer gets everything that is left, and the
  card is closed, also for the issuer.
