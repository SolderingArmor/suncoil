# group_buy

A sale that happens only if enough units are ordered.

`Sale`, seeds `"sale", seller, id`: `seller: address`, `id: u64`, `mint: address`, `unit_price: u64`, `min_units: u64`, `max_units: u64`, `units: u64` (ordered so far), `deadline: i64`, `claimed: bool`. It has a token account.
`Order`, seeds `"order", sale, buyer`: `sale: address`, `buyer: address`, `units: u64`.

- `open_sale(id: u64, unit_price: u64, min_units: u64, max_units: u64, deadline: i64)` — accounts `seller` (signer), `mint`, `sale`, `vault`. The price and `min_units` are more than 0,
  `max_units` is at least `min_units`, the deadline is in the future.
- `order(units: u64)` — accounts `buyer` (signer), `sale`, `order`, `buyer_tokens`, `vault`. Before the deadline. Pays `units * unit_price` tokens into the vault. All orders together are at most `max_units`. More than 0; ordering again adds to the order.
- `claim()` — accounts `seller` (signer), `sale`, `seller_tokens`, `vault`. From the deadline on, once, if at least `min_units` are ordered: the seller gets the price of all ordered units.
- `refund()` — accounts `buyer` (signer), `sale`, `order`, `buyer_tokens`, `vault`. From the deadline on, if fewer than `min_units` are ordered: the buyer gets their payment back. The order is closed; the SOL for its storage goes to the buyer.
