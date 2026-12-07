# Suncoil

Write Solana programs in typed Python, compiled to native Solana programs.
A snake (Python) coiled around the sun (Sol).

```python
from suncoil import Address, Init, Mut, Payer, Signer, account, instruction, require, u64


@account
class Counter:
    authority: Address
    count: u64


@instruction
def initialize(authority: Payer, counter: Init[Counter]) -> None:
    counter.authority = authority.key
    counter.count = 0


@instruction
def increment(authority: Signer, counter: Mut[Counter], amount: u64) -> None:
    require(counter.authority == authority.key, "only the authority can increment")
    counter.count += amount
```

Programs are plain Python: editors, `mypy --strict` and CPython accept them
unchanged.

## Status

Early development. A first subset of the language compiles end to end:
type checking with diagnostics, then Rust on
[Pinocchio](https://github.com/anza-xyz/pinocchio), built with
`cargo build-sbf` and tested in LiteSVM, including PDA accounts. Closing
accounts, system transfers and a test command are next.
Not usable for real programs yet.

```bash
uv sync
uv run suncoil check examples/counter.py   # type-check, report errors
uv run suncoil ir examples/counter.py      # print the typed IR
uv run suncoil emit examples/counter.py    # write the Rust crate to target/suncoil/counter
uv run suncoil build examples/counter.py   # ... and build the .so (needs the Solana CLI)
uv run pytest                              # run the tests
```

## Documentation

- Design: [docs/DESIGN.md](docs/DESIGN.md)
- Decisions: [docs/decisions/](docs/decisions/)
- Prior art and lessons learned: [docs/research/landscape-2026-12.md](docs/research/landscape-2026-12.md)
- Back-end spike: [spikes/0001-backend](spikes/0001-backend/README.md)
