"""Suncoil: write Solana programs in typed Python.

This module is what Suncoil programs import. The compiler reads program
source and never runs it, so most definitions here exist for editors and type
checkers (mypy, pyright). Functions that need the chain raise ``OnChainOnly``
when called in plain Python; to run a program, test it with
``suncoil.client.LocalChain``.

For type checkers the integer types are aliases of ``int``: mypy and pyright
accept normal arithmetic, and the Suncoil compiler enforces the stricter
rules (no mixing of integer types, overflow checks).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any, Callable, NoReturn, Sequence, TypeVar, Union, dataclass_transform, overload

from .address import Address

__all__ = [
    # values
    "Address", "Exactly", "Max", "i8", "i16", "i32", "i64", "i128", "u8", "u16", "u32", "u64", "u128",
    # definitions
    "account", "event", "instruction", "rust", "struct",
    # accounts
    "AnyAccount", "At", "Init", "InitIfNeeded", "Mint", "Mut", "Payer", "Program", "Seed", "Signer", "TokenAccount",
    "Transaction", "TransactionInstruction", "Wallet",
    # checks, logs and time
    "current_epoch", "current_slot", "emit", "now", "require",
    # lamports and accounts
    "address_of", "close_account", "create_account", "data_size", "find_address", "is_signer", "is_writable", "lamports_of",
    "minimum_balance", "owner_of", "program_id", "read", "resize", "transfer_lamports", "write",
    # tokens
    "approve_tokens", "burn_tokens", "close_token_account", "create_mint", "create_token_account", "freeze_tokens",
    "mint_tokens", "revoke_tokens", "set_freeze_authority", "set_mint_authority", "thaw_tokens", "transfer_tokens",
    # calls to other programs
    "discriminator", "invoke", "raw", "readonly", "returned_value",
    # arithmetic and hashes
    "keccak256", "mul_div", "mul_div_up", "sha256", "wrapping_add", "wrapping_mul", "wrapping_sub",
    # errors in plain Python
    "OnChainOnly", "RequireError",
]

T = TypeVar("T")
F = TypeVar("F", bound=Callable[..., Any])


# ---- Values ----------------------------------------------------------------

if TYPE_CHECKING:
    u8 = int
    u16 = int
    u32 = int
    u64 = int
    u128 = int
    i8 = int
    i16 = int
    i32 = int
    i64 = int
    i128 = int
else:

    class _Int(int):
        _BITS = 0
        _SIGNED = False

        def __new__(cls, value: int = 0) -> "_Int":
            lo = -(1 << (cls._BITS - 1)) if cls._SIGNED else 0
            hi = (1 << (cls._BITS - 1)) - 1 if cls._SIGNED else (1 << cls._BITS) - 1
            if not lo <= int(value) <= hi:
                raise OverflowError(f"{value} does not fit in {cls.__name__}")
            return super().__new__(cls, value)

    def _int_type(name: str, bits: int, signed: bool) -> type:
        return type(name, (_Int,), {"_BITS": bits, "_SIGNED": signed})

    u8 = _int_type("u8", 8, False)
    u16 = _int_type("u16", 16, False)
    u32 = _int_type("u32", 32, False)
    u64 = _int_type("u64", 64, False)
    u128 = _int_type("u128", 128, False)
    i8 = _int_type("i8", 8, True)
    i16 = _int_type("i16", 16, True)
    i32 = _int_type("i32", 32, True)
    i64 = _int_type("i64", 64, True)
    i128 = _int_type("i128", 128, True)


@dataclass(frozen=True)
class Max:
    """The most a text, bytes or list value can hold:
    ``Annotated[str, Max(32)]`` (bytes of UTF-8), ``Annotated[list[u64], Max(10)]``."""

    size: int


@dataclass(frozen=True)
class Exactly:
    """The size of a bytes or list value that never changes:
    ``Annotated[bytes, Exactly(32)]``, ``Annotated[list[u64], Exactly(4)]``."""

    size: int


# ---- Definitions -----------------------------------------------------------


def account(cls: type[T]) -> type[T]:
    """Mark a class as the data layout of an account owned by this program.

    A class may define ``seeds(self) -> tuple[Seed, ...]``; every account of
    the class then lives at the program-derived address (PDA) of those seeds
    (ADR 0003). Other methods are ordinary functions on the account."""
    return cls


@dataclass_transform(kw_only_default=False)
def struct(cls: type[T]) -> type[T]:
    """Mark a class as a group of values, usable as a field, argument or
    list item: ``Option(name="yes", votes=0)``."""
    return dataclass(cls)


@dataclass_transform(kw_only_default=False)
def event(cls: type[T]) -> type[T]:
    """Mark a class as an event, logged with ``emit(...)``."""
    return dataclass(cls)


@overload
def instruction(function: F, /) -> F: ...
@overload
def instruction(*, discriminator: bytes) -> Callable[[F], F]: ...
def instruction(function: F | None = None, /, *, discriminator: bytes = b"") -> F | Callable[[F], F]:
    """Mark a function as an instruction (an entry point of the program).

    ``@instruction(discriminator=b"\\x01")`` sets the bytes that select the
    instruction, for programs that must follow an existing interface."""
    return function if function is not None else lambda decorated: decorated


def rust(file: str) -> Callable[[F], F]:
    """The function of the same name in a Rust file next to the program:
    ``@rust("math.rs")``. Its Python body is ``raise NotImplementedError``."""
    return lambda function: function


# ---- Accounts --------------------------------------------------------------


class AnyAccount:
    """Any account, without checks. The program must check what it needs."""

    key: Address


class Wallet(AnyAccount):
    """An account without data, such as a user's wallet."""


class Signer(Wallet):
    """An account that must have signed the transaction."""


class Payer(Signer):
    """A signer that pays for the accounts an instruction creates (``Init``).
    It is writable: its lamports pay the rent."""


class Program(AnyAccount):
    """Another program, to call with ``invoke``. Fix its address with
    ``Annotated[Program, At(address)]``."""


class TokenAccount(AnyAccount):
    """A token account of SPL Token or Token-2022."""

    mint: Address
    owner: Address
    amount: u64
    delegate: Address | None
    delegated_amount: u64
    is_frozen: bool


class Mint(AnyAccount):
    """A mint of SPL Token or Token-2022."""

    supply: u64
    decimals: u8
    mint_authority: Address | None
    freeze_authority: Address | None


class TransactionInstruction:
    """One of ``transaction.instructions``. ``read(instruction, offset, type)``
    and ``data_size(instruction)`` give its data."""

    program: Address
    accounts: Sequence[Address]

    def calls(self, instruction: Callable[..., object], /, **accounts: Address) -> bool:
        """True if it calls ``instruction`` of this program, with these
        accounts: ``last.calls(repay, pool=address_of(pool))``."""
        _on_chain_only()

    def verifies(self, signer: Address, /, *message: object) -> bool:
        """True if it is a call of Solana's Ed25519 program that checks a
        signature of ``signer`` under ``message``: values, encoded as for
        ``sha256``. Clients create it with ``signature_check``. Put something
        into the message that makes it valid only once, and only here."""
        _on_chain_only()


class Transaction(AnyAccount):
    """The running transaction, to look at its other instructions, for example
    ``transaction.instructions[-1]``. Clients pass this account on their own.

    It has the instructions that the transaction lists, not the ones that
    programs call. ``current_index`` is the place of the running one; if a
    program calls this one, it is the place of that program's instruction."""

    instructions: Sequence[TransactionInstruction]
    current_index: u64


@dataclass(frozen=True)
class At:
    """The only address an account may have:
    ``token_program: Annotated[Program, At(TOKEN_PROGRAM)]``."""

    address: Address


Seed = Union[str, bytes, int]
"""One element of the seeds of an address: a string or bytes literal, a
typed integer such as ``u8(1)``, or a field of the account (``Address`` is
``bytes``; integer and bool fields are ``int``)."""


class _Marker:
    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return f"suncoil.{self.name}"


# Account wrappers. For type checkers ``Mut[Counter]`` is just ``Counter``.
Mut = Annotated[T, _Marker("Mut")]
"""A writable account: ``counter: Mut[Counter]``."""

Init = Annotated[T, _Marker("Init")]
"""An account created by this instruction: ``counter: Init[Counter]``."""

InitIfNeeded = Annotated[T, _Marker("InitIfNeeded")]
"""An account created by this instruction unless it exists already:
``stats: InitIfNeeded[Stats]``. The class needs ``seeds()``. A new account
starts with zeros and empty values; set its seed fields every time."""


# ---- What programs can do --------------------------------------------------


class RequireError(Exception):
    """Raised by ``require`` in plain Python."""


class OnChainOnly(Exception):
    """This function only works inside a compiled program."""


def _on_chain_only() -> NoReturn:
    raise OnChainOnly("this function only works inside a compiled program; "
                      "to run a program, use suncoil.client.LocalChain")


def require(condition: bool, message: str) -> None:
    """Abort the transaction with ``message`` if ``condition`` is false.
    ``raise ValueError("message")`` aborts it in any case."""
    if not condition:
        raise RequireError(message)


def emit(event: object) -> None:
    """Log an ``@event``, for clients to read: ``emit(Deposited(amount=5))``."""
    _on_chain_only()


def now() -> i64:
    """The time as Unix seconds, as the validators see it."""
    _on_chain_only()


def current_slot() -> u64:
    """The number of the current slot; a slot takes about 0.4 seconds."""
    _on_chain_only()


def current_epoch() -> u64:
    """The number of the current epoch; an epoch takes about two days."""
    _on_chain_only()


def program_id() -> Address:
    """The address of this program."""
    _on_chain_only()


# ---- Lamports and accounts ----


def address_of(account: object) -> Address:
    """The address of an account of this program (others have ``.key``)."""
    _on_chain_only()


def lamports_of(account: object) -> u64:
    """The balance of an account."""
    _on_chain_only()


def data_size(account: object) -> u64:
    """The size of an account's data in bytes."""
    _on_chain_only()


def owner_of(account: object) -> Address:
    """The program that owns an account."""
    _on_chain_only()


def is_signer(account: object) -> bool:
    """True if the account signed the transaction."""
    _on_chain_only()


def is_writable(account: object) -> bool:
    """True if the transaction allows changes to the account."""
    _on_chain_only()


def minimum_balance(size: u64) -> u64:
    """The lamports an account with ``size`` bytes of data must hold."""
    _on_chain_only()


def transfer_lamports(source: object, target: object, amount: u64, *, seeds: tuple[Seed, ...] = ()) -> None:
    """Move lamports from a signer, from an account of this program (which
    keeps its rent), or from a PDA without data, given by its ``seeds``."""
    _on_chain_only()


def close_account(account: object, target: object) -> None:
    """Delete an account of this program and send its lamports to ``target``."""
    _on_chain_only()


def find_address(*seeds: Seed, program: Address | None = None) -> Address:
    """The program-derived address (PDA) of ``seeds``, for this program or
    another ``program``. Where a wallet keeps tokens of a mint:
    ``find_address(owner, TOKEN_PROGRAM, mint, program=ASSOCIATED_TOKEN_PROGRAM)``."""
    _on_chain_only()


@overload
def read(account: AnyAccount | TransactionInstruction, offset: u64, type: type[T]) -> T: ...
@overload  # for `Annotated[...]`, which type checkers do not see as a class
def read(account: AnyAccount | TransactionInstruction, offset: u64, type: object) -> Any: ...
def read(account: AnyAccount | TransactionInstruction, offset: u64, type: object) -> Any:
    """Decode a value from an account's data: ``read(price_feed, 8, u64)``, or
    from the data of an instruction in ``transaction.instructions``."""
    _on_chain_only()


def write(account: AnyAccount, offset: u64, value: object) -> None:
    """Encode a value into an account's data, or several ones after another:
    ``write(account, 0, (u32(1), raw(b"abc")))``."""
    _on_chain_only()


def create_account(payer: Signer, account: AnyAccount, size: u64, *, seeds: tuple[Seed, ...] = ()) -> None:
    """Create an account of this program with ``size`` zero bytes, for
    ``write`` and ``read``: with its ``seeds`` a PDA, else ``account`` signs. For
    an ``@account`` class use ``Init[...]``, which also checks it later."""
    _on_chain_only()


def resize(account: AnyAccount, size: u64) -> None:
    """Change the size of an account's data. The account needs enough
    lamports for the new size: see ``minimum_balance``."""
    _on_chain_only()


# ---- Tokens ----


def transfer_tokens(source: AnyAccount, target: AnyAccount, authority: object, amount: u64, *,
                    mint: Mint | None = None, seeds: tuple[Seed, ...] = ()) -> None:
    """Move tokens. ``authority`` owns ``source``: a signer, an account of
    this program, or a PDA given by its ``seeds``. Token-2022 mints with
    transfer fees also need ``mint``."""
    _on_chain_only()


def mint_tokens(mint: AnyAccount, target: AnyAccount, authority: object, amount: u64, *,
                seeds: tuple[Seed, ...] = ()) -> None:
    """Create new tokens."""
    _on_chain_only()


def burn_tokens(source: TokenAccount, mint: AnyAccount, authority: object, amount: u64, *,
                seeds: tuple[Seed, ...] = ()) -> None:
    """Destroy tokens."""
    _on_chain_only()


def create_token_account(payer: Signer, account: AnyAccount, owner: object, mint: AnyAccount) -> None:
    """Create the associated token account of ``owner``, if it is missing."""
    _on_chain_only()


def close_token_account(account: TokenAccount, target: object, authority: object, *,
                        seeds: tuple[Seed, ...] = ()) -> None:
    """Delete an empty token account and send its lamports to ``target``."""
    _on_chain_only()


def create_mint(payer: Signer, mint: AnyAccount, authority: Address, decimals: u8, *,
                freeze_authority: Address | None = None, name: str = "", symbol: str = "", uri: str = "",
                seeds: tuple[Seed, ...] = ()) -> None:
    """Create a mint at the address of ``mint``: a signer (new keypair) or a
    PDA given by its ``seeds``. ``authority`` may create tokens,
    ``freeze_authority`` may freeze accounts.

    With a ``name`` it is a Token-2022 mint that wallets show with this name,
    symbol and ``uri``, a link to a JSON file with the picture. ``authority``
    may change them."""
    _on_chain_only()


def set_mint_authority(mint: AnyAccount, authority: object, new_authority: Address | None, *,
                       seeds: tuple[Seed, ...] = ()) -> None:
    """Change who may create tokens. With None, nobody ever can again."""
    _on_chain_only()


def set_freeze_authority(mint: AnyAccount, authority: object, new_authority: Address | None, *,
                         seeds: tuple[Seed, ...] = ()) -> None:
    """Change who may freeze token accounts. With None, nobody ever can again."""
    _on_chain_only()


def freeze_tokens(account: AnyAccount, mint: AnyAccount, authority: object, *, seeds: tuple[Seed, ...] = ()) -> None:
    """Freeze a token account: nothing leaves or enters it. ``authority`` is
    the mint's freeze authority."""
    _on_chain_only()


def thaw_tokens(account: AnyAccount, mint: AnyAccount, authority: object, *, seeds: tuple[Seed, ...] = ()) -> None:
    """Undo ``freeze_tokens``."""
    _on_chain_only()


def approve_tokens(source: TokenAccount, delegate: object, authority: object, amount: u64, *,
                   seeds: tuple[Seed, ...] = ()) -> None:
    """Let ``delegate`` move up to ``amount`` tokens out of ``source``. An
    account has one delegate at a time."""
    _on_chain_only()


def revoke_tokens(source: TokenAccount, authority: object, *, seeds: tuple[Seed, ...] = ()) -> None:
    """Take back what ``approve_tokens`` allowed. The one who was allowed can
    also give it up."""
    _on_chain_only()


# ---- Calls to other programs ----


def invoke(program: Program, accounts: Sequence[object], data: object, *, authority: object = None,
           seeds: tuple[Seed, ...] = ()) -> None:
    """Call any program. ``accounts`` are passed with the rights they have
    here; ``data`` is a tuple of values, encoded one after another. The
    program signs for ``authority``: an account of its own, or a PDA given
    by its ``seeds``."""
    _on_chain_only()


def readonly(account: T) -> T:
    """In ``invoke``: pass an account without the right to change it."""
    _on_chain_only()


def raw(value: T) -> T:
    """In ``invoke`` and ``write``: text or bytes without their length in front."""
    _on_chain_only()


def discriminator(name: str) -> bytes:
    """The first 8 bytes of the SHA-256 of ``name``, which select an
    instruction of an Anchor program: ``discriminator("global:swap")``."""
    import hashlib

    return hashlib.sha256(name.encode()).digest()[:8]


@overload
def returned_value(program: Program, type: type[T]) -> T: ...
@overload  # for `Annotated[...]`
def returned_value(program: Program, type: object) -> Any: ...
def returned_value(program: Program, type: object) -> Any:
    """What ``program`` returned from the last call."""
    _on_chain_only()


# ---- Arithmetic and hashes ----


def mul_div(a: int, b: int, divisor: int) -> int:
    """``a * b // divisor`` for unsigned integers, where ``a * b`` may be
    larger than the type. Only the result must fit."""
    return a * b // divisor


def mul_div_up(a: int, b: int, divisor: int) -> int:
    """Like ``mul_div``, but rounded up. Round against the user: up for what
    they pay, down for what they get."""
    return -(-a * b // divisor)


def wrapping_add(a: int, b: int) -> int:
    """``a + b`` that wraps around instead of failing on overflow."""
    _on_chain_only()


def wrapping_sub(a: int, b: int) -> int:
    """``a - b`` that wraps around instead of failing on overflow."""
    _on_chain_only()


def wrapping_mul(a: int, b: int) -> int:
    """``a * b`` that wraps around instead of failing on overflow."""
    _on_chain_only()


def sha256(*values: object) -> bytes:
    """The SHA-256 of the values, one after another (text and bytes without
    their length)."""
    _on_chain_only()


def keccak256(*values: object) -> bytes:
    """The Keccak-256 of the values, as used by Ethereum."""
    _on_chain_only()
