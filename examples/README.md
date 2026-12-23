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
| [name_service](name_service.py) | names for addresses, rented by the year | text, `match`, removing items of a list, `T \| None` |
| [streams](streams.py) | payments by the second, like a salary | time, stopping without the other side |
| [sealed_auction](sealed_auction.py) | hidden bids; the winner pays the second price | commit and reveal, deposits, penalties |
| [options](options.py) | the right to buy or sell at a fixed price | `match` with an Enum, two safes |
| [quadratic_funding](quadratic_funding.py) | many small donations count more than one large one | `isqrt`, a second signer, sharing a pool |
| [dca](dca.py) | buys a token bit by bit | calling another program with your account as the signer, keepers |
| [stablecoin](stablecoin.py) | a coin backed by other tokens | debt that grows, liquidation, `tuple` results |
| [bridge](bridge.py) | brings tokens from another blockchain | several signed messages, daily limits |
| [merkle_log](merkle_log.py) | proves when a document existed | a growing Merkle tree, `sha256`, events |
| [referral_shop](referral_shop.py) | pays customers for bringing others | optional accounts, and why a sender cannot just leave one out |
| [shared_expenses](shared_expenses.py) | friends share the costs of a trip | a `with` block that checks a rule, `min` and `max` with `lambda`, sets |
| [revenue_split](revenue_split.py) | shares every income between members | dicts with money, rounding, lists of accounts |
| [guild](guild.py) | a group with roles and a treasury | an Enum with methods, own exceptions, dicts of structs |
| [crafting](crafting.py) | heroes find, make and trade items | inheritance, `@property`, dicts with Enum keys |
| [connect_four](connect_four.py) | four in a row, for money | slices with a step, functions inside functions, tuples |
| [ranked_vote](ranked_vote.py) | an election where second choices count | dicts, sets, `next`, comprehensions |
| [tickets](tickets.py) | numbered seats, cheaper for members | reading text with `split`, optional accounts |
| [insurance](insurance.py) | pays for late flights and missing rain | kinds of accounts that inherit, constants of a class, `with` |
| [index_fund](index_fund.py) | one share of many tokens | pairs of accounts in a list, a dict by mint |
| [forum](forum.py) | discussions, tips and moderators | an account that grows with `create_account` and `resize`, sets |
| [word_game](word_game.py) | guess the hidden word | hidden words, a Merkle tree of all words, who is late |
| [battleship](battleship.py) | two hidden fleets, for money | proving one field at a time, bits, checking everything in the end |
| [checkers](checkers.py) | English draughts, for money | text as a board, functions with several results, `any` with several rules |
| [sudoku](sudoku.py) | a prize for the first solution | comprehensions with several `for`, protection against copied answers |
| [booking](booking.py) | a holiday flat with a calendar | dates, reading numbers from text, changing items by their name |
| [savings_circle](savings_circle.py) | friends save together, in turns | deposits for people who stop paying, `list[Mut[AnyAccount]]` |
| [stable_swap](stable_swap.py) | an exchange for three dollars | Newton's method, rounding in favor of the pool |
| [mining](mining.py) | a coin that is mined like Bitcoin | `keccak256`, a difficulty that follows the time |
| [batch_auction](batch_auction.py) | all orders trade at one price | `max` of tuples, sorting both ways, orders that cannot block others |
| [nft_rental](nft_rental.py) | rent out an NFT, which always comes back | a price for each hour, other programs ask who may use it |
| [land](land.py) | land that is always for sale, with a tax | a tax that grows with the time, rounding up |
| [inheritance](inheritance.py) | a last will for SOL and tokens | signs of life, exact shares, `@property` |
| [freelance](freelance.py) | work in steps, paid from a safe | a state for each step, deadlines, a judge |
| [payment_channel](payment_channel.py) | thousands of payments, two transactions | signed vouchers that are valid only here and once |
| [tournament](tournament.py) | a knock-out tournament with prizes | a tree in a list, a fair draw, disputes |
| [blackjack](blackjack.py) | cards against a bank that cannot cheat | a chain of hashes, `Enum` results, who is late |
| [canvas](canvas.py) | a picture that everybody paints | raw bytes with `read`, `write` and `resize`, two pixels in a byte |
| [robots](robots.py) | two programs fight against each other | an interpreter with `match`, a stack, work over many transactions |
| [vote_escrow](vote_escrow.py) | lock tokens and share the income | weekly history in rings, `u128`, exact shares |
| [transfer_hook](transfer_hook.py) | a token that only some people may receive | Token-2022, fixed `discriminator`, `create_account`, `write` |

From easy to hard, roughly in this order.
Short snippets for single tasks are in the [cookbook](../docs/COOKBOOK.md).
