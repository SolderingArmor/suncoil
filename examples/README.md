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
| [liquidity_pool](liquidity_pool.py) | a pool that anybody adds to, with shares | `isqrt`, `mint_tokens`, first-deposit attack |
| [liquidity_book](liquidity_book.py) | a pool with tokens in price bins (DLMM) | lists of accounts, fixed-point prices |
| [concentrated_pool](concentrated_pool.py) | a pool where everybody chooses a price range | sorted lists, `wrapping_sub`, 256-bit products |
| [order_book](order_book.py) | an exchange with limit orders | big accounts, methods, `insert` and `pop` |
| [nft_collection](nft_collection.py) | mints numbered NFTs, which can be staked | f-strings, metadata, freezing |
| [nft_market](nft_market.py) | sells NFTs, at a fixed or falling price | royalties, `list[Mut[AnyAccount]]` |
| [nft_auction](nft_auction.py) | the highest bid wins | refunds that nobody can block |
| [flash_loan](flash_loan.py) | loans that last one transaction | `Transaction`: looking at other instructions |
| [tic_tac_toe](tic_tac_toe.py) | a game for money, with a time limit | constant lists, `is` with an Enum |
| [subscriptions](subscriptions.py) | monthly payments that the customer can stop | `approve_tokens`, a PDA that may take tokens |
| [staking](staking.py) | rewards for locked tokens, by time and share | rewards per token, rounding |
| [prediction_market](prediction_market.py) | bets on an answer; the winners share | deadlines, a judge, money back |
| [lottery](lottery.py) | a draw that nobody can influence | hidden numbers, block hashes, `from_bytes` |
| [smart_wallet](smart_wallet.py) | a wallet for people without SOL | signed messages, keys with a limit, recovery |
| [dao](dao.py) | token holders decide what a treasury does | votes, locked tokens, delays |
| [oracle](oracle.py) | a price from several reporters | medians, old values, returned values |
| [lending](lending.py) | loans against collateral | calling another program (the oracle), interest, liquidation |
| [perpetuals](perpetuals.py) | bets on a price with borrowed size | negative numbers, `i128`, funding |

From easy to hard, roughly in this order.
Short snippets for single tasks are in the [cookbook](../docs/COOKBOOK.md).
