# bounty

A reward for work, with a bond of the worker and a judge.

`Bounty`, seeds `"bounty", poster, id`: `poster: address`, `judge: address`, `worker: address` (all zeros while nobody has accepted),
`id: u64`, `reward: u64`, `bond: u64`, `work_seconds: i64`, `deadline: i64` (0 while nobody has accepted).

- `post(id: u64, reward: u64, bond: u64, work_seconds: i64)` — accounts `poster` (signer), `judge`, `bounty`. Moves the reward (more than
  0) into the new bounty. The bond may be 0. `work_seconds` is more than 0.
- `accept()` — accounts `worker` (signer), `bounty`. If nobody has accepted: moves the bond from the worker into the bounty and sets the
  deadline to now + `work_seconds`. The poster cannot be the worker.
- `approve()` — accounts `poster` (signer), `worker`, `bounty`. At any time after somebody accepted: the worker gets reward and bond.
- `decide(worker_part: u64)` — accounts `judge` (signer), `poster`, `worker`, `bounty`. After somebody accepted, up to and including the deadline: the worker
  gets `worker_part` of reward and bond together, the poster the rest.
- `expire()` — accounts `poster` (signer), `bounty`. After the deadline: the poster gets reward and bond.
- `cancel()` — accounts `poster` (signer), `bounty`. While nobody has accepted: the poster gets the reward back.

The last four close the bounty; the SOL for its storage goes to the poster.
