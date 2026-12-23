# Cookbook

Short programs for common tasks. All of them compile as they are; copy what
you need. New here? Start with the [tutorial](TUTORIAL.md).

- [Settings that only an admin changes](#settings-that-only-an-admin-changes)
- [Hand over ownership safely](#hand-over-ownership-safely)
- [One account per user](#one-account-per-user)
- [A list in an account](#a-list-in-an-account)
- [Split a payment](#split-a-payment)
- [Percentages](#percentages)
- [Once a day](#once-a-day)
- [Keep a secret until later](#keep-a-secret-until-later)
- [Only holders of a token](#only-holders-of-a-token)
- [Create a token](#create-a-token)
- [An NFT](#an-nft)
- [A badge that cannot be sold](#a-badge-that-cannot-be-sold)
- [Tokens held by a program](#tokens-held-by-a-program)
- [Prices and rounding](#prices-and-rounding)
- [Errors](#errors)
- [Any number of accounts](#any-number-of-accounts)
- [Change many accounts](#change-many-accounts)
- [Call another Anchor or Suncoil program](#call-another-anchor-or-suncoil-program)
- [Read data of another program](#read-data-of-another-program)
- [Accept a signed message](#accept-a-signed-message)
- [No calls from other programs](#no-calls-from-other-programs)
- [Pause a program](#pause-a-program)
- [Add a field later](#add-a-field-later)
- [Use Rust](#use-rust)

## Settings that only an admin changes

With constant seeds there is one such account for the whole program. The
first caller becomes the admin, so call `set_up` right after deploying, or fix
who may do it with `At(...)` as here.

```python
from typing import Annotated

from suncoil import Address, At, Init, Mut, Payer, Seed, Signer, account, instruction, require, u16

DEPLOYER: Address = Address("7wzPJoUZCdZbCNkgxFrvfHJuzL8pRGFCMGiqEsnjJAJT")  # put your own here


@account
class Settings:
    admin: Address
    fee: u16

    def seeds(self) -> tuple[Seed, ...]:
        return ("settings",)


@instruction
def set_up(admin: Annotated[Payer, At(DEPLOYER)], settings: Init[Settings]) -> None:
    settings.admin = admin.key


@instruction
def set_fee(admin: Signer, settings: Mut[Settings], fee: u16) -> None:
    require(condition=settings.admin == admin.key, message="only the admin can do this")
    require(condition=fee <= 1000, message="at most 10 %")
    settings.fee = fee
```

## Hand over ownership safely

In two steps, so that a mistyped address does not lock everybody out.

```python
from suncoil import Address, Init, Mut, Payer, Signer, account, instruction, require


@account
class Shop:
    owner: Address
    next_owner: Address | None


@instruction
def open(owner: Payer, shop: Init[Shop]) -> None:
    shop.owner = owner.key


@instruction
def offer_to(owner: Signer, shop: Mut[Shop], next_owner: Address) -> None:
    require(condition=shop.owner == owner.key, message="not your shop")
    shop.next_owner = next_owner


@instruction
def take_over(next_owner: Signer, shop: Mut[Shop]) -> None:
    require(condition=shop.next_owner == next_owner.key, message="the shop was not offered to you")
    shop.owner = next_owner.key
    shop.next_owner = None
```

## One account per user

This is what a `dict` is in other programs: the seeds are the key.
`InitIfNeeded` creates the account when it is used for the first time.

```python
from suncoil import Address, InitIfNeeded, Payer, Seed, account, instruction, u64


@account
class Score:
    player: Address
    points: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("score", self.player)


@instruction
def play(player: Payer, score: InitIfNeeded[Score]) -> None:
    score.player = player.key
    score.points += 10
```

`program.Score.get(player=alice)` reads one of them, and `program.Score.all()`
all.

## A list in an account

```python
from typing import Annotated

from suncoil import Address, Init, Max, Mut, Payer, Signer, account, instruction, require, u64


@account
class Team:
    captain: Address
    members: Annotated[list[Address], Max(20)]


@instruction
def found(captain: Payer, team: Init[Team]) -> None:
    team.captain = captain.key


@instruction
def add(captain: Signer, team: Mut[Team], member: Address) -> None:
    require(condition=team.captain == captain.key, message="not your team")
    require(condition=member not in team.members, message="already in the team")
    team.members.append(member)


@instruction
def remove(captain: Signer, team: Mut[Team], position: u64) -> None:
    """The last member takes the free place."""
    require(condition=team.captain == captain.key, message="not your team")
    team.members[position] = team.members[len(team.members) - 1]
    team.members.pop()
```

With `dict[Address, u64]` the team can also store a number for each member:
`team.shares[member] = 5`. For more than some tens of entries, use
[one account per entry](#one-account-per-user).

## Split a payment

```python
from suncoil import Mut, Signer, Wallet, instruction, transfer_lamports, u64


@instruction
def pay(buyer: Mut[Signer], seller: Mut[Wallet], artist: Mut[Wallet], price: u64) -> None:
    for_artist = price // 20  # 5 %
    transfer_lamports(source=buyer, target=artist, amount=for_artist)
    transfer_lamports(source=buyer, target=seller, amount=price - for_artist)
```

Compute the last part as the rest, so that nothing is lost when rounding. In
a real shop, also check who `seller` and `artist` are: the buyer
chooses the accounts.

## Percentages

There are no floating-point numbers. Use hundredths of a percent ("basis
points"), multiply first, and use `u128` in between.

```python
from suncoil import instruction, u16, u64, u128


def share(amount: u64, basis_points: u16) -> u64:
    """``basis_points`` of 10,000: 250 is 2.5 %."""
    return u64(u128(amount) * u128(basis_points) // 10_000)


@instruction
def fee(amount: u64) -> u64:
    return share(amount=amount, basis_points=250)
```

## Once a day

```python
from suncoil import Address, InitIfNeeded, Payer, Seed, account, i64, instruction, now, require, u64

DAY: i64 = 86_400


@account
class Reward:
    user: Address
    last: i64
    points: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("reward", self.user)


@instruction
def claim(user: Payer, reward: InitIfNeeded[Reward]) -> None:
    require(condition=now() >= reward.last + DAY, message="come back tomorrow")
    reward.user = user.key
    reward.last = now()
    reward.points += 1
```

## Keep a secret until later

Everything on the chain is public. To play rock, paper, scissors, store a hash
first, and the move when both players have chosen. The random `salt` keeps
others from trying all moves.

```python
from typing import Annotated

from suncoil import (
    Address, Exactly, Init, Mut, Payer, Signer, account, instruction, require, sha256, u8,
)


@account
class Move:
    player: Address
    hidden: Annotated[bytes, Exactly(32)]
    shown: u8 | None


@instruction
def choose(player: Payer, move: Init[Move], hidden: Annotated[bytes, Exactly(32)]) -> None:
    move.player = player.key
    move.hidden = hidden


@instruction
def show(player: Signer, move: Mut[Move], choice: u8, salt: Annotated[bytes, Exactly(32)]) -> None:
    require(condition=move.player == player.key, message="not your move")
    require(condition=sha256(player.key, choice, salt) == move.hidden, message="this is not what you chose")
    move.shown = choice
```

In Python: `hashlib.sha256(player.address + bytes([choice]) + salt).digest()`.

**Random numbers:** the time or the last block are not random, because
others can influence or predict them. Use a scheme like this one, or an
oracle made for it. For many players, see [lottery.py](../examples/lottery.py).

## Only holders of a token

```python
from typing import Annotated

from suncoil import Address, Signer, TokenAccount, instruction, require

MEMBER_TOKEN: Address = Address("So11111111111111111111111111111111111111112")  # put your own here


@instruction
def enter(visitor: Signer, membership: TokenAccount) -> None:
    require(condition=membership.owner == visitor.key, message="not your token account")
    require(condition=membership.mint == MEMBER_TOKEN, message="the wrong token")
    require(condition=membership.amount > 0, message="members only")
    print("welcome")
```

All three checks are necessary.

## Create a token

The program itself is the mint authority: only `reward` creates tokens.

```python
from suncoil import (
    Address, AnyAccount, Init, Mint, Mut, Payer, Seed, Signer, account, address_of, create_mint, create_token_account,
    instruction, mint_tokens, require,
)


@account
class Bakery:
    owner: Address
    cookie: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("bakery",)


@instruction
def open(owner: Payer, bakery: Init[Bakery], cookie: Mut[Signer]) -> None:
    """``cookie`` is a new keypair: the address of the token."""
    create_mint(payer=owner, mint=cookie, authority=address_of(bakery), decimals=6)
    bakery.owner = owner.key
    bakery.cookie = cookie.key


@instruction
def reward(owner: Payer, bakery: Bakery, cookie: Mut[Mint], guest: AnyAccount, tokens: Mut[AnyAccount]) -> None:
    require(condition=bakery.owner == owner.key, message="only the baker gives cookies")
    require(condition=bakery.cookie == cookie.key, message="not our cookies")
    create_token_account(payer=owner, account=tokens, owner=guest, mint=cookie)
    mint_tokens(mint=cookie, target=tokens, authority=bakery, amount=1_000_000)  # one cookie, with 6 decimals
```

## An NFT

A token without decimals, of which exactly one exists. Wallets show the name,
and the picture that the JSON file at `uri` names.

```python
from typing import Annotated

from suncoil import (
    AnyAccount, Max, Mut, Payer, Signer, create_mint, create_token_account, instruction, mint_tokens,
    set_mint_authority,
)


@instruction
def create_nft(owner: Payer, nft: Mut[Signer], tokens: Mut[AnyAccount], name: Annotated[str, Max(32)],
               uri: Annotated[str, Max(200)]) -> None:
    """``nft`` is a new keypair."""
    create_mint(payer=owner, mint=nft, authority=owner.key, decimals=0, name=name, symbol="NFT", uri=uri)
    create_token_account(payer=owner, account=tokens, owner=owner, mint=nft)
    mint_tokens(mint=nft, target=tokens, authority=owner, amount=1)
    set_mint_authority(mint=nft, authority=owner, new_authority=None)  # nobody can create a second one
```

See also [nft_collection.py](../examples/nft_collection.py),
[nft_market.py](../examples/nft_market.py) and
[nft_auction.py](../examples/nft_auction.py).

## A badge that cannot be sold

The program can freeze tokens, and does so at once. The badge stays in the
wallet that got it.

```python
from suncoil import (
    Address, AnyAccount, Init, Mut, Payer, Seed, Signer, Wallet, account, address_of, create_mint,
    create_token_account, freeze_tokens, instruction, mint_tokens, require, set_mint_authority,
)


@account
class School:
    teacher: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("school", self.teacher)


@instruction
def open_school(teacher: Payer, school: Init[School]) -> None:
    school.teacher = teacher.key


@instruction
def award(teacher: Payer, school: School, student: Wallet, badge: Mut[Signer], tokens: Mut[AnyAccount]) -> None:
    """``badge`` is a new keypair."""
    require(condition=school.teacher == teacher.key, message="only the teacher")
    create_mint(payer=teacher, mint=badge, authority=address_of(school), decimals=0,
                freeze_authority=address_of(school), name="Passed", symbol="PASS",
                uri="https://example.com/passed.json")
    create_token_account(payer=teacher, account=tokens, owner=student, mint=badge)
    mint_tokens(mint=badge, target=tokens, authority=school, amount=1)
    set_mint_authority(mint=badge, authority=school, new_authority=None)
    freeze_tokens(account=tokens, mint=badge, authority=school)
```

## Tokens held by a program

A token account can belong to an account of your program. The program then
signs for it by itself. `tokens` is found with
`token_address(safe_address, mint)` in the client.

```python
from suncoil import (
    Address, AnyAccount, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of, create_token_account,
    instruction, require, transfer_tokens, u64,
)


@account
class Safe:
    owner: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("safe", self.owner)


@instruction
def open(owner: Payer, safe: Init[Safe], mint: Mint, tokens: Mut[AnyAccount]) -> None:
    safe.owner = owner.key
    create_token_account(payer=owner, account=tokens, owner=safe, mint=mint)


@instruction
def withdraw(owner: Signer, safe: Safe, tokens: Mut[TokenAccount], target: Mut[TokenAccount], amount: u64) -> None:
    require(condition=safe.owner == owner.key, message="not your safe")
    require(condition=tokens.owner == address_of(safe), message="wrong account")
    transfer_tokens(source=tokens, target=target, authority=safe, amount=amount)
```

## Prices and rounding

Round against whoever calls: up what they pay, down what they get. Otherwise
somebody repeats a tiny trade until your vault is empty. `mul_div` keeps the
product exact, even if it is too large for the type.

```python
from suncoil import Init, Payer, account, instruction, mul_div, mul_div_up, u64

ONE: u64 = 1_000_000_000  # prices have nine decimals


@account
class Shop:
    price: u64  # lamports for one token, times ONE

    def to_pay(self, tokens: u64) -> u64:
        return mul_div_up(a=tokens, b=self.price, divisor=ONE)

    def to_get_back(self, tokens: u64) -> u64:
        return mul_div(a=tokens, b=self.price, divisor=ONE)


@instruction
def open_shop(owner: Payer, shop: Init[Shop], price: u64) -> None:
    shop.price = price
```

## Errors

`raise` and `require` do the same. Either way the transaction stops, and all
that it did is undone.

```python
from suncoil import Mut, Signer, Wallet, instruction, require, transfer_lamports, u64


@instruction
def tip(guest: Mut[Signer], waiter: Mut[Wallet], amount: u64) -> None:
    require(condition=amount > 0, message="the tip is empty")
    if amount > 1_000_000_000:
        print(f"tip: {amount}")  # shown with the error
        raise ValueError("more than one SOL is surely a mistake")
    transfer_lamports(source=guest, target=waiter, amount=amount)
```

In a script, `TransactionFailed` has the parts of the error:

```python
from suncoil.client import Cluster, Keypair, RpcError, TransactionExpired, TransactionFailed

cluster = Cluster(url="devnet", payer=Keypair.load())
bar = cluster.load("bar.py")
try:
    bar.tip(guest=cluster.payer, waiter=Keypair(), amount=5_000_000_000)
except TransactionFailed as error:  # a program said no; nothing has changed
    print(error.message)  # more than one SOL is surely a mistake
    print(error.place, error.code, error.logs)
except TransactionExpired:  # it never ran: you can try again
    print("try again")
except RpcError as error:  # no connection, or no answer
    if error.signature is not None:
        print("it may have run, look it up first:", error.signature)
```

## Any number of accounts

```python
from suncoil import AnyAccount, Mut, Signer, instruction, require, transfer_lamports, u64


@instruction
def pay_all(payer: Mut[Signer], amount: u64, people: list[Mut[AnyAccount]]) -> None:
    require(condition=len(people) > 0, message="nobody to pay")
    for person in people:
        transfer_lamports(source=payer, target=person, amount=amount)
```

In the client: `program.pay_all(payer=alice, amount=5, people=[bob, carol])`.
A transaction has room for about 30 accounts; with a `LookupTable`, for more.

## Change many accounts

With a type, each account of the list is checked and saved by the loop.

```python
from suncoil import Address, Init, Mut, Payer, Seed, Signer, account, instruction, require, u64


@account
class Score:
    judge: Address
    player: Address
    points: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("score", self.judge, self.player)


@instruction
def join(judge: Payer, score: Init[Score], player: Address) -> None:
    score.judge = judge.key
    score.player = player


@instruction
def add_points(judge: Signer, scores: list[Mut[Score]], points: u64) -> None:
    for score in scores:
        require(condition=score.judge == judge.key, message="not your player")
        score.points += points
```

A test passes them as a list: `program.add_points(judge=judge, scores=[first, second], points=5)`.

## Call another Anchor or Suncoil program

The instruction is selected by `discriminator("global:<name>")`. Then come
its accounts and arguments, in the order of its declaration.

```python
from typing import Annotated

from suncoil import Address, AnyAccount, At, Mut, Program, Signer, discriminator, instruction, invoke, u64

COUNTER: Address = Address("7wzPJoUZCdZbCNkgxFrvfHJuzL8pRGFCMGiqEsnjJAJT")  # the program you call


@instruction
def add_ten(authority: Signer, counter: Mut[AnyAccount], program: Annotated[Program, At(COUNTER)]) -> None:
    amount: u64 = 10
    invoke(program=program, accounts=[authority, counter], data=(discriminator("global:increment"), amount))
```

Without `At(...)`, the caller could pass a program of their own.

## Read data of another program

`read(account, offset, type)`. Data of Anchor and Suncoil programs starts with
8 bytes that name the type; then the fields follow each other.

```python
from suncoil import Address, AnyAccount, discriminator, instruction, owner_of, read, require, u64

COUNTER: Address = Address("7wzPJoUZCdZbCNkgxFrvfHJuzL8pRGFCMGiqEsnjJAJT")  # the program that owns the data
COUNTER_TYPE: u64 = 0x197CFDBCF504B0FF


@instruction
def is_popular(counter: AnyAccount) -> bool:
    require(condition=owner_of(counter) == COUNTER, message="not data of the counter program")
    require(condition=read(account=counter, offset=0, type=u64) == COUNTER_TYPE, message="not a counter")
    count = read(account=counter, offset=8 + 32, type=u64)  # after the type and an Address
    return count > 100
```

`COUNTER_TYPE` comes from the name of the type:
`int.from_bytes(hashlib.sha256(b"account:Counter").digest()[:8], "little")`.

Always check the owner: anyone can create an account with any data.

## Accept a signed message

Somebody signs a message off the chain (a price, a voucher, a place on a
guest list), and anybody can bring it. Solana's Ed25519 program checks the
signature in the instruction before yours.

```python
from suncoil import (
    Address, Init, Mut, Payer, Seed, Signer, Transaction, account, address_of, instruction, require, transfer_lamports, u64,
)


@account
class Shop:
    owner: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("shop", self.owner)


@account
class Used:
    """Exists once a voucher is used, so nobody uses it twice."""

    shop: Address
    voucher: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("used", self.shop, self.voucher)


@instruction
def open_shop(owner: Payer, shop: Init[Shop]) -> None:
    shop.owner = owner.key


@instruction
def redeem(user: Payer, shop: Mut[Shop], used: Init[Used], transaction: Transaction, voucher: u64, amount: u64) -> None:
    used.shop = address_of(shop)
    used.voucher = voucher
    check = transaction.instructions[transaction.current_index - 1]
    signed = check.verifies(shop.owner, address_of(shop), user.key, voucher, amount)
    require(condition=signed, message="the owner did not sign this")
    transfer_lamports(source=shop, target=user, amount=amount)
```

The client signs the same values, one after another, and sends the check first:

```python
from suncoil.client import signature_check

numbers = voucher.to_bytes(length=8, byteorder="little") + amount.to_bytes(length=8, byteorder="little")
message = bytes(shop) + bytes(user.address) + numbers
check = signature_check(signer=owner.address, message=message, signature=owner.sign(message))
chain.send(check, program.redeem.instruction(user=user, shop=shop, voucher=voucher, amount=amount))
```

Say in the message where, for whom and how often it is valid. Without `shop`,
`user` and `voucher` in it, a voucher would work in other shops, for other
people, and again and again.

## No calls from other programs

```python
from suncoil import Signer, Transaction, instruction, program_id, require


@instruction
def draw(player: Signer, transaction: Transaction) -> None:
    current = transaction.instructions[transaction.current_index]
    require(condition=current.program == program_id(), message="call this directly")
```

A program that calls yours can undo everything if it does not like the result.
So can a later instruction; `require(len(transaction.instructions) == 1, ...)`
rules that out too.

## Pause a program

```python
from suncoil import Address, Init, Mut, Payer, Seed, Signer, account, instruction, require


@account
class Switch:
    admin: Address
    paused: bool

    def seeds(self) -> tuple[Seed, ...]:
        return ("switch",)

    def require_running(self) -> None:
        require(condition=not self.paused, message="paused for maintenance")


@instruction
def set_up(admin: Payer, switch: Init[Switch]) -> None:
    switch.admin = admin.key


@instruction
def set_paused(admin: Signer, switch: Mut[Switch], paused: bool) -> None:
    require(condition=switch.admin == admin.key, message="only the admin can do this")
    switch.paused = paused


@instruction
def work(switch: Switch) -> None:
    switch.require_running()
    print("working")
```

## Add a field later

The size of an account is fixed when it is created, so an `@account` class
must not change once accounts exist. The simplest way is a second account
next to the first, with the same seeds and another word:

```python
from suncoil import Address, InitIfNeeded, Payer, Seed, account, instruction, u64


@account
class Profile:  # exists already: do not change it
    user: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("profile", self.user)


@account
class ProfileExtra:
    user: Address
    level: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("profile-extra", self.user)


@instruction
def level_up(user: Payer, profile: Profile, extra: InitIfNeeded[ProfileExtra]) -> None:
    assert profile.user == user.key, "not your profile"
    extra.user = user.key
    extra.level += 1
```

If you expect changes, reserve room from the start:
`reserved: Annotated[bytes, Exactly(64)]`.

## Use Rust

For what the language does not have. Next to the program, in `math.rs`:

```rust
use suncoil_rt::ProgramError;

/// The integer square root.
pub fn square_root(value: u64) -> Result<u64, ProgramError> {
    Ok(value.isqrt())
}
```

```python
from suncoil import instruction, rust, u64


@rust("math.rs")
def square_root(value: u64) -> u64:
    raise NotImplementedError


@instruction
def root(value: u64) -> u64:
    return square_root(value)
```
