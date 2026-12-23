# ADR 0004: Language, client and tools for 0.1

- Status: accepted
- Date: 2026-12-22

## Context

After ADR 0003 the language covered integers and checked accounts. Real
programs also need richer values, tokens, calls to other programs, tests,
clients and deployment. The aim for all of these: easy to read, use, debug
and maintain, with as few dependencies as possible, and no kind of program
that cannot be written.

## Decisions

### Language

- **Python's own notation wherever it exists**: `Enum`, `T | None`, `list`,
  `bytes`, `assert`, `print`, f-strings, imports. Programs stay valid for
  mypy, so the compiler accepts nothing that Python's types reject (for
  example, `bytes` has no `append`).
- **Sizes are part of the type**: `Annotated[str, Max(32)]`. Accounts get
  room for the largest value once. This makes rent predictable and avoids
  resizing. Data is stored as Borsh, as in Anchor.
- **Checks come from parameter types.** Where Suncoil cannot check
  (`AnyAccount`), the name says so.
- **`raise`, but no `try`.** `raise ValueError("message")` stops a program like
  `require`, because that is what Python developers write first. The kind of
  exception is for the reader; clients see the message and its code. A
  failure undoes the whole transaction on Solana, so `try` could not work as
  in Python and is rejected.
- **An escape for everything**: `invoke` for any program, `read`, `write` and
  `resize` for any data, `@rust` for any code.
- **Python's order of evaluation**, including indexes in assignments. Where
  the compiled program would differ from Python (a variable changed after it
  was stored elsewhere, a list replaced inside a loop over it, keyword
  arguments with effects in another order), the compiler reports an error
  instead of choosing one.
- **Copies that Python would keep in step are an error to read** after the
  original changed (`best = book.bids[0]`, then `book.bids[0].size -= 5`). The
  compiler follows this per field, through branches, loops and calls. The
  alternative, references, would need rules like Rust's.
- **The same for two fields**: after `pool.last = pool.orders[0]`, changing one
  of them is an error, as Python would change both. `deepcopy` makes it clear
  that there are two.
- **Random programs are compared with Python** (`tests/backend/differential.py`):
  the same text runs compiled and in CPython, with range-checked integers. The
  compiler must reject a program, or both must give the same results. Programs
  that move money (`differential_money.py`) run against a model in Python of
  SOL, tokens and Suncoil's rules instead, because CPython has no accounts.
- **Constant lists are data of the program**, not copied into each use. They
  need `Exactly(...)`, because they never change; changing a variable that
  still is the constant is an error, as Python would change the constant.
- **Slices are copies** and clip like in Python. With constant bounds of a list
  of exact size, the size stays exact, so `digest[:8]` has 8 bytes.
- **Hashes and signed messages reject values that can be None.** Their encoding
  has an extra byte, which a client that hashes the plain value would not
  have, and the result would differ without an error.
- **Methods can use the account of `self`**, for `transfer_lamports(self, ...)`,
  because data and account are one object for the reader.
- **A divisor that is not a constant is read through `rt::divisor`**, because
  the code generator for BPF moves divisions in front of their check for zero.
  This costs two instructions.
- **Token calls check the program they call**: the owner of the token account or
  mint must be a token program, also for an `AnyAccount`. Otherwise a program of
  an attacker could be called with the signature of a PDA.
- **Token instructions get both token programs**, because one instruction can
  use tokens of both. `token_program` can be replaced by the caller;
  `token_2022_program` is fixed.
- **`mul_div` instead of silent widening**: `a * b // c` that needs more than
  128 bits is asked for by name, so its cost is visible.
- **Lists of accounts hold one account at a time**: `for box in boxes` loads,
  checks and saves each one, so the same account twice is not two copies.
- **Optional values where a value is needed** are unwrapped with a check at
  run time; mypy asks for an explicit test.

- **Other instructions of the transaction** are visible through a
  `Transaction` parameter. `calls(function, name=address)` compares the
  program, the discriminator and accounts by name, because checking these by
  hand with offsets is where such programs go wrong. `verifies(...)` accepts
  only a signature check whose parts are all in that one instruction.

### Tokens

- **`create_mint(name=...)` uses Token-2022**, which keeps the name in the mint
  itself. SPL Token would need another program and account for it.

### Safety

- Account data is a copy on the heap, written back at the end. Accounts
  passed to a call are stored before it and loaded again after it.
- Lamports that a program moved itself are made known to Solana with an empty
  transfer before new accounts are created, so both work in one instruction.
- **One account, one copy.** Two parameters must be different accounts if a
  change through one would be missed by the other, or if a payer's wallet
  would become a new account. An account of the program cannot be passed to a
  function as `AnyAccount` while it is writable, for the same reason.
- Accounts that the compiler adds have names in the generated code that no
  Python name can take.
- `transfer_lamports` out of an account must come after calls to other
  programs, because the runtime compares balances at each call. The compiler
  reports a wrong order.
- `close_account` empties the account and gives it back to the System
  Program, so it cannot be revived in the same transaction. Using a closed
  account is a compile error.
- `InitIfNeeded` needs seeds, which are verified again after the body.

### Errors

- Every failure logs the Python file and line, or the account at fault. This
  costs some program size, and saves the time it takes to find a bug.
- Anchor's codes where they exist, 5900 and up for Suncoil's own, 6000 and up
  for `require`.

### Build

- Programs are built for **SBPF v3**. All clusters refuse new programs with an
  older version (SIMD-0500), although `cargo-build-sbf` still builds v0 by
  default and LiteSVM accepts it. A test deploys to `solana-test-validator`
  to notice such differences.
- `cargo-build-sbf` succeeds even if a function needs too much stack.
  Suncoil makes this an error that names the function.

### Python

- **Common Python works, or gives an error with a hint.** What a program does
  never differs from what Python would do with the same text; random programs
  are run as both to test that.
- Idioms are rewritten into simpler statements, which keeps one set of rules.
- `items = [item for item in items if ...]` may keep `@struct` items, although
  Python shares them between the old and the new list: the old one is gone. For
  other variables it counts like removing items.
- `if number:` and `optional or default` are errors: with amounts, 0 and None
  are easily confused.

- **Classes, functions inside functions and `lambda` have no cost at run
  time.** Inherited methods are compiled for each class, inner functions become
  functions of their own, and a `lambda` is put where it is called.
- **Functions change their arguments by reference**, as in Python. Two arguments
  that are the same object, or a part of it, are refused, because the compiled
  program could not keep them in step.
- **Dicts and sets keep the order of insertion** and look keys up one after
  another. Hashing would cost more for the sizes that fit an account. Data from
  outside that has a key twice is rejected, so `len` can be trusted.
- A loop over a dict fails if the dict got or lost a key in it. Python only
  notices a different number of keys; the compiled program also refuses to
  remove one key and add another.
- `upper`, `lower` and `replace` have room for a fixed size of the result, and
  the tables for letters are those of the Rust compiler. `lower` refuses `Σ`,
  whose small form depends on its place in the word.
- An Enum is stored as the position of its variant, whatever its numbers are.
- `with` works for functions of the program with `@contextmanager`, which are
  put around the block.
- **An optional account must be checked before each use, and the compiler proves
  it.** A type checker for Python asks for the same. An error at run time would
  only be found by the first user who leaves the account out.

### Client

- **One API for the local chain and for clusters** (`suncoil.client`), used by
  the tests of programs as well.
- **solders is its only dependency**: signatures, messages and LiteSVM. RPC
  uses the standard library. The compiler has no dependencies.
- **The Python client reads the IDL at run time**, so there is no code to
  generate and it works with any Anchor program.
- **The TypeScript client is one generated file without dependencies**, whose
  instructions have the types of `@solana/kit`.

### IDL

- Anchor's format. What it cannot express (seeds of an account type, lists of
  accounts) is in `metadata.suncoil`, which other tools ignore.
- They see a dict as a list of entries and a set as a list, which have the same
  bytes. The program's own address stands for a missing optional account, as in
  Anchor.

## Consequences

- Text, lists, dicts and sets take their largest size in every account.
- Not in 0.1: enums with values in variants, and running programs as plain
  Python. Each has a way around it, see the
  [guide](../GUIDE.md#limits).

## Changing an item by its name (added later)

`member = club.members[i]`, then `member.points += 1`, is ordinary Python, and
so is `for member in club.members: member.points = 0`. At first this was an
error, because the compiled program works on copies. Writing ten example
programs in a natural way ran into it again and again.

**Decision:** the compiler remembers where the object of a variable is stored,
its *home*, and writes the changed copy back there after the statement.

- Why not a Rust reference: Rust allows only one name that can change an
  object, and Python programs use the list and the item at the same time.
- It stays an error where the result could differ from Python: when the home
  may hold another object by then (the list lost, gained or moved items, or
  got a new value), when the copy is out of date, when the item shares a part
  with something else, and inside a larger expression that may read the home in
  another way, which would be too early.
- Indexes are kept as they were when the variable got its value.
- The compiler stops with an internal error if a change was accepted but not
  written back, so a mistake in it cannot give a wrong program.
- `test_differential.py` compares random programs with such changes with
  CPython. This found one mistake before the first release of the feature:
  a `lambda` in the new value made the compiler forget the change.

## Payments to accounts that do not sign (added later)

The examples used `Mut[Wallet]` for people who get paid without signing, and
compared the key. But anybody can assign their own wallet to another program,
and `Wallet` then refuses it. One party could block a payment to another one,
for example a trader their own liquidation. The examples now use
`Mut[AnyAccount]` with the comparison of the key, and the guide says why.
`Wallet` itself still checks the owner: a PDA without data must be owned by
the System Program to pay with it.
