# Examples

Complete programs with [tests](tests/). `suncoil new my-project --template
vault` starts a project from any of them. They show how things are done; they
have not been audited.

| Program | What it does | What you learn |
|---|---|---|
| [counter](counter.py) | counts | accounts, signers, `require` |
| [vault](vault.py) | keeps SOL for its owner | addresses from seeds, SOL, closing accounts |
| [voting](voting.py) | polls | structs, enums, text, lists, time, events, methods |
| [crowdfunding](crowdfunding.py) | collects SOL, or returns it | `InitIfNeeded`, one account per user, deadlines |
| [coin](coin.py) | sells its own token | creating, minting and burning tokens |
| [escrow](escrow.py) | swaps tokens without trust | tokens held by the program, protection against changed offers |
| [vesting](vesting.py) | releases tokens over time | methods that compute, `u128`, returned values |
| [airdrop](airdrop.py) | tokens for a million people | hashes, Merkle proofs, loops |
| [swap](swap.py) | a token exchange (`x * y = k`) | prices, slippage, choosing accounts safely |
| [multisig](multisig.py) | acts when enough owners agree | lists of accounts, calling any program |
| [rewards](rewards.py) | pays many people, again and again | Merkle proofs in helper functions, `InitIfNeeded`, delays |
| [launchpad](launchpad.py) | anybody launches a coin, sold on a bonding curve | names of tokens, `mul_div`, rounding |
| [flash_loan](flash_loan.py) | loans that last one transaction | `Transaction`: looking at other instructions |

From easy to hard, roughly in this order.
Short snippets for single tasks are in the [cookbook](../docs/COOKBOOK.md).
