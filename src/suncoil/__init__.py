"""Suncoil: write Solana programs in typed Python.

This module is what Suncoil programs import. The compiler reads program
source and never imports it, so these definitions exist for editors and type
checkers (mypy, pyright) and, later, for running programs as plain Python.

For type checkers the integer types are aliases of ``int``: mypy and pyright
accept normal arithmetic, and the Suncoil compiler enforces the stricter
rules (no mixing of integer types, overflow checks).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Callable, TypeVar, Union

__all__ = [
    "Address",
    "Init",
    "Mut",
    "Payer",
    "Seed",
    "Signer",
    "account",
    "i8",
    "i16",
    "i32",
    "i64",
    "i128",
    "instruction",
    "require",
    "u8",
    "u16",
    "u32",
    "u64",
    "u128",
]

T = TypeVar("T")
F = TypeVar("F", bound=Callable[..., None])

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


class Address(bytes):
    """A 32-byte Solana address (public key)."""


class Signer:
    """An account that must have signed the transaction."""

    key: Address


class Payer(Signer):
    """A signer that pays for the accounts an instruction creates (``Init``).
    It is writable: its lamports pay the rent."""


Seed = Union[str, bytes, int]
"""One element of an account's ``seeds()``: a string or bytes literal, a
typed integer constant such as ``u8(1)``, or a field of the account
(``Address`` is ``bytes``; integer and bool fields are ``int``)."""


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


def account(cls: type[T]) -> type[T]:
    """Mark a class as the data layout of an account owned by this program.

    A class may define ``seeds(self) -> tuple[Seed, ...]``; every account of
    the class then lives at the program-derived address (PDA) of those seeds
    (ADR 0003)."""
    return cls


def instruction(fn: F) -> F:
    """Mark a function as an instruction (an entry point of the program)."""
    return fn


def require(condition: bool, message: str) -> None:
    """Abort the transaction with ``message`` if ``condition`` is false."""
    if not condition:
        raise RequireError(message)


class RequireError(Exception):
    """Raised by ``require`` when running a program as plain Python."""
