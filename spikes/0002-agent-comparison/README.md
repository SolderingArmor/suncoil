# Spike 0002: programs written by agents, in Suncoil and in Anchor

Question: when a coding agent writes a Solana program, is the result safer or
cheaper with Suncoil than with Anchor?

This plan was written before any program existed. Results are added below it.

## Method

- Ten specifications (`specs/`), which name no framework. `specs/RULES.md`
  belongs to each of them. They were written by the author of the comparison,
  who also works on Suncoil: a possible bias.
- One fresh agent for each program and framework: 20 agents, all with the same
  model, the same text of the task and a working offline project. They are not
  told about the comparison or the hidden tests.
- Suncoil agents get Suncoil's documentation and examples, because models have
  not seen it in training. Anchor agents get the starter project and the
  source of the Anchor crates. Neither has the internet.
- The same hidden tests (`hidden_tests/`) run against both versions through the
  interface description (IDL), on a local chain. They were written before the
  programs. If a test fails, the specification decides who is right; tests that
  ask for more than it says are corrected for both sides and listed.
- Afterwards a reviewer agent looks for further bugs in each program. A
  bug counts only if a working attack proves it.

## What is counted

1. **Main result:** programs with at least one proven security bug, that is,
   somebody can take or lock money, or do what only another person may do.
   Blocking others without taking money is listed separately.
2. Programs that do not do what the specification says.
3. Cost of writing: tokens, tool calls and builds of the agent.
4. Lines of code without blank lines, comments and tests; size of the program.

Suncoil "clearly wins" if at least 3 programs fewer have a proven security bug,
or, with a difference of at most 1 there, if both the tokens and the lines are
at least 30 % lower. The same rule applies to Anchor. Anything else is no clear
winner.

## Results (2026-12-23)

Claude Opus 5.6 for all agents; Suncoil 0.0.1 at commit f673d50, Anchor 1.2.2.
**By the rule above there is no clear winner.** On security alone, the Anchor
programs did slightly better.

| | Suncoil | Anchor |
|---|---|---|
| Programs with a proven security bug | 1 of 10 | 0 of 10 |
| Programs in which a mint's freeze authority can block closing an empty vault | 2 | 0 |
| Programs that break a sentence of the specification (clear cases) | 1 | 0 |
| Hidden tests passed | 110 of 110 | 110 of 110 |
| Tokens per agent as reported, sum | 975,571 | 852,479 |
| of these written by the agents (output tokens) | 122,094 | 205,129 |
| Tool calls | 119 | 76 |
| Commands in the sandbox / failed | 73 / 25 | 62 / 7 |
| Lines of code / characters | 752 / 32,632 | 2,921 / 79,890 |
| Size of the program, average | 59 KB | 185 KB |

The first row of tokens is the harness's own number per agent. Of the failed
Suncoil commands, about half were `mypy`, which did not work in the sandbox.

### Bugs

- **Suncoil, `p2p_loan`: the borrower can lock the collateral.** After taking
  the loan, the borrower deploys a program at the address of their own wallet.
  `claim` closes the vault with `close_token_account(..., target=borrower)`;
  the runtime does not hand changes of an executable account back from a
  called program, so every `claim` fails ("unbalanced instruction") and the
  lender never gets the collateral. Repeated on `solana-test-validator` with
  the real loader. The Anchor agent found this attack itself and closes the vault into the loan
  account first. Suncoil's examples use the same pattern as the
  program with the bug, and its guide does not mention the problem.
- **Suncoil, `allowance`:** removing a spender and adding them again on the
  same day resets the daily limit. Only the owner can cause it.
- **Suncoil, `migration` and `dutch_sale`:** closing always makes a token transfer,
  also of 0 tokens, which fails while an empty vault is frozen.
- **Both, `dutch_sale`:** a seller who turns their wallet into a program
  blocks their own sale.
- **Anchor, `allowance`:** 334,080 lamports or more of the storage stay in the
  treasury after the fifth removal on one day.
- Matters of reading (`id` of 0, whose token accounts are allowed, one person on both sides of a
  loan) are in the reviewers' tests and are not counted.

Afterwards Suncoil's runtime was changed: `close_token_account` and
`transfer_lamports` now also work if the receiver has become a program. With
it, the unchanged source of `p2p_loan` passes this attack, also on
`solana-test-validator`, and the one of `dutch_sale` too. Moving 0 tokens
does not call the token program any more, so an empty frozen vault can be closed. The results above are those
of the comparison and stay as they were.

### Changes after the start, and limits

- The hidden tests were not changed. They have gaps: with one `require` of a
  Suncoil program removed at a time, they noticed 101 of 147 removals. Some of
  the others are covered by a second check. The reviewers' tests (289) were added for this reason.
- `bounty` and `p2p_loan` have a flaw in the specification itself: terms can be
  replaced just before the other side accepts. It is not counted.
- The Anchor starter was copied with a program ID that did not match its
  keypair. It is not counted.
- One model, one run per program, ten programs: large differences would show,
  small ones do not. One bug more or less can be chance.
- The time that people need to review the code was not measured; the number of
  lines is only a hint.

`programs/` has the 20 programs as the agents left them. They contain the bugs
above: do not use them. `WORK` in the texts and tests stands for the working folder.
