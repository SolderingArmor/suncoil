# Spike 0001 — back end

Roadmap step 1: which back end should turn Suncoil's typed IR into a Solana
`.so`? Done on 2026-12-04. Decisions:
[ADR 0001](../../docs/decisions/0001-backend-rust-pinocchio.md) (back end) and
[ADR 0002](../../docs/decisions/0002-compiler-language-python.md) (compiler
language).

## Method

One reference program, [the counter in SPEC.md](SPEC.md), written by hand in
the style each back end would generate:

- [`rust_counter/`](rust_counter/src/lib.rs) — Rust on Pinocchio 0.12,
  built with `cargo build-sbf`.
- [`c_counter/`](c_counter/counter.c) — C on the legacy Solana C SDK headers,
  built with platform-tools clang + ld.lld ([`build.sh`](c_counter/build.sh)).

The counter is small but covers what generated code must do: Anchor-style
dispatch and account layout, every account check (signer, writable, owner,
size, discriminator, PDA seeds), a PDA-signed CPI to the System Program with
rent, checked arithmetic and Anchor error codes.

Both builds run against one shared test suite,
[`tests/test_counter.py`](tests/test_counter.py): pytest + LiteSVM (via
`solders`), 14 tests per build covering the happy path and the common
exploit classes (missing signer, owner spoofing, type confusion, wrong size,
PDA substitution, re-initialization, overflow, malformed instruction data).
[`measure.sh`](measure.sh) builds, times and tests one platform-tools
version; results are in [`results/`](results/).

Not built: LLVM IR and direct SBF emission. Both mean owning the same
runtime layer as C (entrypoint deserialization, syscalls, CPI structures)
plus more codegen work, so the C result stands in for their risk profile.

## Environment

Linux (Manjaro), Solana CLI 4.1.2 (`cargo-build-sbf` 4.1.0), platform-tools
v1.54 and v1.57, rustc 1.99.1 (system cargo), Python 3.14, solders 0.29.0.

## Results

| | Rust / Pinocchio | C / clang |
|---|---|---|
| Tests passing (v1.54 and v1.57) | 28/28 on the first run | 28/28 after fixing 2 runtime bugs |
| Build, clean | 1.5 s (2.7 s with an empty crate cache: ~23 MB download) | 0.1 s |
| Build, incremental | 0.5 s | 0.1 s |
| `.so` size | 14.9 KB (v1.54), 14.3 KB (v1.57) | 5.9 KB |
| CU, `initialize` | 5,983 | 7,460 |
| CU, `increment` | 299 | 2,468 |
| Reproducible (clean rebuild, same hash) | yes | yes |
| Toolchain beyond platform-tools (~1.6 GB) | system `cargo` (rustup) | none |
| Upstream support | Pinocchio maintained by Anza | C SDK headers not shipped with Solana 4.1.2 (present in 2.3.0); must be vendored |

Compute units are with a fixed authority key (bump 253); PDA bump search cost
depends on the key. The `increment` gap is a codegen choice, not a back-end
property: the Rust version derives the PDA with a SHA-256 syscall
(`derive_address`), the C version calls `sol_create_program_address`
(1,500 CU). Either back end could use either.

### Bugs met in the C version

Both are the kind of memory-layout bug that compiles cleanly and fails only
at runtime, the same class as the `Access violation` crashes seen in the
PythSol evaluation:

1. **Unaligned syscall buffer.** Reading the Rent sysvar into a
   `uint8_t[24]` compiled without warnings and failed at runtime with
   `Unaligned pointer`. Fixed with a `uint64_t[3]`.
2. **Stale account length after CPI.** `sol_deserialize` copies `data_len`
   into `SolAccountInfo`; after the System Program CPI creates the account,
   that copy is still 0. The code must re-read the length from the input
   buffer. (Spotted while writing; it would otherwise have failed the
   `initialize` path.)

C also required runtime knowledge that Pinocchio already encodes: the
current Rent sysvar semantics (a single lamports-per-byte rate), the
`create_account` instruction encoding, and which syscalls exist but are not
declared by the legacy headers (`sol_get_rent_sysvar`).

The Rust version had no runtime bugs: Pinocchio's `AccountView` reads live
values from the input buffer, and the CPI helpers handle encoding.

## Conclusion

Both are fast enough and both produce small programs; build speed and size
do not decide it. Correctness does: with C, the compiler would own a
runtime layer whose bugs only show at runtime, built on headers that current
Solana releases do not ship. With Rust/Pinocchio, that layer is maintained upstream and
Rust's type system catches mistakes at build time, for 0.5 s incremental
builds and ~9 KB larger binaries. See ADR 0001.

## Reproduce

```bash
cd spikes/0001-backend
uv sync
./measure.sh v1.54
```

`c_counter/build.sh` expects the legacy C SDK from a Solana 2.3.x install;
set `SOLANA_C_SDK` to its `platform-tools-sdk/sbf/c` directory.
