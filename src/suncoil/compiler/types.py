"""Value types of the Suncoil language."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class IntType:
    name: str
    bits: int
    signed: bool

    @property
    def min(self) -> int:
        return -(1 << (self.bits - 1)) if self.signed else 0

    @property
    def max(self) -> int:
        return (1 << (self.bits - 1)) - 1 if self.signed else (1 << self.bits) - 1

    @property
    def size(self) -> int:
        return self.bits // 8

    def fits(self, value: int) -> bool:
        return self.min <= value <= self.max

    def __str__(self) -> str:
        return self.name


@dataclass(frozen=True)
class BoolType:
    size: int = 1

    def __str__(self) -> str:
        return "bool"


@dataclass(frozen=True)
class AddressType:
    size: int = 32

    def __str__(self) -> str:
        return "Address"


@dataclass(frozen=True)
class IntLiteralType:
    """The type of an integer literal before it meets a concrete int type."""

    def __str__(self) -> str:
        return "integer literal"


ValueType = IntType | BoolType | AddressType
ExprType = ValueType | IntLiteralType

INT_TYPES: dict[str, IntType] = {
    name: IntType(name, bits, name.startswith("i"))
    for name, bits in [
        ("u8", 8), ("u16", 16), ("u32", 32), ("u64", 64), ("u128", 128),
        ("i8", 8), ("i16", 16), ("i32", 32), ("i64", 64), ("i128", 128),
    ]
}
BOOL = BoolType()
ADDRESS = AddressType()
INT_LITERAL = IntLiteralType()
