# split_jar

A tip jar that two people share.

`Jar`, seeds `"jar", creator, id`: `creator: address`, `partner: address`, `id: u64`, `partner_bps: u16`,
`creator_due: u64`, `partner_due: u64`.

- `open(id: u64, partner_bps: u16)` — accounts `creator` (signer), `partner`, `jar`. `partner_bps` is the partner's part
  in 1/10000, at most 10000. Creator and partner are different people.
- `tip(amount: u64)` — accounts `tipper` (signer), `jar`. Moves SOL (more than 0) into the jar. The partner's part is
  rounded down; the creator is due the rest.
- `withdraw()` — accounts `member` (signer), `jar`. The creator or the partner takes all that they are due; it fails if
  that is nothing.
- `change_split(partner_bps: u16)` — accounts `creator` (signer), `partner` (signer), `jar`. Applies to later tips only.
