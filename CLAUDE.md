# Suncoil — project context

Suncoil compiles typed Python to native Solana programs. It is an
open-source study project, not for production: no audit is planned, and texts
must not suggest otherwise. Reliability and safety still matter more than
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
- Calls with two or more arguments name all of them: `foo(first=1, second=2)`,
  also in examples, tests and docs. Exceptions: `require(test, "message")`,
  `pytest.raises(Error, match="...")`, `*args` and functions that Python does
  not allow it for. Tests of the compiler also use calls without names.
- Small, tested milestones; one commit per meaningful step.
- Never commit Solana keypairs or secrets (`.gitignore` blocks common names).
- Third-party code (other projects, dependencies) is audited before it is
  installed or run locally; install into an isolated environment.

## Development
- `uv sync`, then `uv run pytest` and `uv run mypy` (strict). Both must pass.
  Tests in `tests/backend/` and `examples/tests/` build programs with
  `cargo build-sbf` and run them in LiteSVM; `tests/client/test_cluster.py`
  deploys to `solana-test-validator`. Without these tools they are skipped.
- Compiler code: `src/suncoil/compiler/`. In order: `frontend.py`
  (declarations), `classes.py` (inheritance), `optional.py` (optional accounts),
  `idioms.py` (Python idioms as simpler statements), `closures.py` (`lambda`,
  inner functions, `with`), `texts.py`, `dicts.py`, `homes.py` (changing an
  item by its name), `body.py` (statements, types), `ir.py`, `rust.py` and
  `rustbody.py` (Rust), `idl.py`, `typescript.py` with `client_runtime.ts`,
  `build.py`, `cli.py`. The compiler must not need any package.
- The user-facing API is `src/suncoil/__init__.py` (in programs) and
  `src/suncoil/client/` (tests, scripts). Document changes in `docs/GUIDE.md`.
  All code in README, `docs/GUIDE.md`, `docs/TUTORIAL.md` and
  `docs/COOKBOOK.md` is tested. `docs/REFERENCE.md` is generated from
  docstrings and `tests/reference.py`, which also explains every error code.
- `SUNCOIL_FUZZ=100-105 uv run pytest tests/backend/test_differential.py`
  compares more random programs with CPython, and programs that move money
  with a model. `test_idioms.py` compares each construct with CPython;
  `SUNCOIL_PART=0/8` runs an eighth of it. Run both after changes to `body.py`, `rustbody.py` or the
  runtime crate.
- `examples/tests/attacks.txt` lists what `pytest --attack` may do with the
  examples. Read new lines before adding them:
  `uv run pytest examples/tests --attack --attack-known examples/tests/attacks.txt`.
  `uv run python tests/missing_checks.py NAME` shows checks that no test needs.
- `SUNCOIL_BROKEN=1000-4999 uv run pytest tests/compiler/test_broken_source.py`
  damages more source files.
- Runtime crate: `src/suncoil/runtime/` (`suncoil-rt`), copied into every
  generated crate. Test it with `cargo test` there. Dependency changes
  update its `Cargo.lock`, which pins every generated build.
- Every example in `examples/` has golden IR and Rust files in
  `tests/compiler/golden/`, a test in `examples/tests/`, a line in
  `examples/README.md`, and must pass `mypy --strict`. `suncoil new` uses the examples as templates.
- `SUNCOIL_UPDATE_GOLDEN=1 uv run pytest tests/compiler tests/test_docs.py`
  accepts new golden files and updates the reference; review their diff.
- An error says what is wrong, where, and what to do. Users never see a
  traceback of the compiler.
- Every diagnostic has a test in `tests/compiler/test_diagnostics.py`.

## Next step
Roadmap steps 1-7 are implemented (ADR 0004). Next: publish it as a study
project. Optional: a deployment on
devnet. There is no CI: run the tests locally before every push.
