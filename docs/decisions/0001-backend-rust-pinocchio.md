# ADR 0001 — Back end: generate Rust on Pinocchio

- Status: accepted
- Date: 2026-12-04
- Evidence: [spike 0001](../../spikes/0001-backend/README.md)

## Context

Suncoil's front end produces a typed IR. Something must turn it into an SBF
`.so`. Candidates (DESIGN.md open question 1): transpile to Rust, generate C
for clang, generate LLVM IR, or emit SBF bytecode directly.

The spike implemented one reference program (PDA account, system CPI, all
account checks, checked arithmetic, Anchor error codes) in Rust/Pinocchio
and in C, and ran both against one shared LiteSVM test suite on two
platform-tools versions.

## Decision

The back end generates **Rust that targets Pinocchio**, built with
`cargo build-sbf` and a pinned platform-tools version.

- Generated code calls a small Suncoil runtime crate (`suncoil-rt`, to be
  written) rather than Pinocchio directly, so Pinocchio API changes are
  absorbed in one place. Pinocchio is pinned exactly; the lockfile ships with
  Suncoil.
- The typed IR stays back-end-independent, so an LLVM IR back end can be
  added later if build speed or toolchain size becomes a problem.
- Generated Rust is readable and kept on disk, so users and auditors can
  review exactly what runs on chain.

## Reasons

- **Correctness.** The Rust version passed all tests on the first run. The C
  version needed two fixes for memory-layout bugs that compile cleanly:
  an unaligned syscall buffer (failed at runtime) and a stale account length
  after CPI (spotted while writing). With C,
  LLVM IR or direct SBF, Suncoil would own that runtime layer.
- **Upstream support.** Pinocchio is maintained by Anza. The Solana C SDK
  headers are not shipped with Solana 4.1.2 (they were in 2.3.0); a C back
  end would vendor and maintain them.
- **Cost is small.** Clean build 1.5 s, incremental 0.5 s, `.so` ~15 KB.
  Compute units are comparable and depend mostly on codegen choices.
- **Ecosystem fit.** Anchor-compatible layout, discriminators and errors are
  straightforward to emit; Rust is what Solana auditors read.

## Consequences

- Users need a Rust toolchain (`cargo` via rustup) in addition to the Solana
  CLI. `suncoil doctor` and the automatic canary check must detect and
  explain a missing or broken one.
- First build downloads ~23 MB of crates; offline use needs a pre-populated
  cache (to be addressed with a vendored dependency bundle).
- Windows support for `cargo build-sbf` must be verified in CI (roadmap
  step 5).
- C remains a possible fallback; nothing in the front end depends on Rust.
