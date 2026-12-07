# ADR 0003 — PDA seeds on the account class, explicit `Payer`

- Status: accepted; implemented (roadmap step 4)
- Date: 2026-12-07
- Resolves: DESIGN.md open question 6

## Context

Programs must stay valid for type checkers and CPython (DESIGN §3). The
planned `Init[Pda[Vault, "vault", owner]]` is not: a type parameter cannot
refer to another function parameter. The same applies to `Init[Vault, payer]`.

The candidates were written out for a vault and checked with `mypy --strict`
and CPython:

| Candidate | mypy --strict | CPython | Misspelt seed name |
|---|---|---|---|
| A. `Init[Annotated[Vault, Seeds("vault", "owner")]]` in each instruction | passes | runs | not caught: names are strings |
| B. Default value, `vault: Init[Vault] = pda("vault", owner)` | `Name "owner" is not defined` | `NameError` | — |
| C. A `seeds(self)` method on the `@account` class | passes | runs, computes the seeds | caught (`"Vault" has no attribute "ownr"`) |

Two more were considered without a prototype:

- Statements in the body, such as `vault.init(payer=owner, seeds=[...])`
  (Seahorse's approach). These are checked as code, but the checks become
  statements: their order matters and they can be missed.
- Binding seed names to instruction parameters by matching names. Renaming
  a parameter would silently change, or break, an address check.

## Decision

**Seeds belong to the account type.** An `@account` class may define one
method:

```python
@account
class Vault:
    owner: Address
    balance: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("vault", self.owner)


@instruction
def open_vault(owner: Payer, vault: Init[Vault]) -> None:
    vault.owner = owner.key


@instruction
def deposit(owner: Signer, vault: Mut[Vault], amount: u64) -> None:
    require(vault.owner == owner.key, "not your vault")
    vault.balance += amount
```

The rules:

1. **Every account of the type is at a PDA.** A class with `seeds()` is a
   PDA type: every account of that type lives at the canonical PDA of
   `seeds()`. Classes without `seeds()` remain keypair accounts, as in v0.
2. **What `seeds()` may contain.** Its body is a single `return` of a tuple.
   Each element is one of:
   - a string or bytes literal (UTF-8 bytes for a string);
   - a field of `self`: `Address` gives 32 bytes, an integer type gives its
     little-endian bytes (as Anchor's `to_le_bytes`), and `bool` gives
     1 byte.

   There are at most 15 elements, each at most 32 bytes (Solana's limits,
   with the bump as the 16th seed). A bare integer literal is rejected
   because its width is unknown; the hint suggests a typed value such as
   `u8(1)`.
3. **Creating (`Init`).** The body runs on a zeroed copy, as in v0. After
   the body, the compiler computes `seeds()` from the copy and requires the
   passed address to be the canonical PDA (`ConstraintSeeds`, 2006). It then
   creates the account with a signed system call and writes it. The
   transaction does not need the new account's signature.
4. **Seed fields never change after creation.** Writing to a field used in
   `seeds()` is a compile error, except in an instruction that `Init`s that
   account. This keeps each account's address consistent with its data.
5. **The bump is stored automatically.** The canonical bump is stored in a
   trailing byte after the user's fields. It is listed as `bump` in the
   layout (`suncoil ir`, IDL), so a PDA class cannot declare a field named
   `bump`; the diagnostic explains that the bump is stored automatically.
   Code that needs the bump, such as signing as the PDA in later CPI
   support, gets it from the compiler.
6. **Loading re-checks the address.** Every load of a PDA account (`Mut` or
   read-only) re-derives its address from `seeds()` and the stored bump,
   with one SHA-256 and no bump search (2006). Rules 1 and 4 already make
   this hold for accounts this program created. The check is defence in
   depth against compiler bugs and program upgrades that change seeds.
7. **Relationships stay explicit.** A Vault's link to the signer is written
   as `require(vault.owner == owner.key, ...)`, like any other condition. A
   shorter form for this common case may be added later, as sugar over the
   same check.

**Rent is paid by an explicit `Payer`.** `Payer` is a `Signer` that is also
writable and pays for new accounts:

- An instruction with at least one `Init` parameter needs exactly one
  `Payer` parameter. If there is none, the diagnostic suggests
  `payer: Payer`; more than one is an error.
- A `Payer` without `Init` is allowed (for example for system transfers).
- This replaces v0's rule that the first `Signer` pays, which made an
  account writable without that being visible in the source.

## Reasons

- **Checked by type checkers.** Seed expressions are ordinary attribute
  accesses, so mypy and pyright check them, and editors complete and rename
  them. CPython runs `seeds()`, so Python execution mode and the Python
  client compute addresses with the same code.
- **One definition per type.** Anchor programs repeat the seeds in every
  instruction's accounts struct. If two of those copies differ, the bug
  compiles. Here every instruction uses the same definition.
- **It matches common practice.** Anchor programs usually store their seed
  inputs in the account (for example the maker and a seed number in an
  escrow), because later instructions need them to re-derive the address.
- **Explicit writes.** `Payer` makes visible in the signature which account
  the instruction writes.

## Consequences

- **Seed inputs must be stored.** A value used in seeds must be a field of
  the account, which costs rent for its bytes (32 for an address). PDAs
  whose seeds depend on values not stored in them are not expressible yet.
- **Data-less PDAs.** PDAs that hold no data (signing authorities,
  lamport-only vaults) need a separate construct. It will be decided with
  CPI (roadmap step 8) or when an example in step 4 needs it.
- **Client addresses for `Init`.** For `Init`, the client derives the
  address from the field values the body will write. Where the body assigns
  a seed field directly from a parameter (`vault.owner = owner.key`), the
  compiler can record this in the IDL (Anchor's `pda` seeds), so clients
  derive the address automatically. Other assignments need the client to
  compute the values.
- **One address scheme per type.** One class has one address scheme. Two
  schemes need two classes.
- **Breaking change for v0 programs.** v0 programs that rely on the first
  `Signer` paying must declare a `Payer`. The counter example changes to
  `authority: Payer`.
