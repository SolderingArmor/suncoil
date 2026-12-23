# guarded_vault

SOL that leaves only after a delay, watched by a guardian.

`Vault`, seeds `"vault", creator, id`: `creator: address`, `id: u64`, `owner: address`, `pending_owner: address` (all zeros if none), `guardian: address`, `delay: i64`, `frozen: bool`, `balance: u64`,
`request_amount: u64` (0 if there is no request), `request_to: address`, `request_ready_at: i64`.

- `create(id: u64, delay: i64)` — accounts `creator` (signer), `guardian`, `vault`. The creator is the first owner. The delay is not negative. The guardian is somebody else.
- `deposit(amount: u64)` — accounts `payer` (signer), `vault`. Anybody adds SOL (more than 0), which counts in `balance`.
- `request(amount: u64, to: address)` — accounts `owner` (signer), `vault`. Not while frozen. Asks to pay `amount` (more than 0) to `to`, from now + `delay` on. Replaces an earlier request.
- `execute()` — accounts `owner` (signer), `to`, `vault`. Not while frozen. Pays the request when its time has come, once. Fails if it is more than `balance`.
- `freeze()` — accounts `guardian` (signer), `vault`. Freezes the vault and deletes the request.
- `unfreeze()` — accounts `owner` (signer), `guardian` (signer), `vault`.
- `propose_owner(new_owner: address)` — accounts `owner` (signer), `vault`. Replaces an earlier proposal; all zeros takes it back. The guardian cannot be proposed.
- `accept_owner()` — accounts `new_owner` (signer), `vault`. The proposed person becomes the owner; the proposal and any request are deleted.
