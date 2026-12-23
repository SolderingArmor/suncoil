# Your first Solana program

You will write a piggy bank: it keeps your SOL, only you can open it, and not
before the date you choose. You will also break it on purpose, because
that is how you learn to write safe programs.

You need to know Python. You do not need to know Rust or Solana.

1. [Install](#1-install)
2. [Five ideas](#2-five-ideas)
3. [Create an account](#3-create-an-account)
4. [Put money in](#4-put-money-in)
5. [Take money out, and get robbed](#5-take-money-out-and-get-robbed)
6. [Close the hole](#6-close-the-hole)
7. [Wait for the date](#7-wait-for-the-date)
8. [Put it on devnet](#8-put-it-on-devnet)
9. [What next](#9-what-next)

## 1. Install

Suncoil works on Linux and should work on macOS. On Windows, use
[WSL](https://learn.microsoft.com/windows/wsl/install), which is Linux
inside Windows. You need two tools first:

- [uv](https://docs.astral.sh/uv/getting-started/installation/), which manages
  Python and packages;
- the [Solana CLI](https://solana.com/docs/intro/installation), which builds
  and deploys programs.

Suncoil is not in the Python package index yet, so install it from its
repository. In the folder with this repository:

```bash
uv tool install --editable ".[test]"
suncoil doctor
```

`suncoil doctor` builds and runs a small program. The first time, it downloads
Solana's compiler, which can take some minutes. If something is missing, it
says what to do.

Now create a project, anywhere you like:

```bash
suncoil new piggy
cd piggy
uv run suncoil test
```

You get `piggy.py` (the program) and `tests/test_piggy.py`. They contain a
counter for now, and its tests pass. You will replace both.

## 2. Five ideas

- **An account** is a place on the chain with an address, a balance and
  data, like a file. Wallets are accounts too.
- **A program** is code on the chain. It keeps no data itself: the data is in
  accounts that belong to the program.
- **An instruction** is a function of a program that anyone can call. The
  caller lists all accounts it uses. That is why they are parameters.
- **A signer** has approved the call with their secret key.
- **Rent** is a deposit that every account must hold, depending on its size.
  You get it back when the account is closed.

And money: 1 SOL is 1,000,000,000 lamports. Programs count in lamports.

## 3. Create an account

Replace the content of `piggy.py`:

```python
"""A piggy bank."""

from suncoil import Address, Init, Payer, Seed, account, instruction


@account
class Piggy:
    owner: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("piggy", self.owner)


@instruction
def create(owner: Payer, piggy: Init[Piggy]) -> None:
    piggy.owner = owner.key
```

- `@account` says what is stored. Here it is the address of the owner.
- `seeds()` says where: the address is computed from the word "piggy" and the
  owner. Everybody has exactly one piggy bank, and anyone can find it.
- `Payer` signs and pays the rent. `Init[Piggy]` is created here.

And `tests/test_piggy.py`:

```python
from suncoil.client import LocalChain


def test_create(chain: LocalChain) -> None:
    program = chain.load("piggy.py")
    alice = chain.wallet()
    program.create(owner=alice)
    assert program.Piggy.get(owner=alice).owner == alice.address
```

`chain` is a new, empty Solana chain inside the test. `chain.wallet()` is a
new wallet with some SOL. You do not pass `piggy`: the client computes its
address from the seeds.

```bash
uv run suncoil test
```

## 4. Put money in

Add this to `piggy.py`:

```text
@instruction
def save(owner: Mut[Signer], piggy: Piggy, amount: u64) -> None:
    transfer_lamports(owner, piggy, amount)
```

and the new names to the import: `Mut`, `Signer`, `transfer_lamports` and
`u64`. Then let Suncoil look at it:

```bash
uv run suncoil check
```

```text
error[SC0411]: transfer_lamports changes `piggy`, which is read-only
  --> piggy.py:22:30
   |
22 |     transfer_lamports(owner, piggy, amount)
   |                              ^^^^^
  = help: declare the parameter as `piggy: Mut[Piggy]`
```

On Solana, a call must say which accounts it changes. `Mut` does that. With
the suggested fix, the program is:

```python
"""A piggy bank."""

from suncoil import Address, Init, Mut, Payer, Seed, Signer, account, instruction, transfer_lamports, u64


@account
class Piggy:
    owner: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("piggy", self.owner)


@instruction
def create(owner: Payer, piggy: Init[Piggy]) -> None:
    piggy.owner = owner.key


@instruction
def save(owner: Mut[Signer], piggy: Mut[Piggy], amount: u64) -> None:
    transfer_lamports(source=owner, target=piggy, amount=amount)
```

## 5. Take money out, and get robbed

Add an instruction that pays out:

```python
"""A piggy bank."""

from suncoil import Address, Init, Mut, Payer, Seed, Signer, account, instruction, transfer_lamports, u64


@account
class Piggy:
    owner: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("piggy", self.owner)


@instruction
def create(owner: Payer, piggy: Init[Piggy]) -> None:
    piggy.owner = owner.key


@instruction
def save(owner: Mut[Signer], piggy: Mut[Piggy], amount: u64) -> None:
    transfer_lamports(source=owner, target=piggy, amount=amount)


@instruction
def take(owner: Mut[Signer], piggy: Mut[Piggy], amount: u64) -> None:
    transfer_lamports(source=piggy, target=owner, amount=amount)
```

It looks fine, and it is a disaster. Think like a thief: what if somebody
else calls `take` with Alice's piggy bank? Write it as a test:

```python
from suncoil.client import LocalChain, sol


def test_mallory_steals(chain: LocalChain) -> None:
    program = chain.load("piggy.py")
    alice, mallory = chain.wallet(sol(10)), chain.wallet(sol(10))
    program.create(owner=alice)
    piggy = program.Piggy.address(owner=alice)
    program.save(owner=alice, piggy=piggy, amount=sol(3))

    program.take(owner=mallory, piggy=piggy, amount=sol(3))
    assert chain.balance(mallory) == sol(13)  # oh no
```

The test passes, so the money is gone. The parameter is called `owner`, but
nothing connects it to `piggy.owner`. Suncoil checked that this person signed
and that this is a real piggy bank. **Who may do what is your decision.**

Most hacked programs miss a check like this one.

## 6. Close the hole

One line in `save` and in `take` is enough:

```python
"""A piggy bank."""

from suncoil import (
    Address, Init, Mut, Payer, Seed, Signer, account, instruction, require, transfer_lamports, u64,
)


@account
class Piggy:
    owner: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("piggy", self.owner)


@instruction
def create(owner: Payer, piggy: Init[Piggy]) -> None:
    piggy.owner = owner.key


@instruction
def save(owner: Mut[Signer], piggy: Mut[Piggy], amount: u64) -> None:
    require(condition=piggy.owner == owner.key, message="not your piggy bank")
    transfer_lamports(source=owner, target=piggy, amount=amount)


@instruction
def take(owner: Mut[Signer], piggy: Mut[Piggy], amount: u64) -> None:
    require(condition=piggy.owner == owner.key, message="not your piggy bank")
    transfer_lamports(source=piggy, target=owner, amount=amount)
```

If a `require` fails, the whole transaction is undone. Now the theft must
fail:

```python
import pytest

from suncoil.client import LocalChain, TransactionFailed, sol


def test_mallory_fails(chain: LocalChain) -> None:
    program = chain.load("piggy.py")
    alice, mallory = chain.wallet(sol(10)), chain.wallet(sol(10))
    program.create(owner=alice)
    program.save(owner=alice, amount=sol(3))

    with pytest.raises(expected_exception=TransactionFailed, match="not your piggy bank"):
        program.take(owner=mallory, piggy=program.Piggy.address(owner=alice), amount=sol(3))
    program.take(owner=alice, amount=sol(3))
```

There is a bonus: Alice does not have to pass `piggy` any more. From the
`require`, clients know that it is the piggy bank of `owner`.

Write a test like `test_mallory_fails` for every rule in your programs.

## 7. Wait for the date

The last feature: nobody opens the piggy bank early, not even the owner. This
is the finished program:

```python
"""A piggy bank that stays closed until a date."""

from suncoil import (
    Address, Init, Mut, Payer, Seed, Signer, account, close_account, i64, instruction, now, require,
    transfer_lamports, u64,
)


@account
class Piggy:
    owner: Address
    opens_at: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("piggy", self.owner)


@instruction
def create(owner: Payer, piggy: Init[Piggy], opens_at: i64) -> None:
    require(condition=opens_at > now(), message="choose a date in the future")
    piggy.owner = owner.key
    piggy.opens_at = opens_at


@instruction
def save(owner: Mut[Signer], piggy: Mut[Piggy], amount: u64) -> None:
    require(condition=piggy.owner == owner.key, message="not your piggy bank")
    transfer_lamports(source=owner, target=piggy, amount=amount)


@instruction
def smash(owner: Mut[Signer], piggy: Mut[Piggy]) -> None:
    """Pays out everything, and the rent."""
    require(condition=piggy.owner == owner.key, message="not your piggy bank")
    require(condition=now() >= piggy.opens_at, message="too early")
    close_account(account=piggy, target=owner)
```

`now()` is the time in seconds since 1970, as `time.time()` in Python.
`close_account` deletes the account and sends all it holds to the owner. In
a test, you do not have to wait:

```python
import pytest

from suncoil.client import LocalChain, TransactionFailed, sol

NEW_YEAR = 1_798_761_600


def test_wait_for_the_date(chain: LocalChain) -> None:
    program = chain.load("piggy.py")
    alice = chain.wallet(sol(10))
    chain.set_time(NEW_YEAR - 3600)
    program.create(owner=alice, opens_at=NEW_YEAR)
    program.save(owner=alice, amount=sol(3))

    with pytest.raises(expected_exception=TransactionFailed, match="too early"):
        program.smash(owner=alice)
    chain.advance(seconds=3600)
    program.smash(owner=alice)
    assert chain.balance(alice) == sol(10)  # with the rent
```

## 8. Put it on devnet

Devnet is a public Solana chain for trying things out. Its SOL is free and
worth nothing. Create a wallet if you have none, and get some SOL for it:

```bash
solana-keygen new
solana airdrop 2 --url devnet
```

If the airdrop is refused because of its limits, use the
[faucet](https://faucet.solana.com). Then:

```bash
uv run suncoil deploy
```

This prints the address of your program. The same command upgrades it later.
Back up `keys/piggy-keypair.json`, and keep it secret. Now use the program
from a script, `try_piggy.py`:

```python
import time

from suncoil.client import Cluster, Keypair, sol

cluster = Cluster(url="devnet", payer=Keypair.load())
piggy = cluster.load("piggy.py")
me = cluster.payer

piggy.create(owner=me, opens_at=int(time.time()) + 60)
piggy.save(owner=me, amount=sol(0.1))
print(piggy.Piggy.get(owner=me))
```

```bash
uv run python try_piggy.py
```

It is the same client as in the tests. For a website, `uv run suncoil client`
writes a TypeScript client.

## 9. What next

- The [cookbook](COOKBOOK.md): short solutions for common tasks.
- The [examples](../examples/README.md): complete programs with tests, from
  a counter to exchanges, NFT markets and a token launcher.
- The [guide](GUIDE.md): everything the language can do.
- The [reference](REFERENCE.md): every function, and every error with its
  cause.

Before a program holds real money, have it reviewed by somebody who has done
that before.
