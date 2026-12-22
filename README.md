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
unchanged. Suncoil checks accounts, types and overflow for you, and compiles
to small native programs.

Tests are plain Python too. They run the real program on a local chain, in
milliseconds:

```python
from suncoil.client import Keypair, LocalChain


def test_count(chain: LocalChain) -> None:
    program = chain.load("counter.py")
    alice, counter = chain.wallet(), Keypair()
    program.initialize(authority=alice, counter=counter)
    program.increment(authority=alice, counter=counter, amount=5)
    assert program.Counter.at(counter).count == 5
```

If something fails, you see why and where:
`counter.py:20: only the authority can increment (error 6000)`.

## What you get

- **The whole way**: `suncoil new`, `check`, `test`, `build`, `client`,
  `deploy`.
- **A language for real programs**: structs, enums, text, lists, PDAs, SOL,
  tokens (SPL Token and Token-2022), events, calls to any program, and Rust
  functions where you need them.
- **Clients**: Python for scripts and tests, and a generated TypeScript file
  without dependencies. The IDL is compatible with Anchor.
- **Few dependencies**: none for the compiler, one (solders) for the client.

## Status

Version 0.0.1: complete enough to write, test and deploy programs, but young
and **not audited**. Do not trust it with real money yet. It is tested on
Linux.

## Try it

You need Python 3.11+, [uv](https://docs.astral.sh/uv/) and the
[Solana CLI](https://solana.com/docs/intro/installation). In this repository:

```bash
uv sync
uv run suncoil doctor                       # is everything installed?
uv run suncoil check examples/vault.py
uv run pytest examples                      # build and test all examples
```

## Documentation

- **Guide: [docs/GUIDE.md](docs/GUIDE.md)**
- Examples with tests: [examples/](examples/)
- Design: [docs/DESIGN.md](docs/DESIGN.md)
- Decisions: [docs/decisions/](docs/decisions/)
- Prior art and lessons learned: [docs/research/landscape-2026-12.md](docs/research/landscape-2026-12.md)
- Back-end spike: [spikes/0001-backend](spikes/0001-backend/README.md)

## License

[Apache-2.0](LICENSE)
