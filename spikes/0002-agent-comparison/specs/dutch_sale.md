# dutch_sale

Tokens for SOL, at a price that falls until somebody buys.

`Sale`, seeds `"sale", seller, id`: `seller: address`, `id: u64`, `mint: address`, `start_price: u64`, `end_price: u64`, `start_time: i64`, `end_time: i64`, `remaining: u64`. It has a token account. Prices are lamports for 1,000,000 base units.

- `open(id: u64, amount: u64, start_price: u64, end_price: u64, start_time: i64, end_time: i64)` — accounts `seller` (signer), `mint`, `sale`, `seller_tokens`, `vault`. Moves `amount` tokens (more than 0) into the vault. `end_price` is more than 0 and at most `start_price`; `start_time` is before `end_time`.
- `buy(amount: u64, max_cost: u64)` — accounts `buyer` (signer), `seller`, `sale`, `buyer_tokens`, `vault`. From `start_time` on. The price now is `start_price - (start_price - end_price) * (now - start_time) / (end_time - start_time)`, where the
  subtracted part is rounded down; after `end_time` it stays at `end_price`. The buyer pays `amount * price / 1,000,000` lamports, rounded up, directly to the seller, and gets the tokens. `amount` is more than 0 and at most `remaining`. Fails if the cost is more than `max_cost`. Works for all `u64` values whose cost fits into `u64`.
- `cancel()` — accounts `seller` (signer), `sale`, `seller_tokens`, `vault`. At any time: the seller gets all tokens that are left. The vault and the sale are closed, also for the seller.
