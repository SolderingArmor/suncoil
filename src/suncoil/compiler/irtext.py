"""Readable text form of the IR, for `suncoil ir` and golden tests."""

from __future__ import annotations

from . import ir


def format_program(p: ir.Program) -> str:
    out: list[str] = [f"program {p.name}"]
    for a in p.accounts:
        out.append(f"\naccount {a.name}  # {a.size} bytes{', PDA' if a.pda else ''}")
        if a.seeds is not None:
            out.append(f"  seeds ({', '.join(_seed(x) for x in a.seeds)})")
        out.append("  [0..8] discriminator")
        for f in a.fields:
            note = "  # implicit" if f.implicit else ""
            out.append(f"  [{f.offset}..{f.offset + f.type.size}] {f.name}: {f.type}{note}")
    for i in p.instructions:
        out.append(f"\ninstruction {i.name}")
        for acc in i.accounts:
            flags = [
                n for n, on in [
                    ("signer", acc.signer), ("writable", acc.writable), ("init", acc.init),
                    ("payer", acc.payer), ("implicit", acc.implicit),
                ] if on
            ]
            what = acc.account.name if acc.account else acc.kind.value
            out.append(f"  account {acc.name}: {what} [{', '.join(flags)}]")
        for arg in i.args:
            out.append(f"  arg {arg.name}: {arg.type}")
        out.extend(_block(i.body, "  "))
    if p.errors:
        out.append("\nerrors")
        for e in p.errors:
            out.append(f"  {e.code}: {e.message!r}")
    return "\n".join(out) + "\n"


def _seed(s: ir.Seed) -> str:
    match s:
        case ir.SeedBytes():
            return repr(s.value)
        case ir.SeedField():
            return f"self.{s.field.name}"


def _block(stmts: list[ir.Stmt], ind: str) -> list[str]:
    out: list[str] = []
    for s in stmts:
        match s:
            case ir.Let():
                out.append(f"{ind}let {s.name}: {s.type} = {_expr(s.value)}")
            case ir.AssignLocal():
                out.append(f"{ind}{s.name} = {_expr(s.value)}")
            case ir.AssignField():
                out.append(f"{ind}{s.account.name}.{s.field.name} = {_expr(s.value)}")
            case ir.Require():
                out.append(f"{ind}require {_expr(s.cond)} else error {s.error.code}")
            case ir.If():
                out.append(f"{ind}if {_expr(s.cond)}:")
                out.extend(_block(s.then, ind + "  ") or [f"{ind}  pass"])
                if s.else_:
                    out.append(f"{ind}else:")
                    out.extend(_block(s.else_, ind + "  "))
            case ir.Return():
                out.append(f"{ind}return")
    return out


def _expr(e: ir.Expr) -> str:
    match e:
        case ir.IntConst():
            return f"{e.value}{e.type}"
        case ir.BoolConst():
            return str(e.value)
        case ir.Local():
            return e.name
        case ir.Arg():
            return f"arg.{e.param.name}"
        case ir.FieldRef():
            return f"{e.account.name}.{e.field.name}"
        case ir.KeyRef():
            return f"{e.account.name}.key"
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
