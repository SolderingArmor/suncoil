# commitment_pool

People lock tokens until a date. Those who leave early pay those who stay.

`Pool`, seeds `"pool", creator, id`: `creator: address`, `id: u64`, `mint: address`, `end_time: i64`, `total: u64`
(tokens deposited by the present members, without penalties). It has a token account.
`Member`, seeds `"member", pool, owner`: `pool: address`, `owner: address`, `amount: u64` (own deposits).

- `create_pool(id: u64, end_time: i64)` — accounts `creator` (signer), `mint`, `pool`, `vault`. `end_time` is in the future.
- `join(amount: u64)` — accounts `owner` (signer), `pool`, `member`, `owner_tokens`, `vault`. Before `end_time`. Deposits tokens (more than 0).
  Joining again adds to the deposit; what the member has earned so far is kept.
- `leave()` — accounts `owner` (signer), `pool`, `member`, `owner_tokens`, `vault`. Before `end_time`. Pays the deposit less a penalty of
  10 % (rounded up), plus what the member has earned from penalties. The penalty is shared among the members who
  are in the pool at this moment, without the one who leaves, in proportion to their deposits. If there is no other member,
  there is no penalty.
- `finish()` — the same accounts as `leave`. From `end_time` on. Pays the deposit and what the member has earned.

`leave` and `finish` close the member account; the SOL for its storage goes to the owner. People who join after somebody left get nothing of that
penalty. What members earn is rounded down, by at most 2 base units for each penalty. Every member can always be paid in full.
