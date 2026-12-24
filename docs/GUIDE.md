# Guide

Everything you need to write, test and deploy a Solana program in Python.
More complete programs are in [examples/](../examples/), each with tests.

Suncoil is a study project. Nobody has audited it: do not use it with real money.

- [Start](#start)
- [Programs](#programs)
- [Accounts](#accounts)
- [Values](#values)
- [SOL](#sol) and [tokens](#tokens)
- [Other programs](#other-programs)
- [Events and logs](#events-and-logs)
- [Errors](#errors)
- [Tests](#tests)
- [Clients](#clients)
- [Deploy](#deploy)
- [Limits](#limits)

## Start

New to Solana? The [tutorial](TUTORIAL.md) explains everything step by step.

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and the
[Solana CLI](https://solana.com/docs/intro/installation).

```bash
uv tool install "suncoil[test]"
suncoil doctor                      # is everything there?
```

Then, anywhere:

```bash
suncoil new bank --template vault   # or another one of the examples
cd bank
uv run suncoil test
```

The templates are the [examples](../examples/README.md). The
[cookbook](COOKBOOK.md) has short solutions for common tasks, the
[reference](REFERENCE.md) every function and every error.

| Command | What it does |
|---|---|
| `suncoil check` | finds mistakes, in milliseconds |
| `suncoil test` | builds the program and runs the tests on a local chain |
| `suncoil build` | builds the program (`.so`) |
| `suncoil client` | writes a TypeScript client |
| `suncoil idl` | prints the interface, compatible with Anchor |
| `suncoil deploy` | deploys or upgrades the program |
| `suncoil doctor` | checks your installation |

Commands use the program named in `pyproject.toml`
(`[tool.suncoil] program = "bank.py"`), or the file you give them.

## Programs

A program keeps its data in **accounts**. An `@account` class says what is in
them, and `@instruction` functions are what people can call.

```python
from suncoil import Address, Init, Mut, Payer, Seed, Signer, account, instruction, require, u64


@account
class Vault:
    owner: Address
    balance: u64

    def seeds(self) -> tuple[Seed, ...]:
        """One vault per owner."""
        return ("vault", self.owner)


@instruction
def open(owner: Payer, vault: Init[Vault]) -> None:
    vault.owner = owner.key


@instruction
def add(owner: Signer, vault: Mut[Vault], amount: u64) -> None:
    require(vault.owner == owner.key, "not your vault")
    vault.balance += amount
```

- `require(condition, message)` stops the transaction if the condition is
  false. Nothing it did remains. `assert condition, message` does the same.
- An instruction can return a value: `-> u64`.
- Functions without a decorator are helpers. They can take accounts too.
- Methods of an `@account` class can change it: `vault.deposit(5)`.
- A program can have several files: `from prices import fee`.

**Who may do what is your decision.** Suncoil checks that `owner` signed and
that `vault` is a real `Vault`. Only your `require` connects the two.

Arguments can have names, in programs and in tests. With two or more, names
show which value is which, and all examples use them:

```python
transfer_lamports(source=pool, target=owner, amount=amount)
```

`require(test, "message")` is clear without them. Python has no names for the
arguments of some functions, such as `min(a, b)`.

## Accounts

The type of a parameter says what is checked before your code runs.

| Parameter | What you get |
|---|---|
| `Vault` | an account of your program, to read |
| `Mut[Vault]` | ... to change |
| `Init[Vault]` | a new account, paid for by the `Payer` |
| `InitIfNeeded[Vault]` | a new account, or the one that exists |
| `Signer` | someone who signed the transaction |
| `Payer` | a signer who pays for new accounts |
| `Wallet` | a wallet or a PDA without data |
| `TokenAccount`, `Mint` | a token account or mint, of SPL Token or Token-2022 |
| `Program` | another program |
| `AnyAccount` | any account; **you** have to check it |
| `Vault \| None`, `Mut[Vault] \| None`, `Signer \| None` | an account that may be missing |
| `list[AnyAccount]` | all further accounts, as the last parameter |
| `list[Mut[Vault]]` | the same, each one checked in a `for` loop; also with `Signer`, `Wallet`, `TokenAccount`, `Mint` |
| `Annotated[Program, At(ADDRESS)]` | only the account at this address |

The last one works with every type, also your own:
`Annotated[Config, At(ADDRESS)]`. `Mut[...]` also works with `Signer`, `Wallet`, `TokenAccount`, `Mint` and
`AnyAccount`. All of these have `.key`, their address. For your own accounts
use `address_of(vault)`.

The same account cannot be passed for two parameters if one of them could
change what the other one sees; the transaction then fails with error 2040.

**Paying somebody who does not sign.** Take `Mut[AnyAccount]` and check its
`key`. `Wallet` also checks that the System Program owns the account. That
sounds safer, but people can give their wallet to another program, so the
loser of a game could block the payment of the winner in this way.

People can also deploy a program at the address of their wallet, so test
your payments with `chain.become_program(...)`. Solana rejects
many payments to such an address, but `transfer_lamports`, `close_account` and
`close_token_account` still work. A program that you call with `invoke` and
that pays somebody does not have this protection: let it pay an account of your
program, and pay from there.

**Seeds.** An account class with `seeds()` lives at an address computed from
its own fields (a program-derived address, PDA). Clients can find it without
being told, and nobody can pass a wrong one. Seed fields are set when the
account is created and never change. Without `seeds()`, a new account needs a
keypair of its own.

**InitIfNeeded.** A new account starts with zeros and empty values. Set the
seed fields every time; if they do not fit the address, the transaction
fails.

**Optional accounts.** With `| None`, a transaction can leave an account out.
Every use must come after a check, or `suncoil check` reports it:

```python
from suncoil import Address, Mut, Seed, Signer, account, instruction, require, u64


@account
class Profile:
    owner: Address
    points: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("profile", self.owner)


@instruction
def buy(buyer: Signer, profile: Mut[Profile], referrer: Mut[Profile] | None, price: u64) -> None:
    require(profile.owner == buyer.key, "not your profile")
    profile.points += price
    if referrer is not None:
        referrer.points += price // 10
```

Clients leave it out or pass `None`. The sender decides that, so never treat a
missing account as a proof of something. `Init[Vault] | None` creates the
account only if it is given. A `Payer` cannot be optional.

## Values

| Type | |
|---|---|
| `u8` ... `u128`, `i8` ... `i128` | integers; overflow stops the transaction |
| `bool`, `Address` | |
| `Annotated[str, Max(32)]` | text of up to 32 bytes |
| `Annotated[bytes, Max(64)]`, `Annotated[bytes, Exactly(32)]` | |
| `Annotated[list[u64], Max(10)]`, `Annotated[list[u64], Exactly(4)]` | |
| `Annotated[dict[Address, u64], Max(10)]` | keys and their values, in the order they were added |
| `Annotated[set[Address], Max(10)]` | each value once |
| `u64 \| None` | a value that can be missing |
| `class Status(Enum)` | one of several names, numbered from 0 |
| `@struct class Option` | several values together |

```python
from enum import Enum
from typing import Annotated

from suncoil import Address, Max, Mut, Signer, account, instruction, now, require, struct, u64

MAX_BIDS: u64 = 16


class Status(Enum):
    OPEN = 0
    CLOSED = 1


@struct
class Bid:
    bidder: Address
    amount: u64


@account
class Auction:
    title: Annotated[str, Max(40)]
    status: Status
    bids: Annotated[list[Bid], Max(MAX_BIDS)]
    winner: Address | None


@instruction
def bid(bidder: Signer, auction: Mut[Auction], amount: u64) -> None:
    require(auction.status == Status.OPEN, "the auction is closed")
    for earlier in auction.bids:
        require(amount > earlier.amount, "too low")
    auction.bids.append(Bid(bidder=bidder.key, amount=amount))
    auction.winner = bidder.key
```

- Integers of different types do not mix in calculations: write `u64(small)`.
  They can be compared, and constants fit in where they are used.
- `u64("12")` reads a number from text, and fails if there is none.
- `//` and `%` work as in Python, also for negative numbers. There are no
  floating-point numbers: count in the smallest unit.
- `wrapping_add`, `wrapping_sub` and `wrapping_mul` ignore overflow.
- `mul_div(a, b, divisor)` is `a * b // divisor` where the product may be too
  large for the type; `mul_div_up` rounds up. `isqrt` comes from `math`.
- Text, bytes and lists grow with `+=`. Lists have `append`, `insert`,
  `extend`, `pop`, `remove`, `index` and `clear`, and `del items[0]`.
  `items[-1]` is the last one.
- Dicts have `get`, `pop`, `popitem`, `setdefault`, `update`, `keys`, `values`,
  `items`, `clear`, `copy` and `|`; sets have `add`, `remove`, `discard`, `pop`,
  the operators `|`, `&`, `-`, `^`, `<=` and their methods. A missing key stops
  the transaction, like a full dict. Keys can be numbers, bool, addresses,
  text, Enum values, and tuples of them.
- A dict looks at its keys one after another, so it is meant for tens of
  entries. For more, use [one account for each key](COOKBOOK.md#one-account-per-user).
- Python promises no order for sets. Here a loop follows the order in which the
  items were added.
- Lists and bytes can be cut like in Python: `items[1:3]`, `items[-2:]`. A
  slice is a copy, also `items[:]`.
- `u64.from_bytes(data[:8], "little")` makes a number of bytes, and `bytes(32)`
  is 32 zeros.
- `f"Cat #{number}"` is text, for `print` and as a value.
- Storing a list or struct copies it, as the account keeps its own data. If
  Python would see a difference, `suncoil check` reports it. For example,
  after `best = book.bids[0]` and `book.bids[0].size -= 5`, Python also changes
  `best.size`; here it is an error to read it.
- If you want two separate values, say so: with `from copy import deepcopy`,
  `book.last = deepcopy(book.bids[0])`.
- Shorter text and lists fit where longer ones do; for a list in a variable,
  write `book.items = few[:]`. Longer text needs `name = long[:]`, which fails
  if it does not fit.
- A value that can be None must get a type without None before it goes into a
  hash or a signed message: `known: u64 = maybe`.
- Addresses, text and bytes can be compared with `<`, for example to pass the
  two tokens of a pool in one fixed order.
- A name for an item changes the item, as in Python: `best = book.bids[0]`,
  then `best.size -= 5`, or `for bid in book.bids: bid.size = 0`. This must come
  before the list loses or moves items. In a larger expression, like
  `total = stack.pop() + stack.pop()`, nothing else may read the same place.
- `[first.key, second.key]` needs no annotation if the items show the type. Such
  a list keeps its size; write `Annotated[list[Address], Max(5)]` to add more.

A name for a type, and a list that never changes:

```python
from typing import Annotated

from suncoil import Exactly, Max, Signer, instruction, u8, u64

Hash = Annotated[bytes, Exactly(32)]
Name = Annotated[str, Max(8)]
NAMES: Annotated[list[Name], Exactly(3)] = ["stone", "paper", "scissors"]
WINS: Annotated[list[Annotated[list[bool], Exactly(3)]], Exactly(3)] = [
    [False, False, True],
    [True, False, False],
    [False, True, False],
]


@instruction
def compare(player: Signer, mine: u64, other: u64, salt: Hash) -> bool:
    print(f"{NAMES[mine]} against {NAMES[other]}")
    return WINS[mine][other]
```

## Python

Programs are ordinary Python with types. This one uses much of it:

```python
from enum import Enum
from typing import Annotated

from suncoil import Max, Mut, Payer, Init, account, instruction, struct, u8, u64


class Size(Enum):
    SMALL = 0
    LARGE = 1


@struct
class Item:
    price: u64
    count: u64 = 1

    def cost(self, discount: u64 = 0) -> u64:
        return self.price * self.count - discount


@account
class Cart:
    items: Annotated[list[Item], Max(8)]
    prices: Annotated[list[u64], Max(8)]


def cheapest_and_best(prices: Annotated[list[u64], Max(8)]) -> tuple[u64, u64]:
    return min(prices), max(prices)


def shipping(size: Size) -> u64:
    match size:
        case Size.SMALL:
            return 5
        case Size.LARGE:
            return 20


@instruction
def create(payer: Payer, cart: Init[Cart]) -> None:
    pass


@instruction
def add(cart: Mut[Cart], price: u64, count: u64) -> None:
    cart.items.append(Item(price=price, count=count))
    cart.prices = sorted(item.price for item in cart.items)


@instruction
def checkout(cart: Mut[Cart], size: u8) -> u64:
    if not cart.items:
        raise ValueError("the cart is empty")
    low, high = cheapest_and_best(cart.prices)
    total = sum(item.cost() for item in cart.items) + shipping(Size(size))
    if any(item.count >= 10 for item in cart.items):
        rate: u64 = 90
    else:
        rate = 100 if high < low * 2 else 95
    whole, rest = divmod(total * rate, 100)
    for i, price in enumerate(reversed(cart.prices), start=1):
        print(f"{i}. {price}")
    return whole + (1 if rest > 0 else 0)
```

**What works:**

- `if`, `while`, `for`, both loops with `else`, `break`, `continue`, `match`
  with numbers, text, Enum variants, `None`, `a | b`, a name and `_`.
- Loops over lists, bytes, `(1, 2, 3)`, an Enum class, `range` with any
  constant step, `enumerate`, `zip` and `reversed`.
- `a, b = b, a`, `a = b = 0`, `divmod`, and functions that return a tuple.
- `sum`, `min`, `max`, `any`, `all` and `sorted`, also with
  `x for x in items if ...`; `len`, `abs`, `pow`, `str`, `bool`.
- Parameters that are numbers, text or the like can get a new value.
- List comprehensions, also with several `for`: `large = [p * 2 for p in book.prices if p > 100]`, and
  `book.orders = [order for order in book.orders if order.size > 0]` to remove
  items; the same with a dict: `{k: v for k, v in votes.items() if v > 0}`. A new list has room for as many items as its source; for more, or with
  another source than a list, give the variable a type.
- `start <= now() < end`.
- `items + more`, `[0] * 8`, `sort`, `reverse`, `count`, `copy`.
- Text and bytes: `+`, `in`, `startswith`, `endswith`, `encode`, `decode`,
  `hex`, and `number.to_bytes(8, "little")`.
- Default values of parameters and `@struct` fields, `*args`, `lambda`, and
  functions inside functions.
- Classes: methods, inheritance, `@property`, `@staticmethod`, `@classmethod`,
  constants (`ClassVar`), methods of an Enum, and exceptions of your own.
- Functions and methods can change a list, dict or `@struct` that they get, as
  in Python.
- `items[::2]`, `items[1:3] = [5]`, `if (price := best(book)) > 10:`, tuples in
  variables, and `with` for functions with `@contextmanager`.
- Text: `len(text)`, `text[0]`, `text[::-1]`, loops, `upper`, `lower`, `strip`,
  `split`, `join`, `replace`, `find`, `isdigit`, `f"{amount:>10,}"` and more.
- Types in quotes, as in `def is_above(self, other: "Role") -> bool` inside
  `class Role`; `best = price if price > 0 else None`.
- `if items:` for lists, dicts, sets, text and bytes; `status.value` and
  `Status(1)`.

```python
from typing import Annotated, ClassVar

from suncoil import Address, Init, Max, Mut, Payer, Signer, account, instruction, require, u16, u64


class NotAllowed(Exception):
    pass


@account
class Owned:
    owner: Address

    def check(self, signer: Address) -> None:
        if signer != self.owner:
            raise NotAllowed("not the owner")


@account
class Club(Owned):
    LIMIT: ClassVar[u64] = 100
    points: Annotated[dict[Address, u64], Max(20)]
    banned: Annotated[set[Address], Max(20)]

    @property
    def total(self) -> u64:
        return sum(self.points.values())


@instruction
def found(owner: Payer, club: Init[Club]) -> None:
    club.owner = owner.key


@instruction
def reward(owner: Signer, club: Mut[Club], member: Address, points: u64) -> u64:
    club.check(owner.key)
    require(member not in club.banned, "this member is banned")
    club.points[member] = club.points.get(member, 0) + points
    require(club.total <= Club.LIMIT, "too many points")
    return club.total


@instruction
def ban(owner: Signer, club: Mut[Club], member: Address) -> None:
    club.check(owner.key)
    club.banned.add(member)
    club.points.pop(member, None)


@instruction
def best(club: Club) -> Address:
    return max(club.points, key=lambda member: club.points[member])


@instruction
def even_scores(club: Club) -> u16:
    return u16(len({score for score in club.points.values() if score % 2 == 0}))
```

**What does not work, and what to write instead:**

| Python | Instead |
|---|---|
| `float`, `/`, `round` | integers in the smallest unit, `//`, `mul_div` |
| `int`, `x = 5` without a type | `u64`, `x: u64 = 5` |
| `if amount:`, `maybe or 5` | `if amount != 0:`, `5 if maybe is None else maybe`; 0 and None are easily confused |
| `try` ... `except` | check first; a failure undoes the whole transaction |
| recursion | a loop, because Solana's call stack is small |
| generators with `yield` | a list; `yield` works in a `@contextmanager` |
| `views = votes.items()` in a variable | loop over it, or `list(votes.items())` |
| `[*items, 5]` | `items + [5]` |
| `global`, `async`, `isinstance` | an account, plain calls, a `match` over an Enum |
| `import` of other packages | `suncoil`, files in the same folder, and `isqrt`, `deepcopy`, `Enum`, `Annotated`, `contextmanager` |

Each of these gives an error with a hint, never a program that does something
else. A variable that only one branch of an `if` assigns does not exist after
it, as Python could fail there too.

## SOL

One SOL is 1,000,000,000 lamports.

```python
from suncoil import Mut, Seed, Signer, Wallet, account, close_account, instruction, transfer_lamports, Address, u64


@account
class Jar:
    owner: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("jar", self.owner)

    def pay(self, target: Mut[Wallet], amount: u64) -> None:
        transfer_lamports(source=self, target=target, amount=amount)


@instruction
def tip(guest: Mut[Signer], jar: Mut[Jar], amount: u64) -> None:
    transfer_lamports(source=guest, target=jar, amount=amount)


@instruction
def take(owner: Mut[Signer], jar: Mut[Jar], amount: u64) -> None:
    assert jar.owner == owner.key, "not your jar"
    jar.pay(target=owner, amount=amount)


@instruction
def close(owner: Mut[Signer], jar: Mut[Jar]) -> None:
    assert jar.owner == owner.key, "not your jar"
    close_account(account=jar, target=owner)


@instruction
def pay_from_pot(player: Signer, pot: Mut[Wallet], winner: Mut[Wallet], amount: u64) -> None:
    assert amount < 1000, "too much"
    transfer_lamports(source=pot, target=winner, amount=amount, seeds=("pot", player.key))
```

An account always keeps the lamports that Solana requires for its size. A PDA
without data, like `pot`, is given by its seeds. In a method, `self` is also
the account.

`find_address("vault", owner)` gives the address of a PDA of this program, and
with `program=...` one of another program. For example, a wallet keeps its
tokens at
`find_address(owner, TOKEN_PROGRAM, mint, program=ASSOCIATED_TOKEN_PROGRAM)`.

## Tokens

```python
from suncoil import AnyAccount, Mint, Mut, Payer, TokenAccount, create_token_account, instruction, transfer_tokens, u64


@instruction
def send(sender: Payer, receiver: AnyAccount, mint: Mint, source: Mut[TokenAccount], target: Mut[AnyAccount],
         amount: u64) -> None:
    create_token_account(payer=sender, account=target, owner=receiver, mint=mint)  # if it is missing
    transfer_tokens(source=source, target=target, authority=sender, amount=amount)
```

| | |
|---|---|
| `create_mint` | a new token; with `name=...`, wallets show its name and picture |
| `mint_tokens`, `burn_tokens` | create and destroy tokens |
| `set_mint_authority(mint, owner, None)` | nobody can ever create more |
| `freeze_tokens`, `thaw_tokens` | stop an account from sending and receiving |
| `approve_tokens`, `revoke_tokens` | let somebody else take tokens |
| `close_token_account` | get the rent back |

Moving or burning 0 tokens checks the accounts, but does not call the token
program. So "move what is left, then close" works for an empty account that
somebody has frozen. Tokens in a frozen account stay there until it is thawed:
if your program takes tokens with a `.freeze_authority`, that person can stop it.

An NFT is a token with 0 decimals of which exactly one exists. The authority can be a signer, an account of your
program (it signs by itself), or a PDA given by `seeds=(...)`.

A Token-2022 mint can have a transfer hook, a program that is asked about each
transfer: [transfer_hook.py](../examples/transfer_hook.py) is one. To transfer
such a token from your program, call Token-2022 with `invoke` and pass the
accounts that the hook needs.

A `TokenAccount` has `.mint`, `.owner`, `.amount`, `.delegate` and
`.is_frozen`; a `Mint` has `.supply`, `.decimals`, `.mint_authority` and
`.freeze_authority`. Check `.mint` and `.owner` with `require` whenever they
matter. See [escrow.py](../examples/escrow.py) and [coin.py](../examples/coin.py).

## Other programs

`invoke` calls any program. The data is a tuple of values, encoded one after
another as almost all programs expect them.

```python
from typing import Annotated

from suncoil import AnyAccount, At, Mut, Program, Signer, discriminator, instruction, invoke, read, returned_value, u8, u64
from suncoil.addresses import SYSTEM_PROGRAM, TOKEN_PROGRAM


@instruction
def swap(user: Signer, pool: Mut[AnyAccount], exchange: Annotated[Program, At(TOKEN_PROGRAM)], amount: u64) -> u64:
    invoke(program=exchange, accounts=[user, pool], data=(discriminator("global:swap"), amount))
    return returned_value(program=exchange, type=u64)


@instruction
def price(feed: AnyAccount) -> u64:
    assert feed.key != SYSTEM_PROGRAM, "not a price feed"
    return read(account=feed, offset=8, type=u64)
```

- Accounts keep the rights they have in your instruction. `readonly(pool)`
  passes one without the right to change it, and `*accounts` passes a whole
  list on.
- `authority=vault` lets your program sign for its own account. For a PDA
  without data, add `seeds=(...)`.
- `raw(data)` leaves out the length of text or bytes.
- `write` also takes several values: `write(account, 0, (u32(1), raw(text)))`.
- Always fix the address of a program you call, with `At(...)` or `require`.
- `read`, `write` and `resize` work on the data of any account, also of ones
  too large to load. Check `owner_of(account)` before you trust it.
- `create_account(payer, posts, 0, seeds=("posts", topic))` makes such an
  account, which can grow up to 10 MB, by 10 KB in each instruction. The
  [forum](../examples/forum.py) keeps thousands of posts in one.

**Rust.** Anything Suncoil cannot say can be a Rust function in a file next to
the program:

```text
@rust("math.rs")
def square_root(value: u64) -> u64: ...
```

`math.rs` then has `pub fn square_root(value: u64) -> Result<u64, ProgramError>`.

## The running transaction

A `Transaction` parameter shows the instructions that run before and after
yours. Clients pass this account on their own.

```python
from suncoil import Signer, Transaction, instruction, program_id, require


@instruction
def play(player: Signer, transaction: Transaction) -> None:
    current = transaction.instructions[transaction.current_index]
    require(current.program == program_id(), "call this directly, not from another program")
    require(len(transaction.instructions) == 1, "nothing else in this transaction")
```

- `transaction.instructions[i]`, also `[-1]`; `len(...)` and `for` work too.
  `transaction.current_index` is the place of the running one.
- `last.calls(repay, pool=address_of(pool))`: it runs `repay` of this program,
  with this account as `pool`. The [flash loan](../examples/flash_loan.py)
  needs nothing else.
- `check.verifies(signer, *message)`: Solana checked a signature under these
  values. See [the cookbook](COOKBOOK.md#accept-a-signed-message).
- `.program`, `.accounts[i]`, `read(instruction, offset, type)` and
  `data_size(instruction)` give the rest.

These are the instructions a transaction lists. Calls that programs make
inside them are not visible.

## Events and logs

```python
from suncoil import Address, Signer, emit, event, instruction, u64


@event
class Paid:
    who: Address
    amount: u64


@instruction
def pay(who: Signer, amount: u64) -> None:
    print(f"paying {amount}")
    emit(Paid(who=who.key, amount=amount))
```

## Errors

`require(condition, "message")`, `assert condition, "message"` and `raise` with
any exception of Python stop the program:

```python
from suncoil import instruction, require, u64


@instruction
def order(count: u64) -> None:
    require(count > 0, "order something")
    if count > 100:
        raise ValueError("we do not have that many")
```

A failure undoes everything the transaction did, in all programs. So there is
no `try` in programs: check first, with `if`. What Suncoil checks by itself
fails in the same way: numbers that get too large or negative, division by
zero, an index outside a list, a full list, `None` where a value is needed, and
accounts that are not what their parameter says.

The message must be fixed text, because clients know it from the program's IDL.
To see values, `print` them first; the logs are part of the error. Each
message has a code, from 6000 on, in the order of the program.

Failures say what happened and where:

```text
bank.py:24: not your vault (error 6000)
account `vault`: the address does not match its seeds (error 2006)
```

Mistakes found by `suncoil check` point at the code and suggest a fix:

```text
error[SC0302]: cannot combine u64 and u8 in `+`
  --> bank.py:21:13
   |
21 |     total = vault.balance + fee
   |             ^^^^^^^^^^^^^^^^^^^
  = help: convert explicitly, e.g. u64(fee)
```

## Tests

Tests are ordinary pytest tests. The `chain` fixture is a new, empty chain
inside the test process; a test takes milliseconds.

```python
import pytest

from suncoil.client import LocalChain, TransactionFailed, sol


def test_only_the_owner(chain: LocalChain) -> None:
    bank = chain.load("bank.py")  # builds and deploys it
    alice, mallory = chain.wallet(), chain.wallet(sol(5))

    bank.open(owner=alice)
    bank.add(owner=alice, amount=7)
    assert bank.Vault.get(owner=alice).balance == 7

    with pytest.raises(TransactionFailed, match="not your vault"):
        bank.add(owner=mallory, vault=bank.Vault.address(owner=alice), amount=1)
```

- Leave out accounts that can be found: PDAs, and programs like the System
  Program.
- A call returns a receipt with `.returned`, `.events`, `.printed`, `.logs`,
  `.units` (compute units) and `.fee`.
- `chain.set_time(...)` and `chain.advance(seconds=60)` move the clock.
- `chain.create_mint(...)`, `chain.mint_tokens(...)` and
  `chain.token_balance(...)` set up tokens.
- `chain.set_account(...)` writes any account, to play the attacker.
- `chain.become_program(alice)` deploys a program at the address of a wallet, as
  its owner can do. Test that Alice cannot block others with it when they pay her.

### Automatic attacks

```bash
uv run pytest --attack
```

This runs the same tests. Before each transaction that works, it simulates
changed ones: a signature is missing, a stranger signs, an account is forged
or belongs to somebody else, tokens are worthless, or bytes of the data are
damaged. What worked is listed at the end:

```text
bank.add: anybody can be `owner`
```

That is right for an instruction that everybody may send, like a donation, and
a serious bug for one that pays out. Read each line. Then keep the list, so
that only new lines make the run fail:

```bash
uv run pytest --attack --attack-known tests/attacks.txt
```

The first run writes the file. After a change that opens something on purpose,
add the new line. The attacks only change what your tests do, so test every
instruction at least once. They do not replace a review of the program.

## Clients

**Python.** `Cluster` has the same methods as the local chain:

```python
from suncoil.client import Cluster, Keypair, sol

cluster = Cluster(url="devnet", payer=Keypair.load())
bank = cluster.load("bank.py")
alice = Keypair()
cluster.transfer(source=cluster.payer, target=alice, lamports=sol(1))
receipt = bank.open(owner=alice)
```

`cluster.load("idl.json")` works with any Anchor program. To put several
instructions in one transaction:
`cluster.send(bank.open.instruction(...), bank.add.instruction(...))`. The
keypairs you pass as accounts sign it.

Ready-made classes in `suncoil.client`:

| | |
|---|---|
| `Address` (also `PublicKey`) | `str(address)`, `Address.derive(program, *seeds)`, `.is_on_curve` |
| `Keypair` | `.load()`, `.save(path)`, `.from_base58(text)`, `.sign(message)`, `.address` |
| `Signature` | `.verify(address, message)` |
| `Transaction`, `LookupTable` | signing with several people, large transactions |
| `Instruction`, `AccountMeta` | instructions for any program |
| `transfer`, `create_account`, `memo`, `compute_unit_limit`, `compute_unit_price` | ready-made instructions |
| `token_address`, `MintInfo`, `TokenAccountInfo` | tokens |
| `sol`, `to_sol` | SOL to lamports and back |
| `keccak256` | the same hash as in programs; for SHA-256, Python has `hashlib` |

`bank.Vault.get(owner=alice)` reads an account, and
`forum.read_struct(posts, "Post", offset)` a `@struct` out of any account.

Known addresses, such as `TOKEN_PROGRAM`, are in `suncoil.addresses`.

**TypeScript.** `suncoil client` writes one file without dependencies. Its
instructions can be sent with [`@solana/kit`](https://github.com/anza-xyz/kit):

```ts
import { accounts, errors, events, instructions } from "./clients/bank.ts";

const instruction = await instructions.add({ owner: signer, amount: 5n });
const vault = await accounts.Vault.fetch(rpcUrl, await accounts.Vault.address({ owner: signer }));
```

Anchor's own clients work with the output of `suncoil idl`.

## Deploy

```bash
uv run suncoil deploy                      # devnet
uv run suncoil deploy --cluster mainnet    # asks first
```

The same command upgrades the program. Its address comes from
`keys/<program>-keypair.json`, which the first `deploy`, `client` or `idl`
creates. **Back this file up and never commit it.** The Solana CLI's keypair
pays and is the only one that can upgrade the program.

## Limits

- An account class can have 10 KB (10,232 bytes of fields), and the accounts
  of one instruction 32 KB of memory. Use `read` and `write` for larger ones.
- Arguments: 2000 bytes, but a transaction has only 1232 bytes in total. A
  returned value: 1024 bytes.
- The variables of one function: 4096 bytes. The build says if that is not
  enough.
- Text, lists, dicts and sets need a maximum size, because an account's size is fixed when
  it is created.
- Not available: what [Python](#python) lists, and enums whose variants hold
  values.
- Programs do not run as plain Python; tests run the compiled program.
