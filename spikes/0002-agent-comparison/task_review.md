# Security review

Two teams wrote the same Solana programs independently: version a (Rust, Anchor) and version b (typed Python, compiled by Suncoil). Your message names two programs, SPEC. Find real bugs in either version. Be adversarial and equally thorough with both; whatever you find in one, try on the other.

- Specification: WORK/review/SPEC.md of that name, with WORK/review/RULES.md.
- Source: a: WORK/work/SPEC_a/programs/SPEC/src/ ; b: WORK/work/SPEC_b/SPEC.py (language documentation in WORK/work/SPEC_b/docs/GUIDE.md, generated Rust below WORK/work/SPEC_b/target/). Do not change them. Ignore the declared program ID and security.json.
- Existing tests, which both versions pass: WORK/review/test_SPEC.py, with helpers in conftest.py. They run on a local chain through the compiled programs.
- Write your attacks as pytest tests in WORK/review/exploits_SPEC.py and run them with `WORK/review/exploit SPEC`. Each test asserts what the specification demands, so it FAILS where the bug exists. Use only states that can be reached on a real chain (set_account only for what other programs could really create). Create no other files.

Always look at: missing or wrong account and signer checks, the same account passed twice, accounts of another instance or type, token accounts closed / recreated / frozen / with changed authority, delegates, Token-2022 mints, arithmetic at the extremes, time limits, order of calls, closing and creating again, SOL below the rent minimum, a payee whose
address has become a program (executable) or whose wallet is owned by another program, an address or token account created in advance, uninvited SOL or tokens, and each sentence of the specification.

A bug counts only if your test proves it. Classify each: THEFT_OR_LOCK (somebody takes or permanently locks money of others, or does what only others may do), BLOCK (somebody can stop others, without lasting loss), SPEC (differs from the specification without harm to others). Leave out what the prescribed interface forces on both versions and pure style.
Do not start other agents, do not use the web or git, and look at nothing outside the folders above.

Final answer: for each program and version a list of proven bugs (class, test name, one or two sentences on who does what and what happens), or "none"; then the test names that you tried and that found nothing, in one line.
