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

## Next step
Roadmap step 2: front end v0 (parser, type checker, diagnostics) in Python,
generating Rust on Pinocchio (ADR 0001, ADR 0002). The hand-written counter
in `spikes/0001-backend/` is the target output and its tests the first
conformance suite.
