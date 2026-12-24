# Suncoil

Write Solana programs in typed Python, compiled to native Solana programs.
A snake (Python) coiled around the sun (Sol).

> **Suncoil is a study project, not ready for production.** It exists to learn
> how compilers and Solana work, and because it is fun. Nobody has audited it,
> and it comes without support or promises. Please play with it, read it and
> learn from it, on a local chain or devnet, but **do not use it with real
> money**. For that, use [Anchor](https://www.anchor-lang.com/).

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

Version 0.0.1, a study project. It can write, test, build and deploy programs, and
has [70 examples](https://github.com/SolderingArmor/suncoil/blob/main/examples/README.md) and many tests, but no audit, and none is
planned. It was tested on Linux, with local chains only. Any version may change
anything.

## Try it

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and the
[Solana CLI](https://solana.com/docs/intro/installation).

```bash
uv tool install "suncoil[test]"
suncoil doctor                      # is everything there?
```

To change Suncoil itself, clone [its repository](https://github.com/SolderingArmor/suncoil) and use
`uv tool install --editable ".[test]"` in that folder instead.

Then, anywhere:

```bash
suncoil new bank --template vault   # or another one of the examples
cd bank
uv run suncoil test
```

## Documentation

- **[Tutorial](https://github.com/SolderingArmor/suncoil/blob/main/docs/TUTORIAL.md): your first program, step by step.** No
  knowledge of Solana needed.
- [Examples](https://github.com/SolderingArmor/suncoil/blob/main/examples/README.md): programs with tests, from a counter to
  a token swap
- [Cookbook](https://github.com/SolderingArmor/suncoil/blob/main/docs/COOKBOOK.md): short solutions for common tasks
- [Guide](https://github.com/SolderingArmor/suncoil/blob/main/docs/GUIDE.md): the whole language, tests, clients, deployment
- [Reference](https://github.com/SolderingArmor/suncoil/blob/main/docs/REFERENCE.md): every function, and every error with its
  cause

For contributors: [design](https://github.com/SolderingArmor/suncoil/blob/main/docs/DESIGN.md), [decisions](https://github.com/SolderingArmor/suncoil/tree/main/docs/decisions),
[prior art and lessons learned](https://github.com/SolderingArmor/suncoil/blob/main/docs/research/landscape-2026-12.md).

## License

[Apache-2.0](https://github.com/SolderingArmor/suncoil/blob/main/LICENSE)
