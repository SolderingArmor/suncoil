"""IDL: the machine-readable interface of a program, for clients.

The format is Anchor's (specification 0.1.0), so Anchor clients, explorers
and code generators can use Suncoil programs. What Anchor has no place for
(all seeds of an account type, lists of accounts, dicts and sets) is under
``metadata.suncoil``, which other tools ignore. They see a dict as a list of
entries and a set as a list.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from copy import deepcopy
from typing import Any

from . import ir
from .rust import discriminator
from .types import (
    AddressType, ArrayType, BoolType, DictType, EnumType, IntType, ListType, OptionType, SetType, StructType, TextType,
    ValueType, parts_of,
)

Json = dict[str, Any]  # JSON objects have values of any type

SPEC = "0.1.0"


def generate_idl(program: ir.Program, address: str = "", version: str = "0.1.0") -> Json:
    """The IDL of ``program``, deployed at ``address``."""
    types = [_struct(name=a.name, fields=[(f.name, f.type) for f in a.fields]) for a in program.accounts]
    types += [_struct(name=s.name, fields=list(s.fields)) for s in program.structs]
    types += [_struct(name=e.name, fields=[(f.name, f.type) for f in e.fields]) for e in program.events]
    types += [{"name": e.name, "type": {"kind": "enum", "variants": [{"name": v} for v in e.variants]}}
              for e in program.enums]
    entries = _entry_types(program)
    types += [_struct(name=mark, fields=[("key", t.key), ("value", t.value)]) for mark, t in entries.items()]
    extra: Json = {
        "seeds": {a.name: [_seed(s) for s in a.seeds] for a in program.accounts if a.seeds is not None},
        "rest": {i.name: {"name": i.rest.name, "writable": i.rest.writable}
                 for i in program.instructions if i.rest is not None},
    }
    if any(_has_own_type(t) for t in _all_types(program)):
        extra["types"] = {
            "fields": {name: _own_types(fields) for name, fields in _fields_of_types(program) if _own_types(fields)},
            "args": {i.name: own for i in program.instructions if (own := _own_types((a.name, a.type) for a in i.args))},
            "returns": {i.name: idl_type(t=i.returns, is_own=True) for i in program.instructions
                        if i.returns is not None and _has_own_type(i.returns)},
            "entries": list(entries),
        }
    idl = {
        "address": address,
        "metadata": {"name": program.name, "version": version, "spec": SPEC, "suncoil": extra},
        "instructions": [_instruction(i) for i in program.instructions],
        "accounts": [{"name": a.name, "discriminator": list(discriminator(namespace="account", name=a.name))}
                     for a in program.accounts],
        "events": [{"name": e.name, "discriminator": list(discriminator(namespace="event", name=e.name))}
                   for e in program.events],
        "errors": [{"code": e.code, "name": _error_name(e.message), "msg": e.message} for e in program.errors],
        "types": types,
    }
    named: Json = _replaced(value=idl, names=_entry_names(entries=entries, taken={t["name"] for t in types}))
    return named


def _entry_names(entries: dict[str, DictType], taken: set[str]) -> dict[str, str]:
    """A name such as ``AddressToU64`` for each mark. No class of the program
    and no other entry has it."""
    names: dict[str, str] = {}
    for mark, t in entries.items():
        name = f"{_word(t.key)}To{_word(t.value)}"
        while name in taken:
            name += "Entry"
        taken.add(name)
        names[mark] = name
    return names


def _replaced(value: Any, names: dict[str, str]) -> Any:
    """``value`` with a name for each mark in it."""
    if isinstance(value, dict):
        return {key: _replaced(value=item, names=names) for key, item in value.items()}
    if isinstance(value, list):
        return [_replaced(value=item, names=names) for item in value]
    return names.get(value, value) if isinstance(value, str) else value


def with_own_types(idl: Json) -> Json:
    """The IDL with ``{"dict": [key, value]}`` and ``{"set": item}``, for the
    clients of Suncoil."""
    own = idl["metadata"].get("suncoil", {}).get("types")
    if own is None:
        return idl
    idl = deepcopy(idl)
    idl["types"] = [t for t in idl["types"] if t["name"] not in own["entries"]]
    for definition in idl["types"]:
        for f in definition["type"].get("fields", []):
            f["type"] = own["fields"].get(definition["name"], {}).get(f["name"], f["type"])
    for i in idl["instructions"]:
        for arg in i["args"]:
            arg["type"] = own["args"].get(i["name"], {}).get(arg["name"], arg["type"])
        if i["name"] in own["returns"]:
            i["returns"] = own["returns"][i["name"]]
    return idl


def _fields_of_types(program: ir.Program) -> list[tuple[str, list[tuple[str, ValueType]]]]:
    """Each type with fields, and its fields."""
    found = [(a.name, [(f.name, f.type) for f in a.fields]) for a in program.accounts]
    found += [(s.name, list(s.fields)) for s in program.structs]
    return found + [(e.name, [(f.name, f.type) for f in e.fields]) for e in program.events]


def _all_types(program: ir.Program) -> Iterator[ValueType]:
    """The types of everything that clients see."""
    for _, fields in _fields_of_types(program):
        yield from (t for _, t in fields)
    for i in program.instructions:
        yield from (a.type for a in i.args)
        if i.returns is not None:
            yield i.returns


def _has_own_type(t: ValueType) -> bool:
    """True if Anchor's format has no word for the type. Structs say it where
    they are defined."""
    if isinstance(t, StructType):
        return False
    return isinstance(t, (DictType, SetType)) or any(_has_own_type(part) for part in parts_of(t))


def _own_types(fields: Iterable[tuple[str, ValueType]]) -> Json:
    return {name: idl_type(t=t, is_own=True) for name, t in fields if _has_own_type(t)}


def _entry_types(program: ir.Program) -> dict[str, DictType]:
    """Each type of dict that others see as a list of entries, by its mark."""
    found: dict[str, DictType] = {}

    def visit(t: ValueType) -> None:
        if isinstance(t, DictType):
            found.setdefault(_mark(t), t)
        if not isinstance(t, StructType):
            for part in parts_of(t):
                visit(part)

    for t in _all_types(program):
        visit(t)
    return found


def _mark(t: DictType) -> str:
    """Stands for the name of the entries of ``t``, until all names are known.
    It cannot be the name of a class."""
    return f"entry {idl_type(t.key)} {idl_type(t.value)}"


def _word(t: ValueType) -> str:
    match t:
        case TextType():
            return "Text"
        case ListType():
            return "Bytes" if t.is_bytes else f"ListOf{_word(t.item)}"
        case ArrayType():
            return f"{t.count}{_word(t.item)}"
        case SetType():
            return f"SetOf{_word(t.item)}"
        case DictType():
            return f"DictOf{_word(t.key)}To{_word(t.value)}"
        case OptionType():
            return f"Optional{_word(t.item)}"
    name = str(t)
    return name[0].upper() + name[1:]


def idl_type(t: ValueType, is_own: bool = False) -> Any:
    """A type in IDL notation: a name, or an object such as ``{"vec": "u8"}``.
    ``is_own``: with words for dicts and sets, which Anchor does not know."""
    match t:
        case IntType():
            return t.name
        case BoolType():
            return "bool"
        case AddressType():
            return "pubkey"
        case TextType():
            return "string"
        case ListType():
            return "bytes" if t.is_bytes else {"vec": idl_type(t=t.item, is_own=is_own)}
        case SetType():
            return {"set" if is_own else "vec": idl_type(t=t.item, is_own=is_own)}
        case DictType() if is_own:
            return {"dict": [idl_type(t=t.key, is_own=is_own), idl_type(t=t.value, is_own=is_own)]}
        case DictType():
            return {"vec": {"defined": {"name": _mark(t)}}}
        case ArrayType():
            return {"array": [idl_type(t=t.item, is_own=is_own), t.count]}
        case OptionType():
            return {"option": idl_type(t=t.item, is_own=is_own)}
        case StructType() | EnumType():
            return {"defined": {"name": t.name}}


def _struct(name: str, fields: list[tuple[str, ValueType]]) -> Json:
    return {"name": name, "type": {"kind": "struct", "fields": _fields(fields)}}


def _fields(fields: list[tuple[str, ValueType]]) -> list[Json]:
    return [{"name": name, "type": idl_type(t)} for name, t in fields]


def _error_name(message: str) -> str:
    """``only the owner`` → ``OnlyTheOwner``: Anchor errors need a name."""
    words = "".join(c if c.isascii() and c.isalnum() else " " for c in message).split()
    name = "".join(w[0].upper() + w[1:] for w in words)
    return name if name and not name[0].isdigit() else f"Error{name}"


def _seed(seed: ir.Seed) -> Json:
    if isinstance(seed, ir.SeedBytes):
        return {"kind": "const", "value": list(seed.value)}
    return {"kind": "field", "path": seed.field.name, "type": idl_type(seed.field.type)}


def _instruction(i: ir.Instruction) -> Json:
    entry: Json = {"name": i.name}
    if i.doc:
        entry["docs"] = i.doc.splitlines()
    entry["discriminator"] = list(i.discriminator)
    entry["accounts"] = [_account(i=i, a=a) for a in i.accounts]
    entry["args"] = _fields([(a.name, a.type) for a in i.args])
    if i.returns is not None:
        entry["returns"] = idl_type(i.returns)
    return entry


_FIXED_ADDRESSES = {
    ir.AccountKind.TOKEN_2022_PROGRAM: "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
    ir.AccountKind.SYSTEM_PROGRAM: "11111111111111111111111111111111",
    ir.AccountKind.ASSOCIATED_TOKEN_PROGRAM: "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL",
}


def _account(i: ir.Instruction, a: ir.AccountParam) -> Json:
    from .. import base58

    entry: Json = {"name": a.name}
    if a.writable:
        entry["writable"] = True
    if a.signer:
        entry["signer"] = True
    if a.optional:
        entry["optional"] = True
    if a.address is not None:
        entry["address"] = base58.encode(a.address)
    elif a.kind in _FIXED_ADDRESSES:
        entry["address"] = _FIXED_ADDRESSES[a.kind]
    seeds = _known_seeds(i=i, a=a)
    if seeds is not None:
        entry["pda"] = {"seeds": seeds}
    return entry


def _known_seeds(i: ir.Instruction, a: ir.AccountParam) -> list[Json] | None:
    """The seeds of a PDA in terms of the instruction's other accounts and
    arguments, if the instruction fixes all of them; clients can then find
    the address on their own."""
    if a.account is None or a.account.seeds is None:
        return None
    known = _assigned_fields(i=i, a=a) if a.init else _required_fields(i=i, a=a)
    seeds: list[Json] = []
    for seed in a.account.seeds:
        if isinstance(seed, ir.SeedBytes):
            seeds.append(_seed(seed))
        elif seed.field.name in known:
            seeds.append(known[seed.field.name])
        else:
            return None
    return seeds


def _source(value: ir.Expr) -> Json | None:
    match value:
        case ir.KeyRef():
            return {"kind": "account", "path": value.account.name}
        case ir.Arg():
            return {"kind": "arg", "path": value.param.name}
        case ir.IntConst():
            data = value.value.to_bytes(length=value.type.size, byteorder="little", signed=value.type.signed)
            return {"kind": "const", "value": list(data)}
        case ir.AddressConst():
            return {"kind": "const", "value": list(value.value)}
    return None


def _assigned_fields(i: ir.Instruction, a: ir.AccountParam) -> dict[str, Json]:
    """Fields of a new account that are set once, always, to a known value."""
    known: dict[str, Json] = {}
    changed: dict[str, int] = {}
    for s in _all_statements(i.body):
        if isinstance(s, ir.Assign) and isinstance(s.target, ir.FieldRef) and s.target.account is a:
            changed[s.target.field.name] = changed.get(s.target.field.name, 0) + 1
    for s in i.body:
        if isinstance(s, ir.Assign) and isinstance(s.target, ir.FieldRef) and s.target.account is a:
            source = _source(s.value)
            if source is not None and changed[s.target.field.name] == 1:
                known[s.target.field.name] = source
    return known


def _required_fields(i: ir.Instruction, a: ir.AccountParam) -> dict[str, Json]:
    """Seed fields never change, so ``require(vault.owner == owner.key, ...)``
    anywhere on the main path fixes them."""
    known: dict[str, Json] = {}
    for s in i.body:
        for part in _equal_values(s):
            for field, value in ((part.left, part.right), (part.right, part.left)):
                source = _source(value)
                if isinstance(field, ir.FieldRef) and field.account is a and source is not None:
                    known.setdefault(field.field.name, source)
    return known


def _equal_values(s: ir.Stmt) -> list[ir.Compare]:
    """The comparisons that hold after ``require(a == b, ...)`` or
    ``if a != b: raise ...``."""
    if isinstance(s, ir.Require):
        condition, joined_by, wanted = s.cond, "and", ir.CompareKind.EQ
    elif isinstance(s, ir.If) and _only_raises(s.then) and not s.else_:
        condition, joined_by, wanted = s.cond, "or", ir.CompareKind.NE
    else:
        return []
    is_joined = isinstance(condition, ir.BoolOp) and condition.op == joined_by
    parts = condition.values if isinstance(condition, ir.BoolOp) and is_joined else [condition]
    return [part for part in parts if isinstance(part, ir.Compare) and part.op is wanted]


def _only_raises(body: list[ir.Stmt]) -> bool:
    leaves = (ir.Return, ir.Break, ir.Continue)
    return bool(body) and isinstance(body[-1], ir.Raise) and not any(isinstance(s, leaves) for s in _all_statements(body))


def _all_statements(body: list[ir.Stmt]) -> Iterator[ir.Stmt]:
    for s in body:
        yield s
        match s:
            case ir.If():
                yield from _all_statements(s.then)
                yield from _all_statements(s.else_)
            case ir.While() | ir.ForRange() | ir.ForEach() | ir.ForAccounts():
                yield from _all_statements(s.body)
