"""Random programs that move SOL and tokens, and a model of both in Python.

Like ``differential.py``, but the statements are transfers. The model follows
the rules of the System program, SPL Token and Suncoil: who may move what, and
when a transaction fails. Two parameters can be the same account."""

from __future__ import annotations

import ast
import random
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field, fields
from typing import Any

from differential import INTEGERS, Integer, Stopped, Writer, _mul_div, _mul_div_up, _struct, _Translate, fit

HEADER = '''
from typing import Annotated
from suncoil import Address, Init, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, Wallet, account, instruction
from suncoil import address_of, approve_tokens, burn_tokens, close_token_account, freeze_tokens, lamports_of, mint_tokens
from suncoil import mul_div, mul_div_up, require, revoke_tokens, set_freeze_authority, set_mint_authority
from suncoil import thaw_tokens, transfer_lamports, transfer_tokens
from suncoil import u8, u16, u64, u128

@account
class Safe:
    number: u8
    count: u64
    paid: u64
    history: Annotated[list[u64], Max(4)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("safe", self.number)

    def note(self, amount: u64) -> u64:
        self.paid += amount
        return self.paid

    def pay(self, target: Mut[Wallet], amount: u64) -> None:
        self.paid += amount
        transfer_lamports(self, target, amount)

@instruction
def create(payer: Payer, safe: Init[Safe], number: u8) -> None:
    safe.number = number

@instruction
def take_over(minter: Signer, mint: Mut[Mint], safe: Safe) -> None:
    set_freeze_authority(mint, minter, address_of(safe))
    set_mint_authority(mint, minter, address_of(safe))

def refill(tokens: Mut[TokenAccount], mint: Mut[Mint], safe: Safe) -> None:
    if tokens.is_frozen:
        thaw_tokens(tokens, mint, safe)
    if tokens.amount < 100:
        mint_tokens(mint, tokens, safe, 500)

@instruction
def refresh(user: Mut[Signer], safe: Mut[Safe], other: Mut[Safe], mint: Mut[Mint], mine: Mut[TokenAccount],
            theirs: Mut[TokenAccount], held: Mut[TokenAccount], kept: Mut[TokenAccount]) -> u64:
    safe.history.clear()
    other.history.clear()
    safe.count = 1000
    refill(mine, mint, safe)
    refill(theirs, mint, safe)
    refill(held, mint, safe)
    refill(kept, mint, safe)
    transfer_lamports(user, safe, 1000)
    transfer_lamports(user, other, 1000)
    return 0

def move(source: Mut[TokenAccount], target: Mut[TokenAccount], safe: Safe, amount: u64) -> u64:
    before = target.amount
    transfer_tokens(source, target, safe, amount)
    return target.amount - before

def pay_in(user: Mut[Signer], safe: Mut[Safe], amount: u64) -> None:
    transfer_lamports(user, safe, amount)
    safe.count += amount
'''
PARAMETERS = ("user: Mut[Signer], friend: Mut[Wallet], safe: Mut[Safe], other: Mut[Safe], mint: Mut[Mint], "
              "mine: Mut[TokenAccount], theirs: Mut[TokenAccount], held: Mut[TokenAccount], kept: Mut[TokenAccount], x: u64, y: u64")
SAFES = ["safe", "safe", "other"]
TOKENS = ["mine", "theirs", "held", "kept"]
OWN_TOKENS = ["mine", "held", "kept"]
OWNERS = {"mine": "user", "held": "safe", "kept": "other", "theirs": "user"}
RENT_OF_NOTHING = 890_880


class MoneyWriter(Writer):
    """Writes functions of transfers. Conditions, loops and variables are
    those of ``Writer``."""

    def program(self, functions: int) -> str:
        return HEADER + "\n".join(self.function(i) for i in range(functions))

    def function(self, number: int) -> str:
        self.scopes, self.lines, self.names = [{"x": "u64", "y": "u64"}], [], 0
        self.block(count=self.rng.randrange(start=2, stop=7), depth=1)
        head = f"\n@instruction\ndef run_{number}({PARAMETERS}) -> u64:\n"
        return head + "\n".join(self.lines) + f"\n    return {self.number(t='u64', depth=1)}\n"

    def statement(self, depth: int) -> None:
        choices: list[Callable[[int], None]] = [
            self.move_tokens, self.move_tokens, self.move_tokens, self.move_lamports, self.move_lamports,
            self.change_supply, self.change_rights, self.define, self.assign,
        ]
        if depth < 3:
            choices += [self.write_if, self.write_for]
        self.rng.choice(choices)(depth)

    def amount(self) -> str:
        """Mostly small, so that most transfers work."""
        kind = self.rng.random()
        if kind < 0.6:
            return str(self.rng.choice([0, 1, 2, 5, 10, 25]))
        return (f"({self.atom('u64')} % {self.rng.choice([7, 50, 90])})" if kind < 0.95
                else self.number(t="u64", depth=1))

    def owner(self, tokens: str) -> str:
        return OWNERS[tokens] if self.rng.random() < 0.95 else self.rng.choice(["user", "safe", "other"])

    def move_tokens(self, depth: int) -> None:
        source, target, amount = self.rng.choice([*OWN_TOKENS, *OWN_TOKENS, "theirs"]), self.rng.choice(TOKENS), self.amount()
        if self.rng.random() < 0.2:
            source, safe = self.rng.choice([("held", "safe"), ("kept", "other"), ("held", "safe"), ("mine", "safe")])
            self.emit(depth=depth, line=f"safe.count += move({source}, {target}, {safe}, {amount})")
            return
        mint = ", mint=mint" if self.rng.random() < 0.3 else ""
        self.emit(depth=depth, line=f"transfer_tokens({source}, {target}, {self.owner(source)}, {amount}{mint})")

    def move_lamports(self, depth: int) -> None:
        source = self.rng.choice(["user", "user", "safe", "other"])
        target = self.rng.choice([name for name in ("user", "friend", "safe", "other") if name != source or name == "user"])
        amount, action = self.amount(), self.rng.random()
        if action < 0.15:
            self.emit(depth=depth,
                      line=f"{self.rng.choice(SAFES)}.pay({self.rng.choice(['user', 'friend'])}, {amount})")
        elif action < 0.3:
            self.emit(depth=depth, line=f"pay_in(user, {self.rng.choice(SAFES)}, {amount})")
        else:
            self.emit(depth=depth, line=f"transfer_lamports({source}, {target}, {amount})")

    def change_supply(self, depth: int) -> None:
        tokens = self.rng.choice([*OWN_TOKENS, *OWN_TOKENS, "theirs"])
        self.emit(depth=depth, line=self.rng.choice([
            f"mint_tokens(mint, {tokens}, safe, {self.amount()})",
            f"burn_tokens({tokens}, mint, {self.owner(tokens)}, {self.amount()})",
        ]))

    def change_rights(self, depth: int) -> None:
        tokens = self.rng.choice([*OWN_TOKENS, *OWN_TOKENS, "theirs"])
        if self.rng.random() < 0.15:
            # Close: everything has to leave the account before.
            self.emit(depth=depth,
                      line=f"transfer_tokens({tokens}, {self.rng.choice(TOKENS)}, {OWNERS[tokens]}, {tokens}.amount)")
            self.emit(
                depth=depth,
                line=f"close_token_account({tokens}, {self.rng.choice(['user', 'friend', 'safe'])}, "
                     f"{self.owner(tokens)})")
            return
        if self.rng.random() < 0.3:
            # Use the rights of a delegate.
            delegate, first, second = self.rng.choice(["user", "safe", "other"]), self.amount(), self.amount()
            self.emit(depth=depth, line=f"approve_tokens({tokens}, {delegate}, {OWNERS[tokens]}, {first})")
            self.emit(
                depth=depth,
                line=f"transfer_tokens({tokens}, {self.rng.choice(TOKENS)}, {delegate}, "
                     f"{self.rng.choice([first, second])})")
            return
        delegate = self.rng.choice(["user", "friend", "safe", "other"])
        self.emit(depth=depth, line=self.rng.choice([
            f"approve_tokens({tokens}, {delegate}, {OWNERS[tokens]}, {self.amount()})",
            f"approve_tokens({tokens}, {delegate}, {OWNERS[tokens]}, {self.amount()})",
            f"revoke_tokens({tokens}, {OWNERS[tokens]})", f"freeze_tokens({tokens}, mint, safe)",
            f"thaw_tokens({tokens}, mint, safe)",
        ]))

    def define(self, depth: int) -> None:
        value = self.number(t="u64", depth=1)
        self.emit(depth=depth, line=f"{self.new_name('?')}: u64 = {value}")
        self.scopes[-1][f"v{self.names}"] = "u64"

    def assign(self, depth: int) -> None:
        safe = self.rng.choice(SAFES)
        self.emit(depth=depth, line=self.rng.choice([
            f"{safe}.count = {self.number(t='u64', depth=1)}", f"{safe}.count += {self.amount()}",
            f"{safe}.note({self.amount()})",
            f"{safe}.history.append({self.number(t='u64', depth=0)})",
            f'require({self.condition(1)}, "random")',
        ]))

    def leave(self, depth: int) -> None:
        self.emit(
            depth=depth,
            line=self.rng.choice([f"return {self.number(t='u64', depth=0)}", "break" if self.loops else "return 0"]))

    def write_for(self, depth: int) -> None:
        self.scopes.append({})
        self.emit(depth=depth, line=f"for {self.new_name('u64')} in range({self.rng.randrange(start=1, stop=4)}):")
        self.body_of_loop(depth)
        self.scopes.pop()

    def atom(self, t: str) -> str:
        assert t == "u64"
        return self.rng.choice([
            *self.variables("u64"), "x", f"{self.rng.choice(TOKENS)}.amount", f"{self.rng.choice(TOKENS)}.amount",
            f"{self.rng.choice(TOKENS)}.delegated_amount", "mint.supply", "safe.count", "other.paid", "len(safe.history)",
            f"lamports_of({self.rng.choice(['user', 'friend', 'safe', 'other', *TOKENS])})", f"u64({self.rng.choice([1, 3, 1000])})",
        ])

    def number(self, t: str, depth: int) -> str:
        if depth == 0:
            return self.atom(t)
        left, right = self.atom(t), self.atom(t)
        return self.rng.choice([
            left, left, f"({left} {self.rng.choice(['+', '-', '*', '//', '%'])} {self.right_side(t=t, depth=0)})",
            f"min({left}, {right})", f"{self.rng.choice(['mul_div', 'mul_div_up'])}({left}, {right}, {self.atom(t)})",
        ])

    def condition(self, depth: int) -> str:
        tokens = self.rng.choice(TOKENS)
        choices = [
            f"({self.atom('u64')} {self.rng.choice(['<', '<=', '>', '>=', '==', '!='])} "
            f"{self.right_side(t='u64', depth=0)})",
            f"{tokens}.is_frozen", f"({tokens}.delegate is None)", f"({tokens}.delegate == address_of(safe))",
            f"({tokens}.owner == user.key)", "(user.key == friend.key)", "(mint.mint_authority == address_of(safe))",
            f"({tokens}.key == {self.rng.choice(TOKENS)}.key)",
        ]
        if depth > 0:
            choices += [f"({self.condition(0)} {self.rng.choice(['and', 'or'])} {self.condition(0)})",
                        f"(not {self.condition(0)})"] * 2
        return self.rng.choice(choices)


# ---- The model ------------------------------------------------------------


@dataclass
class Holder:
    """Any account. ``rent`` is what it must keep."""

    key: str
    lamports: int
    rent: int = RENT_OF_NOTHING


@dataclass
class Tokens(Holder):
    owner: str = ""
    amount: int = 0
    delegate: str | None = None
    delegated_amount: int = 0
    is_frozen: bool = False
    is_closed: bool = False


@dataclass
class Coin(Holder):
    supply: int = 0
    mint_authority: str = "safe"


@dataclass
class Vault(Holder):
    """A ``Safe``, with its fields in ``data``."""

    data: Any = field(default=None, repr=False)


class Typed:
    """How the program sees an account: numbers are ``u64``."""

    def __init__(self, holder: Holder) -> None:
        self.__dict__["holder"] = holder

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        holder = self.__dict__["holder"]
        if isinstance(holder, Vault):
            found = getattr(type(holder.data), name, None)
            return (lambda *values: found(self, *values)) if callable(found) else getattr(holder.data, name)
        stop_if(isinstance(holder, Tokens) and holder.is_closed and name != "key")
        value = getattr(holder, name)
        return INTEGERS["u64"](value) if type(value) is int else value

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self.__dict__["holder"].data, name, value)


def stop_if(is_wrong: bool) -> None:
    if is_wrong:
        raise Stopped("the transaction fails")


def holder_of(account: Any) -> Any:
    return account.__dict__["holder"]


def transfer_lamports(source: Any, target: Any, amount: int) -> None:
    giver, taker, n = holder_of(source), holder_of(target), int(INTEGERS["u64"](amount))
    keeps = giver.rent if isinstance(giver, Vault) else 0
    stop_if(giver.lamports < n + keeps)
    giver.lamports -= n
    taker.lamports += n


def use_rights(tokens: Tokens, authority: str, amount: int, is_same: bool = False) -> None:
    """The owner may do anything; a delegate only so much. The delegate is
    asked first, even if it is the owner."""
    stop_if(tokens.is_closed or tokens.is_frozen or tokens.amount < amount)
    if tokens.delegate != authority:
        stop_if(tokens.owner != authority)
        return
    stop_if(tokens.delegated_amount < amount)
    if not is_same:
        tokens.delegated_amount -= amount
        if tokens.delegated_amount == 0:
            tokens.delegate = None


def needs_no_call(tokens: Tokens, authority: str, amount: int) -> bool:
    """Suncoil does not call the token program for 0 tokens, so it does not
    matter if an account is frozen. A delegate who has nothing left is
    different: the token program removes it."""
    if amount != 0 or tokens.is_closed:
        return False
    if tokens.delegate == authority:
        return tokens.delegated_amount > 0
    return tokens.owner == authority


def transfer_tokens(source: Any, target: Any, authority: Any, amount: int, mint: Any = None) -> None:
    giver, taker, n = holder_of(source), holder_of(target), int(INTEGERS["u64"](amount))
    if not taker.is_closed and needs_no_call(tokens=giver, authority=holder_of(authority).key, amount=n):
        return
    stop_if(taker.is_closed or taker.is_frozen)
    use_rights(tokens=giver, authority=holder_of(authority).key, amount=n, is_same=giver is taker)
    giver.amount -= n
    taker.amount += n


def mint_tokens(mint: Any, target: Any, authority: Any, amount: int) -> None:
    coin, taker, n = holder_of(mint), holder_of(target), int(INTEGERS["u64"](amount))
    stop_if(taker.is_closed or taker.is_frozen or coin.mint_authority != holder_of(authority).key or coin.supply + n >= 2**64)
    coin.supply += n
    taker.amount += n


def burn_tokens(source: Any, mint: Any, authority: Any, amount: int) -> None:
    giver, n = holder_of(source), int(INTEGERS["u64"](amount))
    if needs_no_call(tokens=giver, authority=holder_of(authority).key, amount=n):
        return
    use_rights(tokens=giver, authority=holder_of(authority).key, amount=n)
    giver.amount -= n
    holder_of(mint).supply -= n


def approve_tokens(source: Any, delegate: Any, authority: Any, amount: int) -> None:
    tokens = holder_of(source)
    stop_if(tokens.is_closed or tokens.is_frozen or tokens.owner != holder_of(authority).key)
    tokens.delegate, tokens.delegated_amount = holder_of(delegate).key, int(INTEGERS["u64"](amount))


def revoke_tokens(source: Any, authority: Any) -> None:
    """A delegate can give up its own right."""
    tokens = holder_of(source)
    stop_if(tokens.is_closed or tokens.is_frozen or holder_of(authority).key not in (tokens.owner, tokens.delegate))
    tokens.delegate, tokens.delegated_amount = None, 0


def set_frozen(account: Any, authority: Any, frozen: bool) -> None:
    tokens = holder_of(account)
    stop_if(tokens.is_closed or tokens.is_frozen == frozen or holder_of(authority).key != "safe")
    tokens.is_frozen = frozen


def close_token_account(account: Any, target: Any, authority: Any) -> None:
    tokens = holder_of(account)
    stop_if(tokens.is_closed or tokens.amount != 0 or tokens.owner != holder_of(authority).key)
    holder_of(target).lamports += tokens.lamports
    tokens.lamports, tokens.is_closed = 0, True


def require(condition: bool, message: str) -> None:
    stop_if(not condition)


class MoneyModel:
    """The program as Python, with all its accounts."""

    def __init__(self, source: str, holders: dict[str, Holder]) -> None:
        tree = ast.fix_missing_locations(_Translate().visit(ast.parse(source)))
        tree.body = [node for node in tree.body if not isinstance(node, ast.ImportFrom)]
        self.holders = holders
        self.names: dict[str, Any] = {
            **INTEGERS, "fit": fit, "account": _struct, "instruction": lambda function: function,
            "mul_div": _mul_div, "mul_div_up": _mul_div_up, "len": lambda value: INTEGERS["u64"](len(value)),
            "range": lambda stop: [INTEGERS["u64"](i) for i in range(stop)],
            "address_of": lambda account: holder_of(account).key,
            "lamports_of": lambda account: INTEGERS["u64"](holder_of(account).lamports),
            "transfer_lamports": transfer_lamports, "transfer_tokens": transfer_tokens, "mint_tokens": mint_tokens,
            "burn_tokens": burn_tokens, "close_token_account": close_token_account, "require": require,
            "approve_tokens": approve_tokens, "revoke_tokens": revoke_tokens,
            "freeze_tokens": lambda account, mint,
            authority: set_frozen(account=account, authority=authority, frozen=True),
            "thaw_tokens": lambda account, mint,
            authority: set_frozen(account=account, authority=authority, frozen=False),
        }
        exec(compile(source=tree, filename="program", mode="exec", dont_inherit=True),
             self.names)  # noqa: S102 - our own text
        for number, name in enumerate(("safe", "other")):
            vault = holders[name]
            assert isinstance(vault, Vault)
            vault.data = self.names["Safe"](number, 0, 0, [])

    def run(self, name: str, accounts: dict[str, str], **values: int) -> int | None:
        """The result, or None if the transaction fails; then nothing changes.
        ``accounts`` has the account that each parameter gets."""
        before = deepcopy(self.holders)
        given = {parameter: Typed(self.holders[account]) for parameter, account in accounts.items()}
        try:
            result = self.names[name](**given, **{value: INTEGERS["u64"](number) for value, number in values.items()})
            for old, new in zip(before.values(), self.holders.values()):
                # Accounts may be empty, or keep their rent.
                stop_if(new.lamports != old.lamports and 0 < new.lamports < new.rent)
            return int(INTEGERS["u64"](result))
        except (Stopped, IndexError, ZeroDivisionError, ValueError):
            self.holders.clear()
            self.holders.update(before)
            return None

    def state(self) -> dict[str, dict[str, Any]]:
        """Everything about every account, to compare."""
        found = {}
        for name, holder in self.holders.items():
            values = {f.name: getattr(holder, f.name) for f in fields(holder) if f.name not in ("key", "rent", "data")}
            if isinstance(holder, Vault):
                data = holder.data
                values.update(count=int(data.count), paid=int(data.paid), history=[int(n) for n in data.history])
            found[name] = values
        return found


__all__ = ["Coin", "Holder", "Integer", "MoneyModel", "MoneyWriter", "Tokens", "Vault"]
