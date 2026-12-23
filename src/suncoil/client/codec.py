"""Borsh encoding of values, described by the types of an IDL."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Any

from ..address import Address
from .keys import to_address

IdlType = Any  # "u64", {"vec": ...}, {"defined": {"name": ...}}: see ``compiler.idl``

_ALIASES = {"publicKey": "pubkey"}


class Record(dict[str, Any]):
    """Values with names: ``vault["balance"]`` or ``vault.balance``. A field
    called like a method of dict, such as ``items``, hides the method."""

    def __getattribute__(self, name: str) -> Any:
        if not name.startswith("__") and name in self:
            return self[name]
        return super().__getattribute__(name)

    def __reduce__(self) -> tuple[type[Record], tuple[dict[str, Any]]]:
        """For copies, which would call ``items()`` otherwise."""
        return Record, (dict(self),)

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(f"no field `{name}`; there are: {', '.join(self)}") from None

    def __repr__(self) -> str:
        return f"Record({', '.join(f'{name}={value!r}' for name, value in dict.items(self))})"


class Codec:
    """Encodes and decodes values of an IDL's types."""

    def __init__(self, types: Sequence[Mapping[str, Any]]) -> None:
        self.types = {t["name"]: t["type"] for t in types}
        self.enums: dict[str, type[Enum]] = {}
        for name, definition in self.types.items():
            if definition["kind"] == "enum" and not any(v.get("fields") for v in definition["variants"]):
                variants = [(v["name"], i) for i, v in enumerate(definition["variants"])]
                self.enums[name] = Enum(name, variants)  # type: ignore[assignment]  # creates a class

    # ---- encoding ----

    def encode(self, t: IdlType, value: Any, what: str = "value") -> bytes:
        """``what`` names the value in error messages."""
        if isinstance(t, str):
            return self._encode_simple(_ALIASES.get(t, t), value, what)
        (kind, inner), = t.items()
        if kind == "option":
            return b"\0" if value is None else b"\1" + self.encode(inner, value, what)
        if kind == "vec":
            items = [self.encode(inner, v, f"{what}[{i}]") for i, v in enumerate(value)]
            return _length(len(items)) + b"".join(items)
        if kind == "dict":
            _expect(isinstance(value, Mapping), what, "a dict", value)
            pairs = [self.encode(inner[0], k, f"a key of {what}") + self.encode(inner[1], v, f"{what}[{k!r}]")
                     for k, v in value.items()]
            return _length(len(pairs)) + b"".join(pairs)
        if kind == "set":
            _expect(isinstance(value, (set, frozenset, list, tuple)), what, "a set", value)
            members = sorted({self.encode(inner, v, f"an item of {what}") for v in value})
            return _length(len(members)) + b"".join(members)
        if kind == "array":
            item, count = inner
            if len(value) != count:
                raise ValueError(f"{what} needs exactly {count} items, not {len(value)}")
            return b"".join(self.encode(item, v, f"{what}[{i}]") for i, v in enumerate(value))
        if kind == "defined":
            return self._encode_defined(_defined_name(inner), value, what)
        raise ValueError(f"unknown type {t}")

    def _encode_simple(self, t: str, value: Any, what: str) -> bytes:
        if t == "bool":
            _expect(isinstance(value, bool), what, "True or False", value)
            return bytes([value])
        if t == "string":
            _expect(isinstance(value, str), what, "text", value)
            content = value.encode()
            return _length(len(content)) + bytes(content)
        if t == "bytes":
            _expect(isinstance(value, (bytes, bytearray, list)), what, "bytes", value)
            return _length(len(value)) + bytes(value)
        if t == "pubkey":
            return to_address(value, what)
        bits, signed = _integer(t)
        _expect(isinstance(value, int) and not isinstance(value, bool), what, f"a number ({t})", value)
        try:
            return int(value).to_bytes(bits // 8, "little", signed=signed)
        except OverflowError:
            raise ValueError(f"{what}: {value} does not fit in {t}") from None

    def _encode_defined(self, name: str, value: Any, what: str) -> bytes:
        definition = self.types[name]
        if definition["kind"] == "struct":
            values: Mapping[str, Any] = value if isinstance(value, Mapping) else vars(value)
            fields = definition.get("fields", [])
            unknown = set(values) - {f["name"] for f in fields}
            missing = [f["name"] for f in fields if f["name"] not in values]
            if unknown or missing:
                raise ValueError(f"{what} ({name}): " + (f"unknown field {', '.join(sorted(unknown))}" if unknown
                                                         else f"missing field {', '.join(missing)}"))
            return b"".join(self.encode(f["type"], values[f["name"]], f"{what}.{f['name']}") for f in fields)
        variant_name, content = _variant(value)
        names = [v["name"] for v in definition["variants"]]
        if variant_name not in names:
            raise ValueError(f"{what}: {name} has no variant {variant_name!r}; there are: {', '.join(names)}")
        index = names.index(variant_name)
        encoded = bytes([index])
        for i, f in enumerate(definition["variants"][index].get("fields") or []):
            named = isinstance(f, dict) and "name" in f
            encoded += self.encode(f["type"] if named else f, content[f["name"] if named else i], what)
        return encoded

    # ---- decoding ----

    def decode(self, t: IdlType, data: bytes, offset: int = 0) -> tuple[Any, int]:
        """The value at ``offset``, and the offset after it."""
        if isinstance(t, str):
            return self._decode_simple(_ALIASES.get(t, t), data, offset)
        (kind, inner), = t.items()
        if kind == "option":
            return self.decode(inner, data, offset + 1) if data[offset] else (None, offset + 1)
        if kind == "dict":
            count, offset = _integer_at(data, offset, 4, False)
            entries: dict[Any, Any] = {}
            for _ in range(count):
                key, offset = self.decode(inner[0], data, offset)
                entries[key], offset = self.decode(inner[1], data, offset)
            return entries, offset
        if kind == "set":
            count, offset = _integer_at(data, offset, 4, False)
            members: set[Any] = set()
            for _ in range(count):
                member, offset = self.decode(inner, data, offset)
                members.add(member)
            return members, offset
        if kind in ("vec", "array"):
            item, count = inner if kind == "array" else (inner, 0)
            if kind == "vec":
                count, offset = _integer_at(data, offset, 4, False)
            items = []
            for _ in range(count):
                value, offset = self.decode(item, data, offset)
                items.append(value)
            return (bytes(items) if item == "u8" else items), offset
        if kind == "defined":
            return self._decode_defined(_defined_name(inner), data, offset)
        raise ValueError(f"unknown type {t}")

    def _decode_simple(self, t: str, data: bytes, offset: int) -> tuple[Any, int]:
        if t == "bool":
            return bool(data[offset]), offset + 1
        if t == "pubkey":
            return Address(data[offset:offset + 32]), offset + 32
        if t in ("string", "bytes"):
            length, offset = _integer_at(data, offset, 4, False)
            content = data[offset:offset + length]
            return (content.decode() if t == "string" else content), offset + length
        bits, signed = _integer(t)
        return _integer_at(data, offset, bits // 8, signed)

    def _decode_defined(self, name: str, data: bytes, offset: int) -> tuple[Any, int]:
        definition = self.types[name]
        if definition["kind"] == "struct":
            return self._decode_fields(definition.get("fields") or [], data, offset)
        index = data[offset]
        if name in self.enums:
            return self.enums[name](index), offset + 1
        variant = definition["variants"][index]
        content, offset = self._decode_fields(variant.get("fields") or [], data, offset + 1)
        return Record({variant["name"]: content}), offset

    def _decode_fields(self, fields: Sequence[Any], data: bytes, offset: int) -> tuple[Record, int]:
        record = Record()
        for i, f in enumerate(fields):
            named = isinstance(f, dict) and "name" in f
            value, offset = self.decode(f["type"] if named else f, data, offset)
            record[f["name"] if named else str(i)] = value
        return record, offset


def _variant(value: Any) -> tuple[str, Any]:
    """``Status.OPEN``, ``"OPEN"`` or ``{"Swap": {"amount": 5}}``"""
    if isinstance(value, Enum):
        return value.name, {}
    if isinstance(value, Mapping) and len(value) == 1:
        (name, content), = dict(value).items()
        return str(name), content
    return str(value), {}


def _defined_name(inner: Any) -> str:
    return str(inner["name"] if isinstance(inner, Mapping) else inner)


def _expect(condition: bool, what: str, wanted: str, value: Any) -> None:
    if not condition:
        raise TypeError(f"{what} must be {wanted}, not {value!r}")


def _length(count: int) -> bytes:
    return count.to_bytes(4, "little")


def _integer(t: str) -> tuple[int, bool]:
    if t[:1] not in ("u", "i") or not t[1:].isdigit():
        raise ValueError(f"unknown type {t!r}")
    return int(t[1:]), t[0] == "i"


def _integer_at(data: bytes, offset: int, size: int, signed: bool) -> tuple[int, int]:
    content = data[offset:offset + size]
    if len(content) != size:
        raise ValueError("the data ends too early for this type")
    return int.from_bytes(content, "little", signed=signed), offset + size
