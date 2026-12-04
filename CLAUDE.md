# Suncoil — project context

Suncoil compiles typed Python to native Solana programs. It is an
open-source, community project; reliability and safety matter more than
feature count.

Read before working:
- `docs/DESIGN.md` — what we are building, decisions, roadmap, open questions.
- `docs/research/landscape-2026-12.md` — prior art (Seahorse, PythSol and
  Python contract languages on other chains) and lessons from a hands-on
  evaluation of PythSol.
- `docs/decisions/` — architecture decision records (ADRs).

## Conventions
- Keep the repo root clean: only files tools require there (README,
  CLAUDE.md, .gitignore, package/workspace manifests, LICENSE). Docs go in
  `docs/`, research in `docs/research/`, decisions in `docs/decisions/`,
  throwaway experiments in `spikes/`.
- Committed texts are community-facing: neutral, factual, no personal
  goals or motivation. Write about other projects respectfully and
  factually.
- Record design decisions in `docs/DESIGN.md` (or an ADR in
  `docs/decisions/NNNN-title.md`) when they are made, with the reason.
- Small, tested milestones; one commit per meaningful step.
- Never commit Solana keypairs or secrets (`.gitignore` blocks common names).
- Third-party code (other projects, dependencies) is audited before it is
  installed or run locally; install into an isolated environment.

## Development
- `uv sync`, then `uv run pytest` and `uv run mypy` (strict). Both must pass.
  Tests in `tests/backend/` build programs with `cargo build-sbf` (skipped
  if it is not installed) and run them in LiteSVM.
- Compiler code: `src/suncoil/compiler/` (front end, IR, diagnostics, Rust
  back end, CLI). The user-facing API is `src/suncoil/__init__.py`.
- Runtime crate: `src/suncoil/runtime/` (`suncoil-rt`), copied into every
  generated crate. Test it with `cargo test` there. Dependency changes
  update its `Cargo.lock`, which pins every generated build.
- Every example in `examples/` has golden IR and Rust files in
  `tests/compiler/golden/` and must pass `mypy --strict`.
- Every diagnostic has a test in `tests/compiler/test_diagnostics.py`.

## Next step
Roadmap step 4. First decide open question 6 (PDA and payer syntax) in
`docs/DESIGN.md`, then implement PDAs (canonical bump stored in the
account), close and system transfers, with vault and escrow examples, and
`suncoil test` with a Python client generated from the IR (prototype:
`tests/backend/svm.py`).
