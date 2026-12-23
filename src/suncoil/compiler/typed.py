"""What the front end knows about a checked expression."""

from __future__ import annotations

from dataclasses import dataclass

from . import ir
from .diagnostics import Span
from .types import (
    U8, AddressType, ArrayType, DictType, IntType, ListType, OptionType, SetType, StructType, TextType, TupleType, ValueType,
)


@dataclass
class Literal:
    """An integer literal (or literal-only expression) not yet given a type."""

    value: int
    span: Span


Typed = ir.Expr | Literal


def is_mutable(t: ValueType) -> bool:
    """True if Python can change a value of the type in place."""
    match t:
        case ListType() | ArrayType():
            return not t.is_bytes
        case OptionType():
            return is_mutable(t.item)
        case TupleType():
            return any(is_mutable(item) for _, item in t.fields)
    return isinstance(t, (StructType, DictType, SetType))


def is_hashable(t: ValueType) -> bool:
    """True if Python accepts the value as a key of a dict."""
    match t:
        case OptionType():
            return is_hashable(t.item)
        case TupleType():
            return all(is_hashable(item) for _, item in t.fields)
    return not is_mutable(t)


def without_none(t: ValueType | None) -> ValueType | None:
    """``T`` for ``T | None``: mypy accepts an operation of ``T`` only where
    the program has checked that the value is not None."""
    return t.item if isinstance(t, OptionType) else t


def has_order(value_type: ValueType) -> bool:
    """True if ``<`` works: numbers, and everything made of bytes, which is
    ordered like in Python, by the first byte that differs."""
    if isinstance(value_type, (ListType, ArrayType)):
        return value_type.item == U8
    if isinstance(value_type, TupleType):
        return all(has_order(item) for _, item in value_type.fields)
    return isinstance(value_type, (IntType, AddressType, TextType))


def is_temporary(name: str) -> bool:
    """True for a variable that ``idioms`` added. No Python name starts with
    a digit."""
    return name[:1].isdigit()


def shown_name(name: str) -> str:
    """The name of a variable in a message."""
    return name.partition("_")[2] if is_temporary(name) else name
