"""Value types of the Suncoil language.

``size`` is the largest Borsh encoding of a type; accounts are created with
room for it.
"""

from __future__ import annotations

from dataclasses import dataclass, field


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
class EnumType:
    """A user's ``Enum`` class: one byte, the index of the variant.
    ``numbers`` are the values of the variants, if they do not count up
    from 0."""

    name: str
    variants: tuple[str, ...]
    numbers: tuple[int, ...] = ()
    size: int = 1

    @property
    def values(self) -> tuple[int, ...]:
        """``value`` of each variant."""
        return self.numbers or tuple(range(len(self.variants)))

    @property
    def value_type(self) -> IntType:
        """The type of ``value``: the first one that has room for all."""
        return next((t for t in (U8, U64, I64) if all(t.fits(value) for value in self.values)), I64)

    def __str__(self) -> str:
        return self.name


@dataclass(frozen=True)
class TextType:
    """``Annotated[str, Max(n)]``: UTF-8 text of at most ``max`` bytes."""

    max: int

    @property
    def size(self) -> int:
        return 4 + self.max

    def __str__(self) -> str:
        return f"str (at most {self.max} bytes)"


@dataclass(frozen=True)
class ListType:
    """``Annotated[list[T], Max(n)]``, or ``Annotated[bytes, Max(n)]`` with
    ``u8`` items."""

    item: ValueType
    max: int
    is_bytes: bool = field(default=False, compare=False)  # written as `bytes`, which has no `append`

    @property
    def size(self) -> int:
        return 4 + self.max * self.item.size

    def __str__(self) -> str:
        return f"{'bytes' if self.is_bytes else f'list[{self.item}]'} (at most {self.max})"


@dataclass(frozen=True)
class ArrayType:
    """``Annotated[list[T], Exactly(n)]``, or ``Annotated[bytes, Exactly(n)]``
    with ``u8`` items: always ``count`` items, stored without a length."""

    item: ValueType
    count: int
    is_bytes: bool = field(default=False, compare=False)

    @property
    def size(self) -> int:
        return self.count * self.item.size

    def __str__(self) -> str:
        return f"{'bytes' if self.is_bytes else f'list[{self.item}]'} (exactly {self.count})"


@dataclass(frozen=True)
class DictType:
    """``Annotated[dict[K, V], Max(n)]``"""

    key: ValueType
    value: ValueType
    max: int

    @property
    def size(self) -> int:
        return 4 + self.max * (self.key.size + self.value.size)

    def __str__(self) -> str:
        return f"dict[{self.key}, {self.value}] (at most {self.max})"


@dataclass(frozen=True)
class SetType:
    """``Annotated[set[T], Max(n)]``"""

    item: ValueType
    max: int

    @property
    def size(self) -> int:
        return 4 + self.max * self.item.size

    def __str__(self) -> str:
        return f"set[{self.item}] (at most {self.max})"


@dataclass(frozen=True)
class OptionType:
    """``T | None``."""

    item: ValueType

    @property
    def size(self) -> int:
        return 1 + self.item.size

    def __str__(self) -> str:
        return f"{self.item} | None"


@dataclass(frozen=True)
class StructType:
    """A ``@struct`` class: named values, stored one after another."""

    name: str
    fields: tuple[tuple[str, ValueType], ...]

    @property
    def size(self) -> int:
        return sum(t.size for _, t in self.fields)

    def field(self, name: str) -> ValueType | None:
        return next((t for n, t in self.fields if n == name), None)

    def __str__(self) -> str:
        return self.name


@dataclass(frozen=True)
class TupleType(StructType):
    """``tuple[A, B]``, which a function returns: fields ``item_0``, ..."""

    def __str__(self) -> str:
        return f"tuple[{', '.join(str(t) for _, t in self.fields)}]"


ValueType = (
    IntType | BoolType | AddressType | EnumType | TextType | ListType | ArrayType | DictType | SetType | OptionType | StructType
)

INT_TYPES: dict[str, IntType] = {
    name: IntType(name=name, bits=bits, signed=name.startswith("i"))
    for name, bits in [
        ("u8", 8), ("u16", 16), ("u32", 32), ("u64", 64), ("u128", 128),
        ("i8", 8), ("i16", 16), ("i32", 32), ("i64", 64), ("i128", 128),
    ]
}
U8 = INT_TYPES["u8"]
U64 = INT_TYPES["u64"]
I64 = INT_TYPES["i64"]
BOOL = BoolType()
ADDRESS = AddressType()
HASH = ArrayType(item=U8, count=32, is_bytes=True)


def memory_layout(t: ValueType) -> tuple[int, int]:
    """(size, alignment) of a value in the memory of a running program, at
    most: Rust may find a smaller layout."""
    match t:
        case IntType():
            return t.size, t.size
        case TextType():
            return _padded([(t.max, 1), (4, 4)])
        case ListType():
            size, align = memory_layout(t.item)
            return _padded([(size * t.max, align), (4, 4)])
        case SetType():
            size, align = memory_layout(t.item)
            return _padded([(size * t.max, align), (4, 4)])
        case DictType():
            size, align = _padded([memory_layout(t.key), memory_layout(t.value)])
            return _padded([(size * t.max, align), (4, 4)])
        case ArrayType():
            size, align = memory_layout(t.item)
            return size * t.count, align
        case OptionType():
            return _padded([memory_layout(t.item), (1, 1)])
        case StructType():
            return _padded([memory_layout(f) for _, f in t.fields])
        case BoolType() | AddressType() | EnumType():
            return t.size, 1


def _padded(parts: list[tuple[int, int]]) -> tuple[int, int]:
    """Parts in one value, whose size is a multiple of its alignment. Rust
    orders them so that no space is lost between them."""
    align = max((a for _, a in parts), default=1)
    size = sum(s for s, _ in parts)
    return (size + align - 1) // align * align, align


def parts_of(t: ValueType) -> list[ValueType]:
    """The types of the values in a value."""
    match t:
        case DictType():
            return [t.key, t.value]
        case ListType() | ArrayType() | SetType() | OptionType():
            return [t.item]
        case StructType():
            return [field_type for _, field_type in t.fields]
    return []


def has_fixed_size(t: ValueType) -> bool:
    """True if every value of the type has the same encoded length."""
    match t:
        case TextType() | ListType() | DictType() | SetType() | OptionType():
            return False
        case ArrayType():
            return has_fixed_size(t.item)
        case StructType():
            return all(has_fixed_size(f) for _, f in t.fields)
        case _:
            return True
