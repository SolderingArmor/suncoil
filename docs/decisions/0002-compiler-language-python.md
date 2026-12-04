# ADR 0002 — Compiler implementation language: Python

- Status: accepted
- Date: 2026-12-04

## Context

DESIGN.md open question 2: write the compiler in Python (stdlib `ast`) or in
Rust (`ruff_python_parser`, shipped as a wheel via maturin).

## Decision

The compiler is written in **Python**, type-checked with strict `mypy`.

## Reasons

- **Same language as the users.** Contributors are likely to be Python
  developers; a Python compiler lowers the bar to contribute.
- **The parser is free and exact.** Suncoil source must be valid Python;
  the stdlib `ast` module is the reference parser for the running Python
  version.
- **One package.** The `suncoil` library (types, decorators, Python
  execution mode, test fixtures) must be Python anyway. A Python compiler
  keeps everything in one pure-Python wheel with no platform builds.
- **Speed is not the bottleneck.** Programs are small (hundreds to a few
  thousand lines). Spike 0001 measured 0.5 s for an incremental
  `cargo build-sbf`; a Python front end over such programs should take tens
  of milliseconds.

## Consequences

- If front-end speed ever matters (very large programs, editor integration
  on every keystroke), hot paths can move to a Rust extension later without
  changing the architecture.
- The compiler is tested with pytest like the rest of the project.
