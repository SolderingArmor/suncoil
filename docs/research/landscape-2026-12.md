# Python on Solana: prior art (December 2026)

A survey of earlier and current efforts to write blockchain programs in
Python, done on 2026-12-04, and the lessons Suncoil takes from them. Facts below were checked on that date; re-check
anything older than a few months before relying on it.

---

## 1. Why Python on Solana

- Python is the most widely used programming language, but Solana programs are
  written almost exclusively in Rust (Anchor, Pinocchio, Steel).
- Rust is a real barrier for newcomers. A typed Python subset that compiles to
  native Solana programs lowers that barrier while keeping native performance.
- The idea has attracted real interest (Seahorse, below), and there is
  room for a production-quality, maintained implementation.

---

## 2. Existing projects

### Seahorse — no longer maintained

Python → Rust/Anchor transpiler. Presented at Solana Breakpoint 2023.

| Repo | Last commit | Stars | Status |
|---|---|---|---|
| `ameliatastic/seahorse-lang` (original) | Feb 2023 | 339 | Deprecated by its creator; broken with recent Anchor |
| `solana-developers/seahorse` (community fork) | Dec 2024 | 60 | Labeled beta, "not production-ready". Since early 2024 only dependency bumps and typo fixes. No feature work since early 2024. |

Takeaway: there was real demand (339 stars), and the approach (transpile to
Anchor Rust) worked well; long-term maintenance was the missing piece.

### PythSol — active, early-stage

- Repo: <https://github.com/PythSol/pythsol> · PyPI: `pythsol` (0.1.0, 0.1.1)
- Created 2026-11-01. As of 2026-12-04: version 0.1.1, one committer.
- Approach: typed Python subset → generated C → clang (Solana platform-tools)
  → native SBF `.so`. Also generates an Anchor-style IDL and a `solders`
  Python client. `pythsol test` runs pytest against LiteSVM. Web playground,
  devnet deploy.
- Its programming model is close to Suncoil's design: `@account`,
  `@instruction`, `Mut[...]`, `Signer`, `Init`, `Seeds[...]`, `CloseTo[...]`,
  `require(...)`, overflow-checked `u64`.

#### Hands-on evaluation (2026-12-04)

**Security audit — clean.** Before installing, we audited the source and the
PyPI wheel:
- No eval/exec, obfuscation, hidden Unicode, or unexpected network endpoints.
  Network access only to official Solana RPCs, the faucet, and its own site.
- The keypair (`~/.config/solana/id.json`) is read only to derive the public
  key; only the public key goes to the network.
- Subprocesses: clang/ld.lld, the `solana` CLI, `solana-test-validator`.
  The `curl … | sh` installer string in `doctor` is printed advice, never run.
- The auto-loaded pytest plugin only registers a marker.
- The PyPI wheel 0.1.1 is identical to the repo at the release commit
  (one file differed only in CRLF vs LF line endings).

**Quality — a promising early prototype.**

Good:
- A real compiler: ~16k lines of Python, ~9k lines of tests.
- All 6 examples compiled in < 1 s each to 10–16 KB `.so` files (Anchor
  programs are typically hundreds of KB).
- Generated code includes signer, writable, owner, size, discriminator, PDA
  and checked-arithmetic checks, each tied to the Python source line.
- Clear diagnostics, e.g. `PS2006 … cannot assign u8 to a Pubkey`.

Issues found:
- **Compiled programs crashed at runtime** on our test machine (Linux, Solana
  platform-tools 1.57, Python 3.12): 25 tests that execute programs in LiteSVM
  failed with `Access violation in unknown section`. The counter example
  fails on its first instruction. `pythsol doctor` still reported everything
  green. The author builds with platform-tools 1.58 on Windows; we did not
  test 1.58, so the cause may be toolchain-version sensitivity or a
  platform difference.
- Narrow language: no methods on classes, no `str`, no `dict`, no `sum()`,
  limited comprehensions, fixed-size containers only. Ternaries, `for`,
  `while` and helper functions work.
- The escrow example supports only one deal per program (PDA seed is a
  literal) and notes that PDA-signed transfers are not available.
- Test suite needs `hypothesis` (undeclared) and takes > 10 minutes.
  `doctor` rejects Python 3.14.
- The project is a month old and moving quickly; these findings may be
  out of date soon.

### Other Python smart-contract efforts (other chains)

| Project | Chain | Notes |
|---|---|---|
| Algorand Python (Puya) | Algorand | Typed Python subset, compiled to the Algorand VM. Real and maintained, but a small ecosystem. |
| Vyper | Ethereum | Python-like syntax, deliberately minimal (no classes). Ethereum Foundation funded work on a formally verified compiler. |
| Xian Contracting | Xian | Python-native contract engine; active as of May 2026. Small chain. |
| Hathor Nano Contracts | Hathor | Python contracts; announced late 2025 (sponsored coverage, unverified). |
| GCULpy | Google Cloud Universal Ledger | Google chose a Python-like contract language — a signal of demand. |
| Kybra | Internet Computer | Runs real CPython in WASM; slow and heavy. |
| Ape, Brownie | Ethereum | Python *testing/tooling*, not contract languages. |
| Arbitrum Stylus | Arbitrum | WASM contracts, officially Rust/C/C++ only. New Stylus activations were paused at the time of research. |

### Mainstream Solana frameworks

Anchor (dominant), Pinocchio (zero-dependency, fast), Steel. All Rust.

---

## 3. Lessons for Suncoil

1. **Reliability is the hardest part.** Seahorse faded when its Anchor
   target moved on; PythSol's programs crashed on a toolchain its `doctor`
   accepted. Suncoil tests across toolchain versions and operating systems
   in CI, and checks that the toolchain actually produces working programs.
2. **Maintenance must be planned for**: pinned dependencies, a small
   generated-code runtime, and CI that builds and runs every example.
3. **Language richness matters**: methods, strings, maps and growable data
   are what make Python feel like Python.
4. **The test loop is a major draw**: pytest + LiteSVM, plus running the
   program as plain Python for step-through debugging.
5. **Fit the ecosystem**: an Anchor-compatible IDL and layout so existing
   Solana tooling works.

---

## Sources

- <https://github.com/solana-developers/seahorse>
- <https://github.com/ameliatastic/seahorse-lang>
- <https://www.alchemy.com/overviews/solana-seahorse>
- <https://solanacompass.com/learn/breakpoint-23/breakpoint-2023-introducing-solana-to-the-world-of-python>
- <https://github.com/PythSol/pythsol>
- <https://pypi.org/project/pythsol/>
- <https://devrels.xyz/articles/alternatives-to-rust-solana-programs>
- <https://docs.arbitrum.io/stylus/stylus-gentle-introduction>
- <https://docs.arbitrum.io/stylus/reference/overview>
- <https://awesome.ecosyste.ms/projects/github.com%2Fxian-technology%2Fxian-contracting>
- <https://docs.cloud.google.com/universal-ledger/reference/gculpy-language?hl=en>
- <https://cointelegraph.com/news/blockchain-developers-have-a-new-path-to-web3-that-bypasses-the-solidity-barrier>
