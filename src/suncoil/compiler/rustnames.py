"""Rust spelling of names, types and constants."""

from __future__ import annotations

import re

from .types import (
    AddressType, ArrayType, BoolType, DictType, EnumType, IntType, ListType, OptionType, SetType, StructType, TextType, ValueType,
)

RUST_KEYWORDS = frozenset("""
    as async await break const continue crate dyn else enum extern false fn for gen if impl in let loop
    match mod move mut pub ref return self Self static struct super trait true type unsafe use where
    while abstract become box do final macro override priv try typeof unsized virtual yield
""".split())
# Cannot be raw identifiers (`r#self` is invalid).
NOT_RAW = frozenset({"self", "Self", "super", "crate", "_"})
# Would shadow types and values used in generated code.
TAKEN = frozenset({
    "u8", "u16", "u32", "u64", "u128", "i8", "i16", "i32", "i64", "i128",
    "bool", "usize", "isize", "char", "str", "f32", "f64",
    "Option", "Some", "None", "Result", "Ok", "Err", "Address", "Copy", "Clone", "PartialEq", "Sized", "FnOnce",
    "DISCRIMINATOR", "SIZE", "ZERO",
    # modules of the generated crate, and traits whose methods it uses
    "rt", "types", "native", "events", "suncoil_rt", "core",
    "AsRef", "AsMut", "Into", "From", "TryInto", "TryFrom", "Iterator", "IntoIterator", "ExactSizeIterator",
    "DoubleEndedIterator", "Extend", "Default", "Eq", "Ord", "PartialOrd", "Fn", "FnMut", "Drop", "Send", "Sync",
})
RESERVED_CRATES = frozenset({"core", "std", "alloc", "test", "proc_macro", "suncoil_rt", "pinocchio"})


def crate_name(program: str) -> str:
    """A Cargo package name for a program (also the ``.so`` file stem)."""
    name = re.sub(pattern=r"[^a-z0-9_]", repl="_", string=program.lower())
    if not name or not name[0].isalpha():
        name = "program_" + name
    if name in RESERVED_CRATES or name in RUST_KEYWORDS:
        name += "_program"
    return name


def ident(name: str) -> str:
    """A Rust identifier for a Python name used as a field or type name.
    Different names give different identifiers: `Option` → `Option_`, and
    `Option_` → `Option__`."""
    base = name.rstrip("_")
    if base in NOT_RAW or base in TAKEN or not base:
        return name + "_"
    return native_ident(name)


def native_ident(name: str) -> str:
    """The name of a function in the program's own Rust files."""
    return "r#" + name if name in RUST_KEYWORDS else name


def rust_type(t: ValueType) -> str:
    match t:
        case IntType():
            return t.name
        case BoolType():
            return "bool"
        case AddressType():
            return "Address"
        case EnumType() | StructType():
            return f"types::{ident(t.name)}"
        case TextType():
            return f"rt::Text<{t.max}>"
        case ListType():
            return f"rt::List<{rust_type(t.item)}, {t.max}>"
        case DictType():
            return f"rt::Dict<{rust_type(t.key)}, {rust_type(t.value)}, {t.max}>"
        case SetType():
            return f"rt::Set<{rust_type(t.item)}, {t.max}>"
        case ArrayType():
            return f"[{rust_type(t.item)}; {t.count}]"
        case OptionType():
            return f"Option<{rust_type(t.item)}>"


def byte_array(b: bytes) -> str:
    return "[" + ", ".join(str(x) for x in b) + "]"


def byte_string(b: bytes) -> str:
    """A Rust byte string literal."""
    text = "".join(chr(c) if 0x20 <= c < 0x7F and chr(c) not in '"\\' else f"\\x{c:02x}" for c in b)
    return f'b"{text}"'


def string(text: str) -> str:
    """A Rust string literal."""
    out = ""
    for c in text:
        if c in '"\\':
            out += "\\" + c
        elif c.isprintable():
            out += c
        else:
            out += f"\\u{{{ord(c):x}}}"
    return f'"{out}"'


def integer(value: int, t: IntType) -> str:
    if t.signed and value == t.min:
        return f"{t.name}::MIN"
    if value < 0:
        return f"(-{-value}{t.name})"
    return f"{value}{t.name}"


def comment(text: str) -> str:
    """Text that is safe on one comment line. Rust rejects characters that
    change the direction of the text."""
    return "".join(c if c.isprintable() else "?" for c in " ".join(text.split()))
