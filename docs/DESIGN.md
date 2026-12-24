# Suncoil — Design

**Suncoil** lets developers write Solana programs in typed Python and compile
them to native Solana programs. The name: a snake (Python) coiled around the
sun (Sol).

This document records **what** we are building and **why**. Decisions are
marked **Decided**; the rest are in [Open questions](#10-open-questions).
Prior art and lessons from earlier projects are in
[research/landscape-2026-12.md](research/landscape-2026-12.md).

---

## 1. Goals and non-goals

**Decided (2026-12-24): Suncoil is a study project.** It is published to be
read, tried and learned from, not to hold real money: writing Rust has become
easy with AI tools, and a comparison ([spike 0002](../spikes/0002-agent-comparison/README.md))
found no clear advantage of Suncoil over Anchor there. So no audit and no
promise of stable versions are planned. Correctness still matters: a wrong
compiler teaches wrong things.

### Goals
- **Complete enough for real programs**, so that it teaches how they work.
- **Valid Python syntax.** A Suncoil program is a `.py` file that editors,
  linters, `mypy`/`pyright` and CPython accept unchanged. No new keywords;
  everything is expressed with type annotations, decorators and a small
  library of types.
- **A rich language**: classes with methods, strings, byte
  strings, maps, growable data, enums, `Option`, comprehensions, ternaries.
- **Safe by default**: the compiler generates every account check (signer,
  writable, owner, type, size, PDA seeds) from type signatures.
- **Best-in-class test loop**: `pytest` against a fast local Solana VM, plus
  running the program as plain Python for step-through debugging.
- **Works reliably everywhere**: Linux, macOS, Windows, across a tested
  range of toolchain versions (see [Toolchain policy](#6-reliability)).
- **Fits the existing ecosystem**: Anchor-compatible IDL and account layout,
  so explorers, wallets and Anchor clients work with Suncoil programs.

### Non-goals
- Running real CPython on chain (too slow, non-deterministic, unmeterable).
- Dynamic Python features: `eval`/`exec`, arbitrary imports, floats,
  reflection, metaclasses.
- Supporting chains other than Solana (for now).

### Target users
Python developers who want to build on Solana without learning Rust first,
and Solana teams who want quick, readable programs and tests.

---

## 2. Programming model (Anchor-style, Solana account model)

Solana programs are **stateless code**; state lives in **data accounts**
owned by the program. Suncoil maps this directly:

- `@account` classes define the layout of data accounts.
- `@instruction` functions are the program's entry points. Their parameters
  declare which accounts the instruction uses and how.

```python
from suncoil import account, instruction, Mut, Init, Payer, Seed, Signer, Address, u64, require

@account
class Vault:
    owner: Address
    balance: u64

    def seeds(self) -> tuple[Seed, ...]:           # every Vault lives at this PDA
        return ("vault", self.owner)

    def deposit(self, amount: u64) -> None:        # methods are supported
        self.balance += amount                     # overflow-checked

@instruction
def open_vault(owner: Payer, vault: Init[Vault]) -> None:
    vault.owner = owner.key

@instruction
def deposit(owner: Signer, vault: Mut[Vault], amount: u64) -> None:
    require(vault.owner == owner.key, "not your vault")
    vault.deposit(amount)
```

### Account parameter types
| Type | Meaning | Generated checks |
|---|---|---|
| `Vault` | read-only account of this program | owner == program, discriminator, size |
| `Mut[Vault]` | writable | + writable flag |
| `Init[Vault]` | create the account in this instruction | system-owned, uninitialized, rent paid by the `Payer` |
| class with `seeds()` | every account of the type is at a program-derived address ([ADR 0003](decisions/0003-pda-seeds-and-payer.md)) | address == PDA(seeds), canonical bump (stored) |
| `Signer` | must have signed the transaction | signer flag |
| `Payer` | a `Signer` that pays for `Init` accounts | signer and writable flags |
| `InitIfNeeded[Vault]` | create the account, or use the one that exists | as `Init` or `Mut`; seeds checked again after the body |
| `Wallet` | a wallet, or a PDA without data | owned by the System Program |
| `TokenAccount`, `Mint` | SPL Token or Token-2022 | owner, size, initialized |
| `Program` | another program, for cross-program calls | executable |
| `AnyAccount` | any account | none: the program checks it |
| `list[AnyAccount]` | all further accounts | none |
| `Annotated[X, At(address)]` | one fixed account | + address |

Accounts are closed with `close_account(vault, owner)`. Regular parameters
(`amount: u64`) are instruction data, deserialized with Borsh. The
[guide](GUIDE.md) describes all of this for users.

### Errors and events
- `require(cond, "message")`; messages get error codes from 6000, in order of
  first use, and are in the IDL. `raise ValueError("message")` does the same
  without a condition.
- `emit(Event(...))` for typed events (Anchor event format).

---

## 3. Language

A statically typed subset of Python. Every function parameter, return and
class field is annotated; local variables are inferred.

The language as implemented is in the [guide](GUIDE.md); decisions about it
are in [ADR 0004](decisions/0004-language-client-and-tools.md). This section
is the wider plan: data enums are not implemented.

### Types
- **Integers**: `u8 … u128`, `i8 … i128`, all overflow-checked (overflow
  aborts the transaction). Python `int` literals adapt to the target type.
  No floats.
- `bool`, `Address`, `bytes`, `str` (UTF-8).
- `tuple[...]`, `Option[T]`, enums (unit and data variants).
- **Containers**:
  - `Array[T, N]` — fixed size.
  - `Vec[T]` — growable; stored length-prefixed. Growing an account's data
    uses Solana's account resize (`realloc`) with rent top-up.
  - Maps — two flavours: `dict[K, V]` and `set[T]` with a maximum size inside of
    an account, in the order of insertion, and **PDA-backed maps** where each entry is its own account
    (`seeds = [prefix, key]`). The latter is the idiomatic, parallel-friendly
    Solana pattern and the docs should teach it.
- User classes: plain data classes (nested structs) and `@account` classes,
  both with methods and inheritance.

### Integer semantics — **Decided** (2026-12-04)
- Mixing integer types is an error; conversions are explicit and checked
  (`u64(x)`). Literals take the type of the other operand or the target and
  must fit it.
- `//` and `%` follow **Python** semantics (floor division; the remainder
  has the sign of the divisor), not Rust's truncation, so a program behaves
  the same compiled and as plain Python. `/` is rejected with a hint.
- All arithmetic and conversions are checked; failures abort the transaction.

### How programs stay valid for type checkers — **Decided** (2026-12-04)
- `Mut[T]` and `Init[T]` are generic `Annotated[T, ...]` aliases, so mypy
  and pyright see `Mut[Counter]` as `Counter` and still check field names
  and types.
- For type checkers the integer types are aliases of `int`, so ordinary
  arithmetic type-checks; the Suncoil compiler enforces the stricter rules
  (no mixing, ranges). At runtime they are distinct range-checked classes.
- Every example is tested with `mypy --strict`.
- Consequence: type parameters must be types. `Pda[Vault, "vault", owner]`
  does not type-check (`owner` is a variable), so PDA seeds are a
  `seeds(self)` method on the account class and the payer is a `Payer`
  parameter ([ADR 0003](decisions/0003-pda-seeds-and-payer.md)).

### Statements and expressions
`if/elif/else`, ternary `a if c else b`, `for x in ...`, `while`,
`break`/`continue`, `assert`, list/dict comprehensions over known-size or
`Vec` data, f-strings for log messages, helper functions, and builtins
`len`, `range`, `min`, `max`, `sum`, `abs`, `enumerate`, `zip`.

**Front end v0** (implemented) covers: integer types, `bool`, `Address`;
`@account` classes with fields; `@instruction` with `Signer`, plain,
`Mut[...]` and `Init[...]` accounts and data arguments; locals (inferred or
annotated); `if/elif/else`; ternaries; `+ - * // %`, comparisons,
`and/or/not`; checked conversions; `require(cond, "message")` with user
error codes from 6000. `Init[T]` creates the account, paid for by the
instruction's `Payer`, and the System Program account is added implicitly.
For a class without `seeds()` the new account is a keypair account and must
sign. Classes with `seeds()` are PDA types (ADR 0003, implemented in step 4):
the account is created at the PDA of the seeds and its bump is stored.

**Python idioms** (`sum`, `match`, `a, b = b, a`, comprehensions, `zip`) are
rewritten into loops, conditions and assignments before they are checked
(`idioms.py`). The rules for types and for shared objects then exist only once.
Two decisions differ from Python on purpose:
- Lists, text and bytes can be conditions; numbers and optional values cannot,
  because `if amount` and `maybe or default` treat 0 like a missing value.
- A variable that is first assigned inside an `if` exists after it only if
  every branch assigns it with the same type.

### Not supported
Floats, `eval`/`exec`, arbitrary imports (only `suncoil` and the program's
own modules), `try/except` (failures abort the transaction), generators
beyond comprehensions and `@contextmanager`, functions as values that are
stored or returned, recursion.

---

## 4. Compiler architecture

```
program.py ──parse──► AST ──resolve + type check──► typed IR ──lower──► back end ──► program.so
                                                         │
                                                         ├──► IDL (Anchor-compatible JSON)
                                                                  ├──► Python client (reads the IDL)
                                                                  └──► TypeScript client (one file)
```

- **Parsing**: source must be valid Python, so the standard `ast` module (or
  `ruff_python_parser` if the compiler is written in Rust) gives a complete
  syntax tree for free.
- **Front end** (name resolution, type checking, account-constraint analysis)
  is independent of the back end.
- **Diagnostics** always point to the Python file, line and column, with a
  plain-English explanation and, where possible, a suggested fix. Each has a
  stable code: `SC01xx` syntax and unsupported features, `SC02xx` names and
  imports, `SC03xx` types, `SC04xx` accounts and instructions. One run
  reports as many errors as possible.
- **Typed IR** (`suncoil/compiler/ir.py`) is the contract between front and
  back end: every expression has a concrete type, every account parameter
  lists the checks to generate, every node keeps its source span.
  `suncoil ir file.py` prints it.
- **Back end**: generated Rust on Pinocchio, built with `cargo build-sbf`
  and a pinned platform-tools version; generated code calls a small
  `suncoil-rt` crate. **Decided**, see
  [ADR 0001](decisions/0001-backend-rust-pinocchio.md).
- **Compiler language**: Python. **Decided**, see
  [ADR 0002](decisions/0002-compiler-language-python.md).

**Back end v0** (implemented, `suncoil/compiler/rust.py`). Decisions:

- **Output.** `suncoil emit` writes a self-contained Cargo crate (default
  `target/suncoil/<program>/`): `src/lib.rs`, a copy of `suncoil-rt`
  (`src/suncoil/runtime/`) and the shipped `Cargo.lock`. `suncoil build`
  also runs `cargo build-sbf`. Files are rewritten only when they change, so
  builds are incremental. The same program built in two different
  directories gives a byte-identical `.so` (checked for the counter).
- **Account copies.** Each program account is checked and decoded into a
  struct; the body works on these copies, and writable accounts are written
  back at the end, also after `return`. This is Anchor's model. Any error
  aborts the whole transaction, so a partial write is never observed.
- **Duplicate accounts.** Because of the copies, the same account passed to
  two program-account parameters is rejected when either is writable
  (Anchor `ConstraintDuplicateMutableAccount`, 2040).
- **Errors.** Account and data errors use Anchor codes. Overflow, underflow
  and division by zero return Solana's built-in `ArithmeticOverflow`, which
  keeps them apart from user codes (6000 and up). Out-of-range conversions
  return Anchor's `InvalidNumericConversion` (4102). A `bool` byte other than
  0 or 1 is rejected (102 in instruction data, 3003 in an account).
- **Exact sizes.** An account must have exactly its type's size (3003); text
  and lists have room for their largest size.
- **`Init` (keypair).** The account must sign and be system-owned (3011).
  As in Anchor, an address that already holds lamports is topped up,
  allocated and assigned, so sending lamports to it cannot block creation.
- **`Init` (PDA).** After the body, the seeds are computed from the new
  account's fields; the address must be their canonical PDA (2006). The
  program then creates the account, signing with the seeds and the bump,
  and stores the bump. The bump search uses SHA-256 and an on-curve check
  per candidate (`derive_program_address`) rather than the
  `find_program_address` syscall, which costs 1500 CU per candidate. Every
  later load re-derives the address from the seeds and the stored bump
  with one SHA-256 (2006).
- **Messages.** Failures log the Python file and line, or the account at
  fault ([ADR 0004](decisions/0004-language-client-and-tools.md)).

---

## 5. Testing and developer experience

- `suncoil test` runs `pytest` against **LiteSVM** (an in-process Solana VM):
  milliseconds per test, no validator.
- **Python execution mode** (planned): the same program runs under CPython with a
  simulated account store, so developers can set breakpoints and step
  through instructions in VS Code / PyCharm. A conformance test suite checks
  that Python mode and the compiled program behave identically.
- Fixtures for keypairs, airdrops, PDAs, clock manipulation.
- **Toolchain check (canary)**: Suncoil checks that the toolchain **works**,
  not only that the tools exist: it builds a small canary program and runs
  it in LiteSVM, then reports versions as supported, untested (warning) or
  known-bad (error with a fix). PythSol's `doctor` reported green on a
  toolchain that produced crashing programs.
  - **Automatic**: `suncoil build` and `suncoil test` run the check on first
    use and whenever a toolchain version changes. The result is cached per
    toolchain fingerprint (tool versions and paths), so normal builds pay
    nothing. Users never need to remember to run it.
  - **On demand**: `suncoil doctor` runs the full check and prints a report
    for bug reports, CI logs and support; `--json` for machine-readable
    output. The name follows the common CLI convention (`flutter doctor`,
    `brew doctor`).
- **Automatic attacks** (`pytest --attack`): the transactions of the usual
  tests are the starting point, because they already have the right accounts.
  Whether a stranger may send an instruction depends on the program, so the
  tool cannot decide it; it lists what worked, and a reviewed list
  (`--attack-known`) turns every new opening into a failure. Only a missing
  signature that is not noticed, and a crash, always count as problems.
- `suncoil new` templates: counter, vault, escrow, coin, multisig, voting.
- `suncoil build`, `deploy`, `idl`, `client`.

---

## 6. Reliability

### Toolchain policy — **Decided** (2026-12-04)

Flexible for users, pinned where it matters, verified by behaviour.

- **User-facing tools use supported ranges**, not exact versions (e.g.
  Python 3.11–3.14, a range of Solana CLI versions). CI tests the oldest and
  newest of each range. Versions with known problems go on a known-bad list
  that `doctor` reports with an upgrade hint.
- **Suncoil pins its own build toolchain.** It asks for a specific,
  known-good platform-tools version when it builds (with the Rust back end:
  `cargo build-sbf --tools-version`, which installs into its own cache), so
  the user's installed Solana CLI version does not change the compiled code.
  Crates used by generated code are pinned by a lockfile Suncoil ships.
- **Behaviour is the real check**: the canary check (see §5) builds and
  runs a small program, automatically on first build and on toolchain
  changes, or on demand via `suncoil doctor`. An untested version that
  passes is allowed with a warning.
- **Exact pins only for verifiable builds**: an opt-in `--verifiable` mode
  pins everything so identical input gives a byte-identical `.so`.

*Why:* requiring exact versions would make installation fragile and push
away users who already have a Solana setup. PythSol showed the real risk is
a toolchain that is installed but produces broken programs, which version
checks alone do not catch; pinning the build toolchain and running a canary
do.

### Testing and builds

- CI matrix: Linux, macOS, Windows × oldest/newest supported Python ×
  oldest/newest supported Solana CLI, plus the pinned build toolchain.
- Every example and template is built **and executed** in LiteSVM in CI, and
  smoke-tested on devnet before releases.
- Random damage to source files: the compiler answers with an error or a
  program, never with a failure of its own (`test_broken_source.py`).
- `tests/missing_checks.py` turns off each `require` of the examples and
  reports those that no test and no attack misses.
- Deterministic builds: identical input → identical `.so`, with hashes in a
  build manifest; guaranteed byte-for-byte in `--verifiable` mode (enables
  verified builds).

---

## 7. Security

- All account checks generated from types; there is no way to access an
  account without them.
- Canonical PDA bumps only (no user-supplied bumps accepted unchecked).
- Checked arithmetic everywhere; explicit `wrapping_*` helpers when needed.
- Re-initialization, type-confusion (discriminator) and duplicate-mutable-
  account checks.
- A "common Solana exploits" test suite (missing signer, owner spoofing,
  type confusion, PDA substitution, arbitrary CPI) that every release must
  reject.

---

## 8. Ecosystem compatibility

- Anchor-compatible discriminators, account layout (Borsh) and IDL, so
  Anchor TypeScript clients, explorers and indexers work out of the box.
- Cross-program calls to SPL Token, Token-2022, Associated Token Account and
  System programs in v1; calls into arbitrary Anchor programs via their IDL
  later.

---

## 9. Roadmap

1. **Spike: back end decision** — compile a hand-written counter via each
   candidate back end, run it in LiteSVM, compare effort/reliability/build
   time. *Done:* [spike 0001](../spikes/0001-backend/README.md).
2. **Front end v0** — parser, type checker, diagnostics for integers,
   `@account`, `@instruction`, `Signer`, `Mut`, `Init`, `require`. *Done.*
3. **Back end v0** — counter program builds and runs in LiteSVM. *Done*
   (`suncoil emit`, `suncoil build`); `suncoil test` moved to step 4.
4. **PDAs, close, system transfers, errors, events**; vault and escrow
   examples; `suncoil test`. *Done.*
5. **Rich types** — methods, structs, enums, optional values, text, bytes,
   lists. *Done.*
6. **CPI** — any program, SPL Token, Token-2022; examples. *Done.*
7. **IDL and clients** (Python, TypeScript), `suncoil deploy`, `doctor` with
   the canary check. *Done;* tested with a local validator, not yet on devnet.
8. ~~CI matrix~~ — **Decided (2026-12-24)**: no CI for a study project. The
   tests run locally, on Linux. Where this document mentions CI, it describes
   the earlier plan.
9. **Publish** as a study project, in the Python package index. An independent
   security review is not planned (see [Goals](#1-goals-and-non-goals)).
10. **Python execution mode** + conformance suite.
11. Enums with values, verifiable builds. Maps and optional accounts are *done.*
12. **Docs site + playground**.

---

## 10. Open questions

1. ~~Back end~~ — **Decided**: generate Rust on Pinocchio
   ([ADR 0001](decisions/0001-backend-rust-pinocchio.md)).
2. ~~Compiler implementation language~~ — **Decided**: Python
   ([ADR 0002](decisions/0002-compiler-language-python.md)).
3. How far to go with Anchor compatibility vs a leaner own format.
4. Semantics and syntax for PDA-backed maps. In accounts, `dict` and `set` are
   implemented.
5. ~~License~~ — **Decided**: Apache-2.0. It is permissive, includes a patent
   grant, and is common for Solana tools.
6. ~~PDA and payer syntax~~ — **Decided**: seeds are a `seeds(self)` method
   on the `@account` class; rent is paid by an explicit `Payer` parameter
   ([ADR 0003](decisions/0003-pda-seeds-and-payer.md)).
