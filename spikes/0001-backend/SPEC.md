# Spike 0001 — reference counter program

Both back-end candidates implement exactly this program. The shared test
suite `tests/test_counter.py` runs every build against it in LiteSVM.

## Account `Counter` (49 bytes, Anchor-compatible)

| Offset | Size | Field |
|---|---|---|
| 0 | 8 | discriminator `sha256("account:Counter")[:8]` |
| 8 | 32 | `authority: Address` |
| 40 | 8 | `count: u64` (little-endian) |
| 48 | 1 | `bump: u8` (canonical PDA bump) |

Address: PDA with seeds `["counter", authority]`.

## Instructions

Instruction data starts with the Anchor discriminator
`sha256("global:<name>")[:8]`, followed by Borsh-encoded arguments.

### `initialize()`
Accounts: `authority` (signer, writable, pays rent), `counter` (writable),
`system_program`.
Checks, in order: authority signer (2002), authority writable (2000),
counter writable (2000), counter system-owned (3011), counter address ==
canonical PDA (2006), system program id (3008).
Effect: create `counter` via system CPI signed with the PDA seeds, rent-exempt,
owned by this program; write discriminator, authority, count = 0, bump.

### `increment(amount: u64)`
Accounts: `authority` (signer), `counter` (writable).
Checks, in order: authority signer (2002), counter writable (2000), counter
owned by this program (3007), size == 49 (3003), discriminator (3002),
address == PDA(seeds, stored bump) (2006).
Effect: `count += amount`, overflow → error 6000.

## Errors

Anchor error codes, returned as `Custom(code)`: 101 unknown instruction,
102 bad instruction data, 2000 not writable, 2002 not signer, 2006 seeds,
3002 discriminator, 3003 size, 3005 not enough accounts, 3007 wrong owner,
3008 wrong program id, 3011 not system-owned, 6000 overflow (first user code).
