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
            return self._encode_simple(t=_ALIASES.get(t, t), value=value, what=what)
        (kind, inner), = t.items()
        if kind == "option":
            return b"\0" if value is None else b"\1" + self.encode(t=inner, value=value, what=what)
        if kind == "vec":
            items = [self.encode(t=inner, value=v, what=f"{what}[{i}]") for i, v in enumerate(value)]
            return _length(len(items)) + b"".join(items)
        if kind == "dict":
            _expect(condition=isinstance(value, Mapping), what=what, wanted="a dict", value=value)
            pairs = [self.encode(t=inner[0], value=k, what=f"a key of {what}")
                     + self.encode(t=inner[1], value=v, what=f"{what}[{k!r}]")
                     for k, v in value.items()]
            return _length(len(pairs)) + b"".join(pairs)
        if kind == "set":
            _expect(condition=isinstance(value, (set, frozenset, list, tuple)), what=what, wanted="a set", value=value)
            members = sorted({self.encode(t=inner, value=v, what=f"an item of {what}") for v in value})
            return _length(len(members)) + b"".join(members)
        if kind == "array":
            item, count = inner
            if len(value) != count:
                raise ValueError(f"{what} needs exactly {count} items, not {len(value)}")
            return b"".join(self.encode(t=item, value=v, what=f"{what}[{i}]") for i, v in enumerate(value))
        if kind == "defined":
            return self._encode_defined(name=_defined_name(inner), value=value, what=what)
        raise ValueError(f"unknown type {t}")

    def _encode_simple(self, t: str, value: Any, what: str) -> bytes:
        if t == "bool":
            _expect(condition=isinstance(value, bool), what=what, wanted="True or False", value=value)
            return bytes([value])
        if t == "string":
            _expect(condition=isinstance(value, str), what=what, wanted="text", value=value)
            content = value.encode()
            return _length(len(content)) + bytes(content)
        if t == "bytes":
            _expect(condition=isinstance(value, (bytes, bytearray, list)), what=what, wanted="bytes", value=value)
            return _length(len(value)) + bytes(value)
        if t == "pubkey":
            return to_address(value=value, what=what)
        bits, signed = _integer(t)
        _expect(condition=isinstance(value, int) and not isinstance(value, bool), what=what, wanted=f"a number ({t})",
                value=value)
        try:
            return int(value).to_bytes(length=bits // 8, byteorder="little", signed=signed)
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
            return b"".join(self.encode(t=f["type"], value=values[f["name"]], what=f"{what}.{f['name']}")
                            for f in fields)
        variant_name, content = _variant(value)
        names = [v["name"] for v in definition["variants"]]
        if variant_name not in names:
            raise ValueError(f"{what}: {name} has no variant {variant_name!r}; there are: {', '.join(names)}")
        index = names.index(variant_name)
        encoded = bytes([index])
        for i, f in enumerate(definition["variants"][index].get("fields") or []):
            named = isinstance(f, dict) and "name" in f
            encoded += self.encode(t=f["type"] if named else f, value=content[f["name"] if named else i], what=what)
        return encoded

    # ---- decoding ----

    def decode(self, t: IdlType, data: bytes, offset: int = 0) -> tuple[Any, int]:
        """The value at ``offset``, and the offset after it."""
        if isinstance(t, str):
            return self._decode_simple(t=_ALIASES.get(t, t), data=data, offset=offset)
        (kind, inner), = t.items()
        if kind == "option":
            return self.decode(t=inner, data=data, offset=offset + 1) if data[offset] else (None, offset + 1)
        if kind == "dict":
            count, offset = _integer_at(data=data, offset=offset, size=4, signed=False)
            entries: dict[Any, Any] = {}
            for _ in range(count):
                key, offset = self.decode(t=inner[0], data=data, offset=offset)
                entries[key], offset = self.decode(t=inner[1], data=data, offset=offset)
            return entries, offset
        if kind == "set":
            count, offset = _integer_at(data=data, offset=offset, size=4, signed=False)
            members: set[Any] = set()
            for _ in range(count):
                member, offset = self.decode(t=inner, data=data, offset=offset)
                members.add(member)
            return members, offset
        if kind in ("vec", "array"):
            item, count = inner if kind == "array" else (inner, 0)
            if kind == "vec":
                count, offset = _integer_at(data=data, offset=offset, size=4, signed=False)
            items = []
            for _ in range(count):
                value, offset = self.decode(t=item, data=data, offset=offset)
                items.append(value)
            return (bytes(items) if item == "u8" else items), offset
        if kind == "defined":
            return self._decode_defined(name=_defined_name(inner), data=data, offset=offset)
        raise ValueError(f"unknown type {t}")

    def _decode_simple(self, t: str, data: bytes, offset: int) -> tuple[Any, int]:
        if t == "bool":
            return bool(data[offset]), offset + 1
        if t == "pubkey":
            return Address(data[offset:offset + 32]), offset + 32
        if t in ("string", "bytes"):
            length, offset = _integer_at(data=data, offset=offset, size=4, signed=False)
            content = data[offset:offset + length]
            return (content.decode() if t == "string" else content), offset + length
        bits, signed = _integer(t)
        return _integer_at(data=data, offset=offset, size=bits // 8, signed=signed)

    def _decode_defined(self, name: str, data: bytes, offset: int) -> tuple[Any, int]:
        definition = self.types[name]
        if definition["kind"] == "struct":
            return self._decode_fields(fields=definition.get("fields") or [], data=data, offset=offset)
        index = data[offset]
        if name in self.enums:
            return self.enums[name](index), offset + 1
        variant = definition["variants"][index]
        content, offset = self._decode_fields(fields=variant.get("fields") or [], data=data, offset=offset + 1)
        return Record({variant["name"]: content}), offset

    def _decode_fields(self, fields: Sequence[Any], data: bytes, offset: int) -> tuple[Record, int]:
        record = Record()
        for i, f in enumerate(fields):
            named = isinstance(f, dict) and "name" in f
            value, offset = self.decode(t=f["type"] if named else f, data=data, offset=offset)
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
    return count.to_bytes(length=4, byteorder="little")


def _integer(t: str) -> tuple[int, bool]:
    if t[:1] not in ("u", "i") or not t[1:].isdigit():
        raise ValueError(f"unknown type {t!r}")
    return int(t[1:]), t[0] == "i"


def _integer_at(data: bytes, offset: int, size: int, signed: bool) -> tuple[int, int]:
    content = data[offset:offset + size]
    if len(content) != size:
        raise ValueError("the data ends too early for this type")
    return int.from_bytes(bytes=content, byteorder="little", signed=signed), offset + size
