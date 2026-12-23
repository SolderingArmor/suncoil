"""Readable text form of the IR, for `suncoil ir` and golden tests."""

from __future__ import annotations

import dataclasses

from .. import base58
from . import ir
from .types import ValueType, has_fixed_size


def format_program(p: ir.Program) -> str:
    out: list[str] = [f"program {p.name}"]
    out += [f"\nconstant {name} = {_expr(value)}" for name, value in p.constant_lists.items()]
    for enum in p.enums:
        out.append(f"\nenum {enum.name}: {', '.join(enum.variants)}")
    for struct in p.structs:
        out.append(f"\nstruct {struct.name}")
        out += [f"  {name}: {t}" for name, t in struct.fields]
    for event in p.events:
        out.append(f"\nevent {event.name}")
        out += [f"  {f.name}: {f.type}" for f in event.fields]
    for a in p.accounts:
        out += _account(a)
    for a in p.accounts:
        for method in a.methods:
            out += _function(title=f"method {a.name}.{method.name}", f=method)
    for f in p.functions:
        out += _function(title=f"{'method' if f.owner is not None else 'function'} {f.title}", f=f)
    for i in p.instructions:
        out.append(f"\ninstruction {i.name}  # {i.discriminator.hex()}")
        out += [f"  account {_param(acc)}" for acc in i.accounts]
        if i.rest is not None:
            what = i.rest.account.name if i.rest.account is not None else i.rest.kind.value
            of = "" if i.rest.kind is ir.AccountKind.ANY else f": {what}"
            out.append(f"  rest {i.rest.name}{of}{' [writable]' if i.rest.writable else ''}")
        out += [f"  arg {arg.name}: {arg.type}" for arg in i.args]
        if i.returns is not None:
            out.append(f"  returns {i.returns}")
        out += _block(stmts=i.body, ind="  ")
    if p.errors:
        out.append("\nerrors")
        out += [f"  {e.code}: {e.message!r}" for e in p.errors]
    return "\n".join(out) + "\n"


def _account(a: ir.AccountDef) -> list[str]:
    out = [f"\naccount {a.name}  # {a.size} bytes{', PDA' if a.pda else ''}"]
    if a.seeds is not None:
        seeds = [repr(s.value) if isinstance(s, ir.SeedBytes) else f"self.{s.field.name}" for s in a.seeds]
        out.append(f"  seeds ({', '.join(seeds)})")
    out.append("  [0..8] discriminator")
    offsets = a.offsets()
    for f in a.fields:
        offset = offsets.get(f.name)
        place = "[after]" if offset is None else (
            f"[{offset}..{offset + f.type.size}]" if has_fixed_size(f.type) else f"[{offset}..]")
        out.append(f"  {place} {f.name}: {f.type}{'  # implicit' if f.implicit else ''}")
    return out


def _function(title: str, f: ir.Function) -> list[str]:
    out = [f"\n{title}"]
    if f.self_ is not None:
        out.append(f"  account {_param(f.self_)}")
    for p in f.params:
        out.append(f"  account {_param(p)}" if isinstance(p, ir.AccountParam) else f"  arg {p.name}: {'changed ' if p.is_changed else ''}{p.type}")
    if f.programs:
        out.append(f"  calls {', '.join(kind.value for kind in f.programs)}")
    if f.returns is not None:
        out.append(f"  returns {f.returns}")
    if f.native is not None:
        out.append(f"  native {f.native}.rs")
    return out + _block(stmts=f.body, ind="  ")


def _param(a: ir.AccountParam) -> str:
    flags = [name for name in ("signer", "writable", "init", "may_exist", "payer", "implicit") if getattr(a, name)]
    what = a.account.name if a.account else a.kind.value
    if a.address is not None:
        flags.append(f"at {base58.encode(a.address)}")
    return f"{a.name}: {what} [{', '.join(flags)}]"


def _block(stmts: list[ir.Stmt], ind: str) -> list[str]:
    out: list[str] = []
    for s in stmts:
        match s:
            case ir.If():
                out += [f"{ind}declare {name}: {t}" for name, t in s.defines]
                out.append(f"{ind}if {_expr(s.cond)}:")
                out += _block(stmts=s.then, ind=ind + "  ") or [f"{ind}  pass"]
                if s.else_:
                    out.append(f"{ind}else:")
                    out += _block(stmts=s.else_, ind=ind + "  ")
            case ir.While() | ir.ForRange() | ir.ForEach() | ir.ForAccounts():
                out.append(f"{ind}{_loop(s)}:")
                out += _block(stmts=s.body, ind=ind + "  ") or [f"{ind}  pass"]
            case _:
                out.append(ind + _stmt(s))
    return out


def _loop(s: ir.While | ir.ForRange | ir.ForEach | ir.ForAccounts) -> str:
    match s:
        case ir.While():
            return f"while {_expr(s.cond)}"
        case ir.ForRange():
            step = f" step {s.step}" if s.step != 1 else ""
            stop = _expr(s.stop) if s.stop is not None else "0 inclusive"
            return f"for {s.name}: {s.type} in {'reversed ' if s.is_reversed else ''}{_expr(s.start)}..{stop}{step}"
        case ir.ForEach():
            value = f", {s.value_name}" if s.value_name is not None else ""
            return f"for {_index(s)}{s.name}{value}: {s.type} in {'reversed ' if s.is_reversed else ''}{_expr(s.items)}"
        case ir.ForAccounts():
            return f"for {_index(s)}account {s.account.name} in {s.rest.name}"


def _index(s: ir.ForEach | ir.ForAccounts) -> str:
    return f"{s.index}, " if s.index is not None else ""


def _stmt(s: ir.Stmt) -> str:
    match s:
        case ir.Let():
            return f"let {s.name}: {s.type} = {_expr(s.value)}"
        case ir.Assign():
            return f"{_expr(s.target)} = {_expr(s.value)}"
        case ir.CollectionChange():
            return f"{_expr(s.items)}.{s.name}({', '.join(_expr(a) for a in s.args)})"
        case ir.Raise():
            return f"raise error {s.error.code}"
        case ir.Require():
            return f"require {_expr(s.cond)} else error {s.error.code}"
        case ir.Return():
            return "return" if s.value is None else f"return {_expr(s.value)}"
        case ir.ExprStmt():
            return _expr(s.value)
        case ir.LetAccount():
            return f"let account {s.account.name} = {s.rest.name}[{_expr(s.index)}]"
        case ir.Emit():
            return f"emit {s.event.name}({', '.join(_expr(v) for v in s.values)})"
        case ir.Print():
            return f"print({', '.join(repr(p) if isinstance(p, str) else _expr(p) for p in s.parts)})"
        case ir.SetAuthority():
            return _node(node=s, name=f"set_authority_{s.kind.lower()}", skip=("kind",))
        case ir.TokenCall():
            return _node(node=s, name=f"{s.name}_tokens", skip=("name",))
    return _node(s)


def _node(node: object, name: str = "", skip: tuple[str, ...] = ()) -> str:
    """Any other node: its class name and parts."""
    parts: list[str] = []
    for f in dataclasses.fields(node):  # type: ignore[arg-type]  # every IR node is a dataclass
        value = getattr(node, f.name)
        if f.name not in ("span", "type", *skip) and value is not None:
            parts.append(f"{f.name}={_value(value)}")
    return f"{name or type(node).__name__}({', '.join(parts)})"


def _value(value: object) -> str:
    match value:
        case ir.AccountParam() | ir.RestParam():
            return value.name
        case ir.PdaAuthority():
            return f"{value.account.name} with seeds {_value(value.seeds)}"
        case ir.Info():
            return value.value
        case list() | tuple():
            return f"[{', '.join(_value(v) for v in value)}]"
    return _expr(value) if isinstance(value, ir.Expr) else repr(value)


def _expr(e: ir.Expr) -> str:
    match e:
        case ir.IntConst():
            return f"{e.value}{e.type}"
        case ir.BoolConst() | ir.TextConst() | ir.BytesConst():
            return repr(e.value)
        case ir.AddressConst():
            return base58.encode(e.value)
        case ir.EnumConst():
            return f"{e.type}.{e.variant}"
        case ir.NoneConst():
            return "None"
        case ir.Local():
            return e.name
        case ir.Arg():
            return f"arg.{e.param.name}"
        case ir.FieldRef():
            return f"{e.account.name}.{e.field.name}"
        case ir.StructField():
            return f"{_expr(e.base)}.{e.name}"
        case ir.Index():
            return f"{_expr(e.base)}[{_expr(e.index)}]"
        case ir.StructNew():
            values = ", ".join(f"{n}={_expr(v)}" for (n, _), v in zip(e.type.fields, e.values))
            return f"{e.type}({values})"
        case ir.CollectionNew():
            shown = [f": {_expr(v)}" for v in e.values] or [""] * len(e.keys)
            return "{" + ", ".join(f"{_expr(k)}{v}" for k, v in zip(e.keys, shown)) + "}"
        case ir.CollectionCall():
            return f"{_expr(e.items)}.{e.name}({', '.join(_expr(a) for a in e.args)})"
        case ir.ConstantList():
            return e.name
        case ir.Slice():
            start, stop = (_expr(bound) if bound is not None else "" for bound in (e.start, e.stop))
            return f"{_expr(e.value)}[{start}:{stop}{f':{e.step}' if e.step != 1 else ''}]"
        case ir.FromBytes():
            return f"{e.type}.from_bytes({_expr(e.data)}, {'big' if e.is_big else 'little'})"
        case ir.Compute():
            steps = "; ".join(line.strip() for line in _block(stmts=e.stmts, ind=""))
            return f"({steps}; {_expr(e.result)})"
        case ir.ListNew():
            return f"[{', '.join(_expr(i) for i in e.items)}]"
        case ir.IsGiven():
            return f"{e.account.name} is not None"
        case ir.KeyRef():
            return f"{e.account.name}.key"
        case ir.TokenField():
            return f"{e.account.name}.{e.name}"
        case ir.AccountInfo():
            return f"{e.info.value}({e.account.name})"
        case ir.ReadData():
            return f"read({e.account.name}, {_expr(e.offset)}, {e.type})"
        case ir.TransactionInfo():
            return f"{e.account.name}.{e.name}({', '.join(_expr(a) for a in e.args)}):{e.type}"
        case ir.InstructionCalls():
            accounts = [f", {name}={_expr(a)}" for name, a in zip(e.names, e.addresses)]
            return f"{e.account.name}.calls({_expr(e.index)}, {e.function}{''.join(accounts)})"
        case ir.RuntimeCall() | ir.IntCall():
            return f"{e.name}({', '.join(_expr(a) for a in e.args)})"
        case ir.Hash():
            return f"{e.name}({', '.join(_expr(v) for v in e.values)})"
        case ir.Call():
            args = ", ".join(_value(a) for a in e.args)
            owner = f"{e.receiver.name}." if e.receiver is not None else ""
            return f"{owner}{e.function.name}({args}){_type(e.function.returns)}"
        case ir.BinOp():
            return f"({_expr(e.left)} {e.op.value} {_expr(e.right)}):{e.type}"
        case ir.Neg():
            return f"(-{_expr(e.operand)})"
        case ir.Compare():
            return f"({_expr(e.left)} {e.op.value} {_expr(e.right)})"
        case ir.BoolOp():
            return "(" + f" {e.op} ".join(_expr(v) for v in e.values) + ")"
        case ir.Not():
            return f"(not {_expr(e.operand)})"
        case ir.Convert():
            return f"{e.type}({_expr(e.operand)})"
        case ir.IfExpr():
            return f"({_expr(e.then)} if {_expr(e.cond)} else {_expr(e.else_)})"
    if isinstance(e, ir.ViewCall):
        return _node(node=e, skip=tuple(name for name in ("is_text", "numbers") if not getattr(e, name)))
    return _node(e)


def _type(t: ValueType | None) -> str:
    return f":{t}" if t is not None else ""
