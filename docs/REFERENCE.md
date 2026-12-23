# Reference

Every name in Suncoil, and every error. This file is generated from the source.
To learn Suncoil, start with the [tutorial](TUTORIAL.md).

- [Programs: `suncoil`](#programs-suncoil)
- [Clients and tests: `suncoil.client`](#clients-and-tests-suncoilclient)
- [Known addresses: `suncoil.addresses`](#known-addresses-suncoiladdresses)
- [Errors of running programs](#errors-of-running-programs)
- [Errors of `suncoil check`](#errors-of-suncoil-check)

## Programs: `suncoil`

### Values

`u8` `u16` `u32` `u64` `u128` are whole numbers from 0, `i8` `i16` `i32` `i64` `i128` whole numbers with a sign. The number is the size in bits. `u64(x)` converts, and fails if the value does not fit.

#### `Address`

A 32-byte Solana address (public key).

Write it as text, `Address("So11111111111111111111111111111111111111112")`;
`str(address)` gives the text back.

- `.is_on_curve -> bool`: True if a keypair can exist for this address; program-derived addresses are never on the curve.
- `.derive(program: Address, *seeds: str | bytes) -> Address`: The program-derived address (PDA) of `seeds`.
- `.derive_with_bump(program: Address, *seeds: str | bytes) -> tuple[Address, int]`: The PDA of `seeds`, and its canonical bump: the largest last seed that gives an address without a keypair.

#### `Exactly`

The size of a bytes or list value that never changes:
`Annotated[bytes, Exactly(32)]`, `Annotated[list[u64], Exactly(4)]`.

- `size: int`

#### `Max`

The most a text, bytes or list value can hold:
`Annotated[str, Max(32)]` (bytes of UTF-8), `Annotated[list[u64], Max(10)]`.

- `size: int`

### Definitions

#### `account`

```text
account(cls: type[T]) -> type[T]
```

Mark a class as the data layout of an account owned by this program.

A class may define `seeds(self) -> tuple[Seed, ...]`; every account of
the class then lives at the program-derived address (PDA) of those seeds
(ADR 0003). Other methods are ordinary functions on the account.

#### `event`

```text
event(cls: type[T]) -> type[T]
```

Mark a class as an event, logged with `emit(...)`.

#### `instruction`

```text
instruction(function: F | None=None, /, *, discriminator: bytes=b'') -> F | Callable[[F], F]
```

Mark a function as an instruction (an entry point of the program).

`@instruction(discriminator=b"\x01")` sets the bytes that select the
instruction, for programs that must follow an existing interface.

#### `rust`

```text
rust(file: str) -> Callable[[F], F]
```

The function of the same name in a Rust file next to the program:
`@rust("math.rs")`. Its Python body is `raise NotImplementedError`.

#### `struct`

```text
struct(cls: type[T]) -> type[T]
```

Mark a class as a group of values, usable as a field, argument or
list item: `Option(name="yes", votes=0)`.

### Accounts

#### `AnyAccount`

Any account, without checks. The program must check what it needs.

- `key: Address`

#### `At`

The only address an account may have:
`token_program: Annotated[Program, At(TOKEN_PROGRAM)]`.

- `address: Address`

#### `Init`

An account created by this instruction: `counter: Init[Counter]`.

#### `InitIfNeeded`

An account created by this instruction unless it exists already:
`stats: InitIfNeeded[Stats]`. The class needs `seeds()`. A new account
starts with zeros and empty values; set its seed fields every time.

#### `Mint`

A mint of SPL Token or Token-2022.

- `supply: u64`
- `decimals: u8`
- `mint_authority: Address | None`
- `freeze_authority: Address | None`

#### `Mut`

A writable account: `counter: Mut[Counter]`.

#### `Payer`

A signer that pays for the accounts an instruction creates (`Init`).
It is writable: its lamports pay the rent.

#### `Program`

Another program, to call with `invoke`. Fix its address with
`Annotated[Program, At(address)]`.

#### `Seed`

One element of the seeds of an address: a string or bytes literal, a
typed integer such as `u8(1)`, or a field of the account (`Address` is
`bytes`; integer and bool fields are `int`).

#### `Signer`

An account that must have signed the transaction.

#### `TokenAccount`

A token account of SPL Token or Token-2022.

- `mint: Address`
- `owner: Address`
- `amount: u64`
- `delegate: Address | None`
- `delegated_amount: u64`
- `is_frozen: bool`

#### `Transaction`

The running transaction, to look at its other instructions, for example
`transaction.instructions[-1]`. Clients pass this account on their own.

It has the instructions that the transaction lists, not the ones that
programs call. `current_index` is the place of the running one; if a
program calls this one, it is the place of that program's instruction.

- `instructions: Sequence[TransactionInstruction]`
- `current_index: u64`

#### `TransactionInstruction`

One of `transaction.instructions`. `read(instruction, offset, type)`
and `data_size(instruction)` give its data.

- `program: Address`
- `accounts: Sequence[Address]`
- `.calls(instruction: Callable[..., object], /, **accounts: Address) -> bool`: True if it calls `instruction` of this program, with these accounts: `last.calls(repay, pool=address_of(pool))`.
- `.verifies(signer: Address, /, *message: object) -> bool`: True if it is a call of Solana's Ed25519 program that checks a signature of `signer` under `message`: values, encoded as for `sha256`. Clients create it with `signature_check`. Put something into the message that makes it valid only once, and only here.

#### `Wallet`

An account without data, such as a user's wallet.

### Checks, logs and time

#### `current_epoch`

```text
current_epoch() -> u64
```

The number of the current epoch; an epoch takes about two days.

#### `current_slot`

```text
current_slot() -> u64
```

The number of the current slot; a slot takes about 0.4 seconds.

#### `emit`

```text
emit(event: object) -> None
```

Log an `@event`, for clients to read: `emit(Deposited(amount=5))`.

#### `now`

```text
now() -> i64
```

The time as Unix seconds, as the validators see it.

#### `require`

```text
require(condition: bool, message: str) -> None
```

Abort the transaction with `message` if `condition` is false.
`raise ValueError("message")` aborts it in any case.

### Lamports and accounts

#### `address_of`

```text
address_of(account: object) -> Address
```

The address of an account of this program (others have `.key`).

#### `close_account`

```text
close_account(account: object, target: object) -> None
```

Delete an account of this program and send its lamports to `target`.

#### `create_account`

```text
create_account(payer: Signer, account: AnyAccount, size: u64, *, seeds: tuple[Seed, ...]=()) -> None
```

Create an account of this program with `size` zero bytes, for
`write` and `read`: with its `seeds` a PDA, else `account` signs. For
an `@account` class use `Init[...]`, which also checks it later.

#### `data_size`

```text
data_size(account: object) -> u64
```

The size of an account's data in bytes.

#### `find_address`

```text
find_address(*seeds: Seed, program: Address | None=None) -> Address
```

The program-derived address (PDA) of `seeds`, for this program or
another `program`. Where a wallet keeps tokens of a mint:
`find_address(owner, TOKEN_PROGRAM, mint, program=ASSOCIATED_TOKEN_PROGRAM)`.

#### `is_signer`

```text
is_signer(account: object) -> bool
```

True if the account signed the transaction.

#### `is_writable`

```text
is_writable(account: object) -> bool
```

True if the transaction allows changes to the account.

#### `lamports_of`

```text
lamports_of(account: object) -> u64
```

The balance of an account.

#### `minimum_balance`

```text
minimum_balance(size: u64) -> u64
```

The lamports an account with `size` bytes of data must hold.

#### `owner_of`

```text
owner_of(account: object) -> Address
```

The program that owns an account.

#### `program_id`

```text
program_id() -> Address
```

The address of this program.

#### `read`

```text
read(account: AnyAccount | TransactionInstruction, offset: u64, type: object) -> Any
```

Decode a value from an account's data: `read(price_feed, 8, u64)`, or
from the data of an instruction in `transaction.instructions`.

#### `resize`

```text
resize(account: AnyAccount, size: u64) -> None
```

Change the size of an account's data. The account needs enough
lamports for the new size: see `minimum_balance`.

#### `transfer_lamports`

```text
transfer_lamports(source: object, target: object, amount: u64, *, seeds: tuple[Seed, ...]=()) -> None
```

Move lamports from a signer, from an account of this program (which
keeps its rent), or from a PDA without data, given by its `seeds`.

#### `write`

```text
write(account: AnyAccount, offset: u64, value: object) -> None
```

Encode a value into an account's data, or several ones after another:
`write(account, 0, (u32(1), raw(b"abc")))`.

### Tokens

#### `approve_tokens`

```text
approve_tokens(source: TokenAccount, delegate: object, authority: object, amount: u64, *, seeds: tuple[Seed, ...]=()) -> None
```

Let `delegate` move up to `amount` tokens out of `source`. An
account has one delegate at a time.

#### `burn_tokens`

```text
burn_tokens(source: TokenAccount, mint: AnyAccount, authority: object, amount: u64, *, seeds: tuple[Seed, ...]=()) -> None
```

Destroy tokens.

#### `close_token_account`

```text
close_token_account(account: TokenAccount, target: object, authority: object, *, seeds: tuple[Seed, ...]=()) -> None
```

Delete an empty token account and send its lamports to `target`.

#### `create_mint`

```text
create_mint(payer: Signer, mint: AnyAccount, authority: Address, decimals: u8, *, freeze_authority: Address | None=None, name: str='', symbol: str='', uri: str='', seeds: tuple[Seed, ...]=()) -> None
```

Create a mint at the address of `mint`: a signer (new keypair) or a
PDA given by its `seeds`. `authority` may create tokens,
`freeze_authority` may freeze accounts.

With a `name` it is a Token-2022 mint that wallets show with this name,
symbol and `uri`, a link to a JSON file with the picture. `authority`
may change them.

#### `create_token_account`

```text
create_token_account(payer: Signer, account: AnyAccount, owner: object, mint: AnyAccount) -> None
```

Create the associated token account of `owner`, if it is missing.

#### `freeze_tokens`

```text
freeze_tokens(account: AnyAccount, mint: AnyAccount, authority: object, *, seeds: tuple[Seed, ...]=()) -> None
```

Freeze a token account: nothing leaves or enters it. `authority` is
the mint's freeze authority.

#### `mint_tokens`

```text
mint_tokens(mint: AnyAccount, target: AnyAccount, authority: object, amount: u64, *, seeds: tuple[Seed, ...]=()) -> None
```

Create new tokens.

#### `revoke_tokens`

```text
revoke_tokens(source: TokenAccount, authority: object, *, seeds: tuple[Seed, ...]=()) -> None
```

Take back what `approve_tokens` allowed. The one who was allowed can
also give it up.

#### `set_freeze_authority`

```text
set_freeze_authority(mint: AnyAccount, authority: object, new_authority: Address | None, *, seeds: tuple[Seed, ...]=()) -> None
```

Change who may freeze token accounts. With None, nobody ever can again.

#### `set_mint_authority`

```text
set_mint_authority(mint: AnyAccount, authority: object, new_authority: Address | None, *, seeds: tuple[Seed, ...]=()) -> None
```

Change who may create tokens. With None, nobody ever can again.

#### `thaw_tokens`

```text
thaw_tokens(account: AnyAccount, mint: AnyAccount, authority: object, *, seeds: tuple[Seed, ...]=()) -> None
```

Undo `freeze_tokens`.

#### `transfer_tokens`

```text
transfer_tokens(source: AnyAccount, target: AnyAccount, authority: object, amount: u64, *, mint: Mint | None=None, seeds: tuple[Seed, ...]=()) -> None
```

Move tokens. `authority` owns `source`: a signer, an account of
this program, or a PDA given by its `seeds`. Token-2022 mints with
transfer fees also need `mint`.

### Calls to other programs

#### `discriminator`

```text
discriminator(name: str) -> bytes
```

The first 8 bytes of the SHA-256 of `name`, which select an
instruction of an Anchor program: `discriminator("global:swap")`.

#### `invoke`

```text
invoke(program: Program, accounts: Sequence[object], data: object, *, authority: object=None, seeds: tuple[Seed, ...]=()) -> None
```

Call any program. `accounts` are passed with the rights they have
here; `data` is a tuple of values, encoded one after another. The
program signs for `authority`: an account of its own, or a PDA given
by its `seeds`.

#### `raw`

```text
raw(value: T) -> T
```

In `invoke` and `write`: text or bytes without their length in front.

#### `readonly`

```text
readonly(account: T) -> T
```

In `invoke`: pass an account without the right to change it.

#### `returned_value`

```text
returned_value(program: Program, type: object) -> Any
```

What `program` returned from the last call.

### Arithmetic and hashes

#### `keccak256`

```text
keccak256(*values: object) -> bytes
```

The Keccak-256 of the values, as used by Ethereum.

#### `mul_div`

```text
mul_div(a: int, b: int, divisor: int) -> int
```

`a * b // divisor` for unsigned integers, where `a * b` may be
larger than the type. Only the result must fit.

#### `mul_div_up`

```text
mul_div_up(a: int, b: int, divisor: int) -> int
```

Like `mul_div`, but rounded up. Round against the user: up for what
they pay, down for what they get.

#### `sha256`

```text
sha256(*values: object) -> bytes
```

The SHA-256 of the values, one after another (text and bytes without
their length).

#### `wrapping_add`

```text
wrapping_add(a: int, b: int) -> int
```

`a + b` that wraps around instead of failing on overflow.

#### `wrapping_mul`

```text
wrapping_mul(a: int, b: int) -> int
```

`a * b` that wraps around instead of failing on overflow.

#### `wrapping_sub`

```text
wrapping_sub(a: int, b: int) -> int
```

`a - b` that wraps around instead of failing on overflow.

### Errors in plain python

#### `OnChainOnly`

This function only works inside a compiled program.

#### `RequireError`

Raised by `require` in plain Python.

## Clients and tests: `suncoil.client`

#### `AccountInfo`

An account as the chain stores it.

- `lamports: int`
- `owner: Address`
- `data: bytes`
- `executable: bool`

#### `AccountMeta`

An account an instruction uses, and what it may do with it.

- `address: Address`
- `signer: bool`
- `writable: bool`

#### `AccountType`

An `@account` class of a program: finds and reads its accounts.

- `AccountType(program: Program, name: str, discriminator: bytes, seeds: list[dict[str, Any]] | None)`
- `.address(**fields: Any) -> Address`: The address of the account with these seed fields: `bank.Vault.address(owner=alice)`.
- `.find_address(**fields: Any) -> tuple[Address, int]`: The same address, and its bump.
- `.at(address: AddressLike) -> Record`: Read the account at `address`.
- `.get(**fields: Any) -> Record`: Read the account with these seed fields: `bank.Vault.get(owner=alice)`.
- `.exists(**fields: Any) -> bool`: True if the account with these seed fields exists.
- `.all() -> dict[Address, Record]`: Every account of this type, by address.
- `.decode(data: bytes) -> Record`: The fields in an account's data.
- `.encode(**fields: Any) -> bytes`: The data of an account with these fields, for `set_account` in tests. Text and lists with room to grow need padding with zeros.

#### `Address`

A 32-byte Solana address (public key).

Write it as text, `Address("So11111111111111111111111111111111111111112")`;
`str(address)` gives the text back.

- `.is_on_curve -> bool`: True if a keypair can exist for this address; program-derived addresses are never on the curve.
- `.derive(program: Address, *seeds: str | bytes) -> Address`: The program-derived address (PDA) of `seeds`.
- `.derive_with_bump(program: Address, *seeds: str | bytes) -> tuple[Address, int]`: The PDA of `seeds`, and its canonical bump: the largest last seed that gives an address without a keypair.

#### `Chain`

A Solana chain: `LocalChain` or `Cluster`.

- `Chain(payer: Keypair | None)`
- `.account(address: AddressLike) -> AccountInfo | None`: The account at `address`, or None if there is none.
- `.program_accounts(program: AddressLike) -> dict[Address, AccountInfo]`: All accounts of a program.
- `.latest_blockhash() -> bytes`: The value that proves that a transaction is recent.
- `.minimum_balance(size: int) -> int`: The lamports an account with `size` bytes of data must hold.
- `.airdrop(address: AddressLike, lamports: int) -> None`: Create lamports. Not possible on mainnet.
- `.time -> int`: The chain's clock, as Unix seconds.
- `.slot -> int`: The number of the current slot.
- `.send(*instructions: Instruction, signers: Sequence[Keypair]=(), fee_payer: Keypair | None=None, lookup_tables: Sequence[LookupTable]=()) -> Receipt`: Send instructions in one transaction and wait for the result. The keypairs they were made with sign; `signers` adds others. Raises `TransactionFailed` if a program rejects it.
- `.simulate(*instructions: Instruction, signers: Sequence[Keypair]=(), fee_payer: Keypair | None=None, lookup_tables: Sequence[LookupTable]=()) -> Receipt`: Like `send`, but nothing changes on the chain.
- `.send_transaction(transaction: Transaction, simulate: bool=False) -> Receipt`: Send a transaction that is signed already.
- `.load(program: str | Path | dict[str, Any], address: AddressLike | None=None) -> Program`: A client for a program: a Suncoil source file (`"bank.py"`), or the IDL of any Anchor-compatible program (a `.json` file or its content). A local chain also builds and deploys source files.
- `.balance(address: AddressLike) -> int`: The lamports at `address`.
- `.wallet(lamports: int=sol(100)) -> Keypair`: A new keypair with some lamports, for tests.
- `.transfer(source: Keypair, target: AddressLike, lamports: int) -> Receipt`: Send lamports from a wallet to any address.
- `.create_mint(authority: Keypair, decimals: int=9, *, mint: Keypair | None=None, freeze_authority: AddressLike | None=None, token_program: AddressLike=TOKEN_PROGRAM) -> Address`: Create a new token. `authority` may mint, and pays the rent.
- `.create_token_account(payer: Keypair, owner: AddressLike, mint: AddressLike) -> Address`: The token account of `owner` for `mint`, created if missing.
- `.mint_tokens(mint: AddressLike, owner: AddressLike, authority: Keypair, amount: int) -> Address`: Create tokens for `owner`, and the token account if missing.
- `.transfer_tokens(mint: AddressLike, source: Keypair, target: AddressLike, amount: int) -> Receipt`: Send tokens to a wallet, whose token account is created if missing.
- `.token_balance(mint: AddressLike, owner: AddressLike) -> int`: The tokens in the associated token account of `owner`.
- `.token_account(address: AddressLike) -> tokens.TokenAccountInfo`: The content of a token account.
- `.mint(address: AddressLike) -> tokens.MintInfo`: The content of a mint.

#### `Cluster`

A cluster by name (`"devnet"`, `"testnet"`, `"mainnet"`,
`"localhost"`) or RPC address. `payer` pays the transaction fees:

    cluster = Cluster("devnet", payer=Keypair.load())

- `Cluster(url: str='localhost', payer: Keypair | None=None, commitment: str='confirmed', timeout: float=60)`
- `.request(method: str, *params: Any) -> Any`: Any call of Solana's JSON-RPC interface; gives its `result`.

#### `Instruction`

One call of a program. It remembers the `keypairs` it was made with,
so `chain.send` can sign for them. They are not part of what is sent.

- `program: Address`
- `accounts: Sequence[AccountMeta]`
- `data: bytes`
- `keypairs: Sequence[Keypair]`
- `.with_keypairs(values: Iterable[object]) -> Instruction`: The same call, with those of `values` that are keypairs which have to sign.

#### `Keypair`

An address and the secret key that signs for it.

`Keypair()` creates a new one. Its text form never shows the secret.

- `Keypair(secret: bytes | None=None)`: `secret`: a 32-byte seed, or the 64 bytes of a keypair file.
- `.load(path: str | Path=DEFAULT_PATH) -> Keypair`: Read a keypair file of the Solana CLI, by default your own.
- `.from_base58(text: str) -> Keypair`: Read a secret key as wallets export it.
- `.save(path: str | Path) -> None`: Write a keypair file that only you can read. An existing file is never overwritten: a lost key cannot be restored.
- `.secret -> bytes`: The 64 bytes of the keypair. Whoever has them controls the address.
- `.public_key -> Address`: The same as `address`.
- `.sign(message: bytes) -> Signature`: Sign any bytes. Never sign what you do not understand: it could be a transaction.

#### `LAMPORTS_PER_SOL`

1 SOL is 1,000,000,000 lamports.

#### `LocalChain`

A new, empty chain. It starts in milliseconds and runs programs with
the same virtual machine as a validator (LiteSVM). SPL Token, Token-2022
and the associated token program are there from the start.

A wallet of its own pays the fees, so balances in tests are exact.

- `LocalChain()`
- `.set_account(address: AddressLike, account: AccountInfo) -> None`: Put any account on the chain, for example a copy from mainnet or a forged one to test the program's checks.
- `.set_time(unix_seconds: int) -> None`: Set the clock that programs read with `now()`.
- `.advance(seconds: int=0, slots: int=0) -> None`: Let time pass.
- `.deploy(path: str | Path, address: AddressLike | None=None) -> Address`: Put a compiled program (`.so`) on the chain.
- `.become_program(address: AddressLike) -> None`: Deploy a program at the address of a wallet, which keeps its lamports. Its owner can do this at any time, to block payments to it: test that nobody else loses something then. Load a program first.

#### `LookupTable`

An address lookup table: it lets a transaction name an account with
one byte instead of 32.

- `address: Address`
- `addresses: Sequence[Address]`

#### `MintInfo`

The content of a mint.

- `supply: int`
- `decimals: int`
- `mint_authority: Address | None`
- `freeze_authority: Address | None`
- `.decode(data: bytes) -> MintInfo`: Read the data of a mint.

#### `Program`

A client for one program, made from its IDL with `chain.load(...)`.

Every instruction is a method, and every account type an attribute:

    receipt = bank.deposit(owner=alice, amount=5)
    vault = bank.Vault.get(owner=alice)
    print(vault.balance)

- `Program(idl: dict[str, Any], chain: Chain, address: Address)`
- `.read_struct(address: AddressLike, name: str, offset: int=0) -> Record`: A `@struct` in the data of an account, as `read(account, offset, Post)` gives it in a program: `forum.read_struct(posts, "Post", 333)`.
- `.decode_event(data: bytes) -> Record | None`: An event from the log; its name is under `"event"`.

#### `PublicKey`

Another name for `Address`.

#### `Receipt`

The result of a transaction.

- `signature: Signature`
- `logs: list[str]`
- `units: int`
- `fee: int`
- `events: list[Record]`
- `returned: Any`
- `.printed -> list[str]`: The lines that programs printed.

#### `Record`

Values with names: `vault["balance"]` or `vault.balance`. A field
called like a method of dict, such as `items`, hides the method.

#### `RpcError`

The cluster could not answer a request.

`signature` is set if a transaction was sent and its result is not
known: it may have run. Look it up before you send it again.

- `RpcError(message: str, code: int | None=None, data: Any=None, signature: Signature | None=None)`

#### `Signature`

A 64-byte signature. A transaction is known by its first one.

- `.verify(address: Address, message: bytes) -> bool`: True if the keypair of `address` signed `message`.

#### `TokenAccountInfo`

The content of a token account.

- `mint: Address`
- `owner: Address`
- `amount: int`
- `delegate: Address | None`
- `delegated_amount: int`
- `is_frozen: bool`
- `.decode(data: bytes) -> TokenAccountInfo`: Read the data of a token account.

#### `Transaction`

Instructions, signed by the owners of the accounts that need it.

`chain.send(...)` builds, signs and sends transactions for you. Use
this class to sign with several people or to send later:

    transaction = Transaction([instruction], fee_payer=alice, blockhash=chain.latest_blockhash())
    transaction.sign(alice, bob)
    chain.send_transaction(transaction)

- `Transaction(instructions: Sequence[Instruction], fee_payer: AddressLike, blockhash: bytes, lookup_tables: Sequence[LookupTable]=())`
- `.sign(*keypairs: Keypair) -> Transaction`: Add signatures. Keypairs that do not have to sign are an error.
- `.add_signature(address: Address, signature: Signature) -> None`: Add a signature made elsewhere, for example by a hardware wallet.
- `.missing_signers -> list[Address]`: Who still has to sign.
- `.message_bytes -> bytes`: What the signers sign.
- `.signature -> Signature`: The signature that names the transaction.
- `.to_solders(allow_unsigned: bool=False) -> VersionedTransaction`: The same transaction for the `solders` package.

#### `TransactionExpired`

A transaction was not taken into a block in time, and never will be.
It is safe to create it again.

#### `TransactionFailed`

A transaction was rejected; nothing changed on the chain.

`message` is the reason, `place` the line of the program that failed
(`bank.py:25`), if known, `code` the error code of the program.

- `TransactionFailed(message: str, code: int | None, place: str | None, logs: list[str], signature: Signature | None=None)`

#### `compute_unit_limit`

```text
compute_unit_limit(units: int) -> Instruction
```

Allow a transaction to use up to `units` compute units.

#### `compute_unit_price`

```text
compute_unit_price(micro_lamports: int) -> Instruction
```

Pay a priority fee per compute unit, in millionths of a lamport.

#### `create_account`

```text
create_account(payer: AddressLike, account: AddressLike, lamports: int, size: int, owner: AddressLike) -> Instruction
```

Create an account of `size` bytes for the program `owner`. Both
`payer` and `account` sign.

#### `keccak256`

```text
keccak256(*parts: bytes) -> bytes
```

The Keccak-256 hash of all parts together, like `keccak256(...)` in a
program for bytes. Numbers have to be converted before:
`number.to_bytes(8, "little")` for a `u64`.

#### `memo`

```text
memo(text: str, *signers: AddressLike) -> Instruction
```

Put a note into the transaction.

#### `signature_check`

```text
signature_check(signer: AddressLike, message: bytes, signature: Signature) -> Instruction
```

Let Solana's Ed25519 program check a signature made with
`keypair.sign(message)`. Put it right before the instruction that asks
`check.verifies(signer, ...)`.

#### `sol`

```text
sol(amount: int | float | str | Decimal) -> int
```

SOL as lamports: `sol(1.5)` is 1500000000.

#### `to_sol`

```text
to_sol(lamports: int) -> Decimal
```

Lamports as an exact amount of SOL.

#### `token_address`

```text
token_address(owner: AddressLike, mint: AddressLike, token_program: AddressLike=TOKEN_PROGRAM) -> Address
```

The associated token account: where wallets keep tokens of `mint`.

#### `transfer`

```text
transfer(source: AddressLike, target: AddressLike, lamports: int) -> Instruction
```

Send lamports from a wallet, which signs.

## Known addresses: `suncoil.addresses`

| Name | Address |
|---|---|
| `SYSTEM_PROGRAM` | `11111111111111111111111111111111` |
| `STAKE_PROGRAM` | `Stake11111111111111111111111111111111111111` |
| `VOTE_PROGRAM` | `Vote111111111111111111111111111111111111111` |
| `COMPUTE_BUDGET_PROGRAM` | `ComputeBudget111111111111111111111111111111` |
| `UPGRADEABLE_LOADER` | `BPFLoaderUpgradeab1e11111111111111111111111` |
| `ADDRESS_LOOKUP_TABLE_PROGRAM` | `AddressLookupTab1e1111111111111111111111111` |
| `ED25519_PROGRAM` | `Ed25519SigVerify111111111111111111111111111` |
| `SECP256K1_PROGRAM` | `KeccakSecp256k11111111111111111111111111111` |
| `TOKEN_PROGRAM` | `TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA` |
| `TOKEN_2022_PROGRAM` | `TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb` |
| `ASSOCIATED_TOKEN_PROGRAM` | `ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL` |
| `MEMO_PROGRAM` | `MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr` |
| `TOKEN_METADATA_PROGRAM` | `metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s` |
| `CLOCK_SYSVAR` | `SysvarC1ock11111111111111111111111111111111` |
| `RENT_SYSVAR` | `SysvarRent111111111111111111111111111111111` |
| `INSTRUCTIONS_SYSVAR` | `Sysvar1nstructions1111111111111111111111111` |
| `SLOT_HASHES_SYSVAR` | `SysvarS1otHashes111111111111111111111111111` |
| `WRAPPED_SOL_MINT` | `So11111111111111111111111111111111111111112` |

## Errors of running programs

Your own messages have codes from 6000. Codes below 5000 mean the same as in Anchor.

| Code | Message | What to do |
|---|---|---|
| 101 | unknown instruction | The program has no such instruction. Is the deployed version older than the client? |
| 102 | the instruction data does not match the arguments | The client was made for another version. |
| 2000 | the account must be writable | The program says `Mut`; mark the account as writable in the call. |
| 2002 | the account must sign the transaction | Pass the keypair, not only the address. |
| 2005 | the account must keep its rent-exempt minimum balance | Take out less, or close the account. |
| 2006 | the address does not match the account's seeds | Compute it with `program.Class.address(...)`. |
| 2011 | an account cannot be closed into itself | Choose another account to receive the lamports. |
| 2012 | this is not the expected address | The parameter has `At(...)`, or is a program with a fixed address. |
| 2040 | the same account was passed twice | Two parameters that can change need two accounts. |
| 3002 | the account has a different type | It belongs to the program, but to another `@account` class. |
| 3003 | the account data does not have the expected layout | Was the class changed after the account was created? |
| 3005 | not enough accounts | The client was made for another version. |
| 3007 | the account does not exist or belongs to another program | Create it first, and check the address. |
| 3008 | wrong program address | Pass the program that the parameter names. |
| 3011 | the account already exists or is not a plain wallet | `Init` creates an account only once: use `InitIfNeeded` if it may exist. |
| 3012 | the account is not initialized | It exists, but has no content yet. |
| 4102 | the number does not fit in the target type | Check the value before `u8(...)` and similar conversions. |
| 5900 | the index is out of range | Compare it with `len(...)` first. |
| 5901 | the value is None | Test `is not None` first. |
| 5902 | the list is full | `Max(...)` is reached. |
| 5903 | the list is empty | `pop()`, `min(items)` and `max(items)` need an item. |
| 5904 | outside the account's data, or not a valid value | Check the offset of `read` or `write`. |
| 5905 | the program did not return a value of this type | Use `returned_value` right after `invoke`. |
| 5906 | the accounts of this instruction need too much memory | Use fewer or smaller accounts at once. |
| 5907 | the text is too long | `Max(...)` counts bytes: `é` has two. |
| 5908 | the list or text does not contain this value | Test `value in items` before `index(...)` and `remove(...)`. |
| 5909 | these bytes are not UTF-8 text | `decode()` needs the bytes of a text. |
| 5917 | this text is not a whole number | `u64(text)` needs digits, like `42`. |
| 5918 | tests like `isdigit()` only support ASCII characters | Python knows digits and letters of many scripts; test other text with your own list. |
| 5910 | `lower()` does not support the letter `Σ` | Its small form depends on its place in the word. |
| 5911 | the separator is empty | `split(...)` needs text to look for. |
| 5912 | this is not one character | `ord(...)` takes text with one character, and `chr(...)` the number of one. |
| 5913 | the dict or set does not contain this key | Test `key in items` first, or use `items.get(key, default)` or `discard`. |
| 5914 | the dict or set is full | `Max(...)` is reached. |
| 5915 | the dict or set is empty | `popitem()` and `pop()` of a set need an item. |
| 5916 | the dict or set got or lost a key inside a loop over it | Loop over a copy: `for key in list(items)`. |
| | arithmetic overflow, or division by zero | A number got too large or negative. Check first; use `u128` for products. |
| | not enough lamports | Check `lamports_of(...)` first. |

Other programs have their own codes. Those of the token programs start at 0: 1 is "insufficient funds", 3 "mint mismatch", 4 "owner does not match".

## Errors of `suncoil check`

| Code | Meaning |
|---|---|
| SC0100 | The file is not valid Python. |
| SC0101 | This form of statement cannot be used here. |
| SC0102 | Suncoil does not support this part of Python; the hint shows what to use instead. |
| SC0201 | The name is not defined or not imported. |
| SC0202 | Imports must be `from suncoil import ...`, or from a file next to the program. |
| SC0203 | The name exists already. |
| SC0301 | This is not a type for values, or its size is missing or wrong. |
| SC0302 | The operands do not fit together. Convert one of them, for example `u64(x)`. |
| SC0303 | There is no such attribute, field or variant. |
| SC0304 | This expression cannot be used here. |
| SC0305 | The value has another type than needed. |
| SC0306 | The value does not fit: too large, too long, or not valid. |
| SC0307 | The type is not clear. Write it down: `x: u64 = 5`. |
| SC0308 | Division by zero. |
| SC0401 | The program has no `@instruction`. |
| SC0402 | A decorator is missing, unknown or in the wrong place. |
| SC0404 | The definition of a class is not possible. |
| SC0405 | The parameters of a function are not possible. |
| SC0406 | `return` does not match the return type. |
| SC0407 | Creating accounts needs exactly one `Payer`. |
| SC0408 | The type of an account parameter is not possible. |
| SC0409 | A function is called with the wrong arguments. |
| SC0410 | Parameters and loop variables cannot get a new value. |
| SC0411 | The value cannot be changed, or Python would change a second place with it. For accounts, use `Mut[...]`; for a separate copy, use `deepcopy`. |
| SC0412 | Accounts are not values: they cannot be stored or compared. Use their address. |
| SC0413 | This cannot be a seed of an address. |
| SC0414 | Seed fields never change after the account was created, because its address depends on them. |
| SC0415 | Solana does not allow a call to another program after lamports were taken out of an account. |
| SC0416 | Some path through the function ends without `return`. |
| SC0417 | `close_account` is not possible here. |
| SC0418 | This account cannot be used for this action. |
| SC0419 | Functions cannot call themselves. Use a loop. |
| SC0420 | A list gets a new value inside a loop over it. |
| SC0421 | Two instructions or accounts could not be told apart. |
| SC0423 | An optional account is used where it may be missing. Check it with `is not None` first. |
| SC0422 | A variable is a copy of something that has changed since. In Python it would have changed too. |
