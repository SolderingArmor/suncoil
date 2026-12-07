"""Front end: Python source → resolved, type-checked ``ir.Program``.

The compiler never imports or runs the user's program; it reads the AST
produced by Python's own parser. Errors are collected (not raised one by
one) so a single run reports as many problems as possible.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from . import ir
from .diagnostics import CompileError, Diagnostics, Span
from .types import ADDRESS, BOOL, INT_TYPES, AddressType, BoolType, IntType, ValueType

SUNCOIL_NAMES = frozenset(
    {*INT_TYPES, "Address", "Signer", "Payer", "Seed", "Mut", "Init", "account", "instruction", "require"}
)
ACCOUNT_WRAPPERS = frozenset({"Mut", "Init"})
RESERVED_FIELDS = frozenset({"key"})
FIRST_USER_ERROR = 6000


def compile_source(source: str, path: str = "<program>") -> ir.Program:
    """Compile Suncoil source to IR. Raises ``CompileError`` on any error."""
    return _Frontend(source, path).run()


def compile_file(path: str | Path) -> ir.Program:
    p = Path(path)
    return compile_source(p.read_text(encoding="utf-8"), str(p))


# ---- Helpers ---------------------------------------------------------------


@dataclass
class _Lit:
    """An integer literal (or literal-only expression) not yet given a type."""

    value: int
    span: Span


_Typed = ir.Expr | _Lit


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


_BINOPS: dict[type[ast.operator], ir.BinOpKind] = {
    ast.Add: ir.BinOpKind.ADD,
    ast.Sub: ir.BinOpKind.SUB,
    ast.Mult: ir.BinOpKind.MUL,
    ast.FloorDiv: ir.BinOpKind.FLOORDIV,
    ast.Mod: ir.BinOpKind.MOD,
}

_CMPOPS: dict[type[ast.cmpop], ir.CompareKind] = {
    ast.Eq: ir.CompareKind.EQ,
    ast.NotEq: ir.CompareKind.NE,
    ast.Lt: ir.CompareKind.LT,
    ast.LtE: ir.CompareKind.LE,
    ast.Gt: ir.CompareKind.GT,
    ast.GtE: ir.CompareKind.GE,
}


def _fold(op: ir.BinOpKind, a: int, b: int) -> int:
    """Literal arithmetic with Python semantics (matches ir semantics)."""
    match op:
        case ir.BinOpKind.ADD:
            return a + b
        case ir.BinOpKind.SUB:
            return a - b
        case ir.BinOpKind.MUL:
            return a * b
        case ir.BinOpKind.FLOORDIV:
            return a // b
        case ir.BinOpKind.MOD:
            return a % b


def _compare_consts(op: ir.CompareKind, a: int, b: int) -> bool:
    match op:
        case ir.CompareKind.EQ:
            return a == b
        case ir.CompareKind.NE:
            return a != b
        case ir.CompareKind.LT:
            return a < b
        case ir.CompareKind.LE:
            return a <= b
        case ir.CompareKind.GT:
            return a > b
        case ir.CompareKind.GE:
            return a >= b


# ---- Module level ----------------------------------------------------------


class _Frontend:
    def __init__(self, source: str, path: str) -> None:
        self.source = source
        self.path = path
        self.diag = Diagnostics()
        self.imports: dict[str, str] = {}  # local name -> suncoil name
        self.accounts: dict[str, ir.AccountDef] = {}
        self.errors: dict[str, ir.ErrorDef] = {}

    def run(self) -> ir.Program:
        try:
            tree = ast.parse(self.source, filename=self.path)
        except SyntaxError as e:
            line = e.lineno or 1
            col = (e.offset or 1) - 1
            self.diag.error("SC0100", f"invalid Python syntax: {e.msg}", Span(line, col, line, col + 1))
            raise CompileError(self.diag.items) from None

        classes: list[ast.ClassDef] = []
        functions: list[ast.FunctionDef] = []
        for i, stmt in enumerate(tree.body):
            if i == 0 and _is_docstring(stmt):
                continue
            if isinstance(stmt, ast.ImportFrom):
                self._import_from(stmt)
            elif isinstance(stmt, ast.Import):
                self.diag.error(
                    "SC0202",
                    "use `from suncoil import ...`",
                    stmt,
                    hint="for example: from suncoil import account, instruction, u64",
                )
            elif isinstance(stmt, ast.ClassDef):
                classes.append(stmt)
            elif isinstance(stmt, ast.FunctionDef):
                functions.append(stmt)
            elif isinstance(stmt, ast.AsyncFunctionDef):
                self.diag.error("SC0101", "async functions are not supported", stmt)
            else:
                self.diag.error(
                    "SC0101",
                    f"{_describe(stmt)} is not allowed at module level",
                    stmt,
                    hint="a program contains imports, @account classes and @instruction functions",
                )

        names: dict[str, ast.AST] = {}
        defs: list[ast.ClassDef | ast.FunctionDef] = [*classes, *functions]
        for node in defs:
            if node.name in names:
                self.diag.error("SC0203", f"`{node.name}` is defined more than once", node)
            elif node.name in self.imports:
                self.diag.error("SC0203", f"`{node.name}` shadows an imported name", node)
            names[node.name] = node

        for cls in classes:
            acct = self._account_class(cls)
            if acct is not None:
                self.accounts[acct.name] = acct

        instructions = [ins for fn in functions if (ins := self._instruction(fn)) is not None]
        if not instructions and not self.diag:
            self.diag.error(
                "SC0401",
                "the program has no instructions",
                Span(1, 0, 1, 1),
                hint="add a function decorated with @instruction",
            )
        if self.diag:
            raise CompileError(self.diag.items)
        return ir.Program(
            name=Path(self.path).stem,
            accounts=list(self.accounts.values()),
            instructions=instructions,
            errors=list(self.errors.values()),
        )

    def _import_from(self, stmt: ast.ImportFrom) -> None:
        if stmt.module != "suncoil" or stmt.level != 0:
            self.diag.error(
                "SC0202",
                f"cannot import from `{'.' * stmt.level}{stmt.module or ''}`",
                stmt,
                hint="programs can only import from `suncoil`",
            )
            return
        for alias in stmt.names:
            if alias.name == "*":
                self.diag.error("SC0202", "`from suncoil import *` is not allowed", stmt,
                                hint="import the names you use explicitly")
            elif alias.name not in SUNCOIL_NAMES:
                self.diag.error("SC0201", f"`suncoil` has no `{alias.name}`", alias)
            else:
                self.imports[alias.asname or alias.name] = alias.name

    def _resolve(self, node: ast.expr) -> str | None:
        """The suncoil name a Name node refers to, if any."""
        if isinstance(node, ast.Name):
            return self.imports.get(node.id)
        return None

    def _decorator(self, node: ast.ClassDef | ast.FunctionDef, wanted: str) -> bool:
        decs = node.decorator_list
        if len(decs) == 1 and self._resolve(decs[0]) == wanted:
            return True
        if not decs:
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            hint = "decorate it with @account" if kind == "class" else (
                "decorate it with @instruction; helper functions are not supported yet"
            )
            self.diag.error("SC0402", f"{kind} `{node.name}` has no Suncoil decorator", node, hint=hint)
        else:
            self.diag.error(
                "SC0402",
                f"`{node.name}` must have exactly one decorator, @{wanted}",
                decs[0],
                hint=f"make sure `{wanted}` is imported from suncoil",
            )
        return False

    # ---- @account classes ----

    def _account_class(self, cls: ast.ClassDef) -> ir.AccountDef | None:
        if not self._decorator(cls, "account"):
            return None
        if cls.bases or cls.keywords:
            self.diag.error("SC0101", "account classes cannot inherit from other classes", cls.bases[0] if cls.bases else cls)
        fields: list[ir.Field] = []
        offset = ir.AccountDef.DISCRIMINATOR_SIZE
        seeds_fn: ast.FunctionDef | None = None
        for i, stmt in enumerate(cls.body):
            if i == 0 and _is_docstring(stmt):
                continue
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                name = stmt.target.id
                if stmt.value is not None:
                    self.diag.error("SC0404", f"field `{name}` cannot have a default value", stmt.value,
                                    hint="account fields are set by instructions")
                if name in RESERVED_FIELDS:
                    self.diag.error("SC0404", f"`{name}` is reserved and cannot be a field name", stmt.target)
                    continue
                if any(f.name == name for f in fields):
                    self.diag.error("SC0203", f"field `{name}` is defined more than once", stmt.target)
                    continue
                t = self._value_type(stmt.annotation)
                if t is not None:
                    fields.append(ir.Field(name, t, offset, Span.of(stmt)))
                    offset += t.size
            elif isinstance(stmt, ast.Pass):
                continue
            elif isinstance(stmt, ast.FunctionDef) and stmt.name == "seeds":
                if seeds_fn is not None:
                    self.diag.error("SC0203", "`seeds` is defined more than once", stmt)
                seeds_fn = stmt
            elif isinstance(stmt, ast.FunctionDef):
                self.diag.error("SC0101", "methods on account classes are not supported yet", stmt,
                                hint="only `seeds(self)` is supported (it makes the account a PDA); "
                                     "other methods are planned in roadmap step 6")
            else:
                self.diag.error("SC0404", f"{_describe(stmt)} is not allowed in an account class", stmt,
                                hint="an account class only declares fields, e.g. `count: u64`")
        if seeds_fn is None:
            return ir.AccountDef(cls.name, fields, Span.of(cls))
        seeds = self._seeds(cls.name, seeds_fn, fields)
        bump = next((f for f in fields if f.name == ir.AccountDef.BUMP), None)
        if bump is not None:
            self.diag.error("SC0404", f"`{ir.AccountDef.BUMP}` is reserved in a PDA account class", bump.span,
                            hint="the bump of a PDA is stored automatically in a field named `bump`")
        else:
            fields.append(ir.Field(ir.AccountDef.BUMP, INT_TYPES["u8"], offset, Span.of(seeds_fn), implicit=True))
        return ir.AccountDef(cls.name, fields, Span.of(cls), seeds)

    def _seeds(self, cls: str, fn: ast.FunctionDef, fields: list[ir.Field]) -> list[ir.Seed]:
        """``def seeds(self) -> tuple[Seed, ...]: return (...)`` (ADR 0003)."""
        a = fn.args
        if (fn.decorator_list or [x.arg for x in a.args] != ["self"] or a.posonlyargs or a.kwonlyargs
                or a.vararg or a.kwarg):
            self.diag.error("SC0413", "`seeds` must be a plain method `def seeds(self) -> tuple[Seed, ...]`", fn)
        ret = fn.returns
        if not (isinstance(ret, ast.Subscript) and isinstance(ret.value, ast.Name) and ret.value.id == "tuple"
                and isinstance(ret.slice, ast.Tuple) and len(ret.slice.elts) == 2
                and self._resolve(ret.slice.elts[0]) == "Seed"
                and isinstance(ret.slice.elts[1], ast.Constant) and ret.slice.elts[1].value is Ellipsis):
            self.diag.error("SC0413", "`seeds` must be annotated `-> tuple[Seed, ...]`", ret or fn,
                            hint="import `Seed` from suncoil")
        body = fn.body[1:] if fn.body and _is_docstring(fn.body[0]) else fn.body
        if len(body) != 1 or not isinstance(body[0], ast.Return) or not isinstance(body[0].value, ast.Tuple):
            self.diag.error("SC0413", "`seeds` must contain a single `return (...)` of a tuple",
                            body[0] if body else fn, hint='for example: return ("vault", self.owner)')
            return []
        elts = body[0].value.elts
        if len(elts) > ir.MAX_SEEDS:
            self.diag.error("SC0413", f"too many seeds: {len(elts)} (at most {ir.MAX_SEEDS})", body[0].value,
                            hint="Solana allows 16 seeds per address, and the bump is one of them")
        by_name = {f.name: f for f in fields}
        seeds: list[ir.Seed] = []
        for e in elts:
            seed = self._seed(cls, e, by_name)
            if seed is None:
                continue
            size = len(seed.value) if isinstance(seed, ir.SeedBytes) else seed.field.type.size
            if size > ir.MAX_SEED_LEN:
                self.diag.error("SC0413", f"a seed can be at most {ir.MAX_SEED_LEN} bytes; this one is {size}", e)
                continue
            seeds.append(seed)
        return seeds

    def _seed(self, cls: str, e: ast.expr, fields: dict[str, ir.Field]) -> ir.Seed | None:
        span = Span.of(e)
        if isinstance(e, ast.Constant) and isinstance(e.value, str):
            return ir.SeedBytes(e.value.encode(), span)
        if isinstance(e, ast.Constant) and isinstance(e.value, bytes):
            return ir.SeedBytes(e.value, span)
        if isinstance(e, ast.Constant) and isinstance(e.value, int) and not isinstance(e.value, bool):
            self.diag.error("SC0413", "an integer seed needs a type", e,
                            hint=f"give its width, e.g. `u8({e.value})`; its little-endian bytes are the seed")
            return None
        type_name = self._resolve(e.func) if isinstance(e, ast.Call) else None
        if isinstance(e, ast.Call) and type_name in INT_TYPES and len(e.args) == 1 and not e.keywords:
            t = INT_TYPES[type_name]
            arg = e.args[0]
            neg = isinstance(arg, ast.UnaryOp) and isinstance(arg.op, ast.USub)
            lit = arg.operand if isinstance(arg, ast.UnaryOp) and neg else arg
            if isinstance(lit, ast.Constant) and type(lit.value) is int:
                v = -lit.value if neg else lit.value
                if not t.fits(v):
                    self.diag.error("SC0306", f"{v} does not fit in {t} ({t.min}..={t.max})", arg)
                    return None
                return ir.SeedBytes(v.to_bytes(t.size, "little", signed=t.signed), span)
        if isinstance(e, ast.Attribute) and isinstance(e.value, ast.Name) and e.value.id == "self":
            f = fields.get(e.attr)
            if f is None:
                names = ", ".join(fields) or "none"
                self.diag.error("SC0303", f"`{cls}` has no field `{e.attr}`", e, hint=f"fields: {names}")
                return None
            return ir.SeedField(f, span)
        self.diag.error("SC0413", f"`{ast.unparse(e)}` cannot be a seed", e,
                        hint='a seed is a string or bytes literal, a typed constant such as `u8(1)`, '
                             'or a field of the account, e.g. `self.owner`')
        return None

    def _value_type(self, node: ast.expr) -> ValueType | None:
        """A type usable for fields, arguments and locals."""
        if isinstance(node, ast.Name):
            if node.id == "bool":
                return BOOL
            if node.id == "int":
                self.diag.error("SC0301", "`int` has no fixed size", node,
                                hint="use a sized integer type such as u64 (unsigned) or i64 (signed)")
                return None
            if node.id in ("float", "complex"):
                self.diag.error("SC0303", "floating-point numbers are not supported", node,
                                hint="use integers, e.g. amounts in the smallest unit")
                return None
            name = self.imports.get(node.id)
            if name in INT_TYPES:
                return INT_TYPES[name]
            if name == "Address":
                return ADDRESS
            if node.id in INT_TYPES or node.id == "Address":
                self.diag.error("SC0201", f"`{node.id}` is not imported", node,
                                hint=f"add `from suncoil import {node.id}`")
                return None
        self.diag.error("SC0301", f"`{ast.unparse(node)}` is not a supported value type", node,
                        hint="supported: u8…u128, i8…i128, bool, Address")
        return None

    # ---- @instruction functions ----

    def _instruction(self, fn: ast.FunctionDef) -> ir.Instruction | None:
        if not self._decorator(fn, "instruction"):
            return None
        a = fn.args
        extra = [*a.posonlyargs, *a.kwonlyargs, *([a.vararg] if a.vararg else []), *([a.kwarg] if a.kwarg else [])]
        for arg in extra:
            self.diag.error("SC0405", "only plain parameters are supported", arg)
        for d in a.defaults:
            self.diag.error("SC0405", "parameters cannot have default values", d)
        if fn.returns is None or not (isinstance(fn.returns, ast.Constant) and fn.returns.value is None):
            self.diag.error("SC0406", "an instruction must be annotated `-> None`", fn.returns or fn,
                            hint="instructions do not return values")

        accounts: list[ir.AccountParam] = []
        args: list[ir.DataParam] = []
        for arg in a.args:
            if arg.annotation is None:
                self.diag.error("SC0301", f"parameter `{arg.arg}` needs a type annotation", arg)
                continue
            p = self._param(arg, arg.annotation)
            if isinstance(p, ir.AccountParam):
                accounts.append(p)
            elif isinstance(p, ir.DataParam):
                args.append(p)

        inits = [p for p in accounts if p.init]
        if inits:
            payers = [p for p in accounts if p.payer]
            if not payers:
                self.diag.error("SC0407", f"`{inits[0].name}` is created here, but no `Payer` pays for it",
                                inits[0].span, hint="add a parameter such as `payer: Payer`")
            for extra_payer in payers[1:]:
                self.diag.error("SC0407", "an instruction that creates accounts has exactly one `Payer`",
                                extra_payer.span, hint=f"`{payers[0].name}` already pays; declare this one as `Signer`")
            accounts.append(ir.AccountParam(
                "system_program", ir.AccountKind.SYSTEM_PROGRAM, None,
                signer=False, writable=False, init=False, payer=False, implicit=True, span=Span.of(fn),
            ))

        body = _BodyChecker(self, accounts, args).block(fn.body, docstring_ok=True)
        return ir.Instruction(fn.name, accounts, args, body, Span.of(fn))

    def _param(self, arg: ast.arg, ann: ast.expr) -> ir.AccountParam | ir.DataParam | None:
        span = Span.of(arg)
        wrapper: str | None = None
        inner = ann
        if isinstance(ann, ast.Subscript):
            wrapper = self._resolve(ann.value)
            if wrapper not in ACCOUNT_WRAPPERS:
                self.diag.error("SC0301", f"`{ast.unparse(ann)}` is not a supported parameter type", ann)
                return None
            inner = ann.slice
            if not isinstance(inner, ast.Name):
                self.diag.error("SC0301", f"`{wrapper}[...]` takes one account class", inner,
                                hint=f"for example: {wrapper}[Counter]")
                return None

        signer_kind = self._resolve(inner) if isinstance(inner, ast.Name) else None
        if signer_kind in ("Signer", "Payer"):
            if wrapper is not None:
                self.diag.error("SC0408", f"`{wrapper}[{signer_kind}]` is not supported", ann,
                                hint="a signer that pays for created accounts is declared as `Payer`")
                return None
            payer = signer_kind == "Payer"
            return ir.AccountParam(arg.arg, ir.AccountKind.SIGNER, None, signer=True, writable=payer,
                                   init=False, payer=payer, implicit=False, span=span)

        if isinstance(inner, ast.Name) and inner.id in self.accounts:
            acct = self.accounts[inner.id]
            init = wrapper == "Init"
            return ir.AccountParam(
                arg.arg, ir.AccountKind.PROGRAM_ACCOUNT, acct,
                # A new keypair account signs its creation; a PDA is signed for by the program.
                signer=init and not acct.pda, writable=wrapper is not None, init=init, payer=False,
                implicit=False, span=span,
            )

        if wrapper is not None:
            self.diag.error("SC0408", f"`{ast.unparse(inner)}` is not an @account class", inner)
            return None
        t = self._value_type(ann)
        return ir.DataParam(arg.arg, t, span) if t is not None else None

    def error_for(self, message: str) -> ir.ErrorDef:
        if message not in self.errors:
            self.errors[message] = ir.ErrorDef(FIRST_USER_ERROR + len(self.errors), message)
        return self.errors[message]


def _is_docstring(stmt: ast.stmt) -> bool:
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)


def _describe(node: ast.AST) -> str:
    names = {
        ast.Assign: "an assignment", ast.AnnAssign: "an assignment", ast.AugAssign: "an assignment",
        ast.For: "a `for` loop", ast.While: "a `while` loop", ast.Try: "`try`", ast.With: "`with`",
        ast.Expr: "an expression", ast.If: "an `if` statement", ast.Raise: "`raise`",
        ast.Assert: "`assert`", ast.Delete: "`del`", ast.Global: "`global`", ast.Nonlocal: "`nonlocal`",
        ast.Match: "`match`", ast.Import: "an import", ast.ImportFrom: "an import",
    }
    return names.get(type(node), f"`{type(node).__name__}`")


# ---- Instruction bodies ----------------------------------------------------


_PLANNED = {
    ast.For: "loops are planned in a later version",
    ast.While: "loops are planned in a later version",
    ast.Assert: "use require(condition, \"message\") instead",
    ast.Raise: "use require(condition, \"message\") to abort",
    ast.Try: "failures abort the whole transaction; there is nothing to catch",
}


class _BodyChecker:
    def __init__(self, fe: _Frontend, accounts: list[ir.AccountParam], args: list[ir.DataParam]) -> None:
        self.fe = fe
        self.diag = fe.diag
        self.accounts = {p.name: p for p in accounts}
        self.args = {p.name: p for p in args}
        self.scopes: list[dict[str, ValueType]] = []

    # ---- statements ----

    def block(self, stmts: list[ast.stmt], docstring_ok: bool = False) -> list[ir.Stmt]:
        self.scopes.append({})
        out: list[ir.Stmt] = []
        for i, s in enumerate(stmts):
            if docstring_ok and i == 0 and _is_docstring(s):
                continue
            r = self.stmt(s)
            if r is not None:
                out.append(r)
        self.scopes.pop()
        return out

    def stmt(self, s: ast.stmt) -> ir.Stmt | None:
        span = Span.of(s)
        if isinstance(s, ast.Pass):
            return None
        if isinstance(s, ast.Return):
            if s.value is not None:
                self.diag.error("SC0406", "instructions do not return values", s.value)
            return ir.Return(span)
        if isinstance(s, ast.Expr):
            if isinstance(s.value, ast.Call) and self.fe._resolve(s.value.func) == "require":
                return self.require(s.value)
            self.diag.error("SC0101", "this expression has no effect", s,
                            hint="only require(...) can be used as a statement")
            return None
        if isinstance(s, ast.If):
            cond = self.bool_expr(s.test)
            then = self.block(s.body)
            else_ = self.block(s.orelse)
            return ir.If(cond, then, else_, span) if cond is not None else None
        if isinstance(s, ast.Assign):
            if len(s.targets) != 1 or not isinstance(s.targets[0], (ast.Name, ast.Attribute)):
                self.diag.error("SC0101", "only single assignments like `x = ...` are supported", s)
                return None
            return self.assign(s.targets[0], s.value, None, span)
        if isinstance(s, ast.AnnAssign):
            if not isinstance(s.target, ast.Name) or s.value is None:
                self.diag.error("SC0101", "annotated assignments need a variable and a value, e.g. `x: u64 = 0`", s)
                return None
            t = self.fe._value_type(s.annotation)
            if t is None:
                return None
            return self.assign(s.target, s.value, t, span)
        if isinstance(s, ast.AugAssign):
            return self.aug_assign(s)
        hint = _PLANNED.get(type(s), "not supported in Suncoil programs yet")
        self.diag.error("SC0102", f"{_describe(s)} is not supported", s, hint=hint)
        return None

    def require(self, call: ast.Call) -> ir.Stmt | None:
        if len(call.args) != 2 or call.keywords:
            self.diag.error("SC0409", "require takes a condition and a message", call,
                            hint='for example: require(amount > 0, "amount must be positive")')
            return None
        msg_node = call.args[1]
        if not (isinstance(msg_node, ast.Constant) and isinstance(msg_node.value, str)):
            self.diag.error("SC0409", "the require message must be a string literal", msg_node)
            return None
        if not msg_node.value:
            self.diag.error("SC0409", "the require message cannot be empty", msg_node)
            return None
        cond = self.bool_expr(call.args[0])
        if cond is None:
            return None
        return ir.Require(cond, self.fe.error_for(msg_node.value), Span.of(call))

    def lookup_local(self, name: str) -> ValueType | None:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return None

    def assign(self, target: ast.Name | ast.Attribute, value: ast.expr, ann: ValueType | None, span: Span) -> ir.Stmt | None:
        if isinstance(target, ast.Attribute):
            dest = self.field_target(target)
            if dest is None:
                self.expr(value)  # still report errors on the right-hand side
                return None
            acct, fld = dest
            v = self.expect(value, fld.type)
            return ir.AssignField(acct, fld, v, span) if v is not None else None

        name = target.id
        if name in self.accounts or name in self.args:
            self.diag.error("SC0410", f"cannot assign to parameter `{name}`", target,
                            hint=f"parameters are read-only; copy it into a local, e.g. `n = {name}`"
                            if name in self.args else "parameters are read-only")
            return None
        if name in self.fe.imports or name in ("True", "False", "None"):
            self.diag.error("SC0410", f"cannot assign to `{name}`", target)
            return None
        existing = self.lookup_local(name)
        if existing is not None:
            if ann is not None:
                self.diag.error("SC0203", f"`{name}` is already defined", target,
                                hint="annotate a variable only where it is first assigned")
                return None
            v = self.expect(value, existing)
            return ir.AssignLocal(name, v, span) if v is not None else None

        if ann is not None:
            v = self.expect(value, ann)
            t: ValueType = ann
        else:
            typed = self.expr(value)
            if typed is None:
                return None
            if isinstance(typed, _Lit):
                self.diag.error("SC0307", f"cannot infer the integer type of `{name}`", target,
                                hint=f"annotate it, e.g. `{name}: u64 = {ast.unparse(value)}`")
                return None
            v, t = typed, typed.type
        if v is None:
            return None
        self.scopes[-1][name] = t
        return ir.Let(name, t, v, span)

    def aug_assign(self, s: ast.AugAssign) -> ir.Stmt | None:
        op = _BINOPS.get(type(s.op))
        if op is None:
            self.diag.error("SC0302", f"operator `{_op_symbol(s.op)}=` is not supported", s,
                            hint="supported: +=, -=, *=, //=, %=")
            return None
        span = Span.of(s)
        target = s.target
        if isinstance(target, ast.Attribute):
            dest = self.field_target(target)
            if dest is None:
                self.expr(s.value)  # still report errors on the right-hand side
                return None
            acct, fld = dest
            current: ir.Expr = ir.FieldRef(acct, fld, Span.of(target))
        elif isinstance(target, ast.Name):
            if target.id in self.accounts or target.id in self.args:
                self.diag.error("SC0410", f"cannot assign to parameter `{target.id}`", target,
                                hint="parameters are read-only; copy it into a local first")
                return None
            t = self.lookup_local(target.id)
            if t is None:
                self.diag.error("SC0201", f"`{target.id}` is not defined", target)
                return None
            current = ir.Local(target.id, t, Span.of(target))
        else:
            self.diag.error("SC0101", "unsupported assignment target", target)
            return None
        if not isinstance(current.type, IntType):
            self.diag.error("SC0302", f"`{_op_symbol(s.op)}=` needs an integer, not {current.type}", target)
            return None
        rhs = self.expect(s.value, current.type)
        if rhs is None:
            return None
        new = ir.BinOp(op, current, rhs, current.type, span)
        if isinstance(current, ir.FieldRef):
            return ir.AssignField(current.account, current.field, new, span)
        assert isinstance(current, ir.Local)
        return ir.AssignLocal(current.name, new, span)

    def field_target(self, target: ast.Attribute) -> tuple[ir.AccountParam, ir.Field] | None:
        ref = self.attribute(target)
        if ref is None:
            return None
        if not isinstance(ref, ir.FieldRef):
            self.diag.error("SC0411", f"`{ast.unparse(target)}` cannot be assigned", target)
            return None
        acct = ref.account
        assert acct.account is not None
        if not acct.writable:
            self.diag.error("SC0411", f"cannot write to `{acct.name}`: it is read-only", target,
                            hint=f"declare the parameter as `{acct.name}: Mut[{acct.account.name}]`")
            return None
        if ref.field.implicit:
            self.diag.error("SC0411", f"`{ast.unparse(target)}` cannot be assigned", target,
                            hint="the bump of a PDA is set automatically when the account is created")
            return None
        if ref.field.name in acct.account.seed_fields() and not acct.init:
            self.diag.error("SC0414", f"cannot change `{ast.unparse(target)}`: it is a seed of the account's address",
                            target, hint=f"seed fields are set when the account is created (`Init[{acct.account.name}]`) "
                                         "and never change")
            return None
        return acct, ref.field

    # ---- expressions ----

    def bool_expr(self, node: ast.expr) -> ir.Expr | None:
        return self.expect(node, BOOL)

    def expect(self, node: ast.expr, t: ValueType) -> ir.Expr | None:
        """Check ``node`` and give it type ``t`` (literals adapt)."""
        if isinstance(node, ast.IfExp):
            # The expected type flows into both branches: `x: u8 = 1 if c else 2`.
            cond = self.bool_expr(node.test)
            then, else_ = self.expect(node.body, t), self.expect(node.orelse, t)
            if cond is None or then is None or else_ is None:
                return None
            return ir.IfExpr(cond, then, else_, t, Span.of(node))
        typed = self.expr(node)
        if typed is None:
            return None
        return self.coerce(typed, t, node)

    def coerce(self, typed: _Typed, t: ValueType, node: ast.AST) -> ir.Expr | None:
        if isinstance(typed, _Lit):
            if not isinstance(t, IntType):
                self.diag.error("SC0305", f"expected {t}, found an integer", node)
                return None
            if not t.fits(typed.value):
                self.diag.error("SC0306", f"{typed.value} does not fit in {t} ({t.min}..={t.max})", node)
                return None
            return ir.IntConst(typed.value, t, typed.span)
        if typed.type != t:
            hint = f"convert explicitly: {t}({ast.unparse(node)})" if (
                isinstance(t, IntType) and isinstance(typed.type, IntType)) else None
            self.diag.error("SC0305", f"expected {t}, found {typed.type}", node, hint=hint)
            return None
        return typed

    def expr(self, node: ast.expr) -> _Typed | None:
        span = Span.of(node)
        if isinstance(node, ast.Constant):
            v = node.value
            if isinstance(v, bool):
                return ir.BoolConst(v, span)
            if isinstance(v, int):
                return _Lit(v, span)
            if isinstance(v, float):
                self.diag.error("SC0303", "floating-point numbers are not supported", node,
                                hint="use integers, e.g. amounts in the smallest unit")
            elif isinstance(v, str):
                self.diag.error("SC0304", "strings are not supported yet", node,
                                hint="string literals can only be require(...) messages for now")
            else:
                self.diag.error("SC0304", f"`{ast.unparse(node)}` is not supported here", node)
            return None
        if isinstance(node, ast.Name):
            return self.name(node)
        if isinstance(node, ast.Attribute):
            return self.attribute(node)
        if isinstance(node, ast.BinOp):
            return self.binop(node)
        if isinstance(node, ast.UnaryOp):
            return self.unary(node)
        if isinstance(node, ast.Compare):
            return self.compare(node)
        if isinstance(node, ast.BoolOp):
            values = [self.bool_expr(v) for v in node.values]
            if any(v is None for v in values):
                return None
            return ir.BoolOp("and" if isinstance(node.op, ast.And) else "or", [v for v in values if v], span)
        if isinstance(node, ast.IfExp):
            return self.if_expr(node)
        if isinstance(node, ast.Call):
            return self.call(node)
        self.diag.error("SC0102", f"`{ast.unparse(node)}` is not supported", node)
        return None

    def name(self, node: ast.Name) -> _Typed | None:
        span = Span.of(node)
        t = self.lookup_local(node.id)
        if t is not None:
            return ir.Local(node.id, t, span)
        if node.id in self.args:
            return ir.Arg(self.args[node.id], span)
        if node.id in self.accounts:
            p = self.accounts[node.id]
            hint = f"use `{node.id}.key` for its address" if p.kind is ir.AccountKind.SIGNER else (
                f"use one of its fields, e.g. `{node.id}.{p.account.fields[0].name}`"
                if p.account and p.account.fields else None)
            self.diag.error("SC0412", f"account `{node.id}` cannot be used as a value", node, hint=hint)
            return None
        if node.id in ("True", "False"):
            return ir.BoolConst(node.id == "True", span)
        if node.id in self.fe.imports:
            self.diag.error("SC0412", f"`{node.id}` cannot be used as a value", node)
            return None
        self.diag.error("SC0201", f"`{node.id}` is not defined", node)
        return None

    def attribute(self, node: ast.Attribute) -> ir.Expr | None:
        span = Span.of(node)
        if not (isinstance(node.value, ast.Name) and node.value.id in self.accounts):
            if isinstance(node.value, ast.Name) and (node.value.id in self.args or self.lookup_local(node.value.id)):
                self.diag.error("SC0303", f"`{node.value.id}` has no attribute `{node.attr}`", node)
            else:
                self.diag.error("SC0102", f"`{ast.unparse(node)}` is not supported", node,
                                hint="attributes can only be read from account parameters")
            return None
        p = self.accounts[node.value.id]
        if p.kind is ir.AccountKind.SIGNER:
            if node.attr == "key":
                return ir.KeyRef(p, span)
            self.diag.error("SC0303", f"a {self.signer_word(p)} has no attribute `{node.attr}`", node,
                            hint=f"use `{p.name}.key` for its address")
            return None
        assert p.account is not None
        fld = p.account.field(node.attr)
        if fld is None:
            if node.attr == "key":
                self.diag.error("SC0303", "`.key` of a program account is not supported yet", node)
            else:
                names = ", ".join(f.name for f in p.account.fields) or "none"
                self.diag.error("SC0303", f"`{p.account.name}` has no field `{node.attr}`", node,
                                hint=f"fields: {names}")
            return None
        return ir.FieldRef(p, fld, span)

    @staticmethod
    def signer_word(p: ir.AccountParam) -> str:
        return "Payer" if p.payer else "Signer"

    def unify_ints(self, a: _Typed, b: _Typed, node: ast.AST, what: str, na: ast.expr, nb: ast.expr) -> tuple[ir.Expr, ir.Expr] | None:
        """Bring two operands to one type; a literal adapts to the other side."""
        if isinstance(a, _Lit) and not isinstance(b, _Lit):
            ca = self.coerce(a, b.type, na)
            return (ca, b) if ca is not None else None
        if isinstance(b, _Lit) and not isinstance(a, _Lit):
            cb = self.coerce(b, a.type, nb)
            return (a, cb) if cb is not None else None
        assert not isinstance(a, _Lit) and not isinstance(b, _Lit)
        if a.type != b.type:
            hint = None
            if isinstance(a.type, IntType) and isinstance(b.type, IntType):
                wide, narrow = (a.type, nb) if a.type.bits >= b.type.bits else (b.type, na)
                hint = f"convert explicitly, e.g. {wide}({ast.unparse(narrow)})"
            self.diag.error("SC0302", f"cannot combine {a.type} and {b.type} in `{what}`", node, hint=hint)
            return None
        return a, b

    def binop(self, node: ast.BinOp) -> _Typed | None:
        op = _BINOPS.get(type(node.op))
        if op is None:
            hint = "use // for integer division" if isinstance(node.op, ast.Div) else (
                "supported: +, -, *, //, %")
            self.diag.error("SC0302", f"operator `{_op_symbol(node.op)}` is not supported", node, hint=hint)
            return None
        left, right = self.expr(node.left), self.expr(node.right)
        if left is None or right is None:
            return None
        span = Span.of(node)
        if isinstance(left, _Lit) and isinstance(right, _Lit):
            if op in (ir.BinOpKind.FLOORDIV, ir.BinOpKind.MOD) and right.value == 0:
                self.diag.error("SC0308", "division by zero", node)
                return None
            return _Lit(_fold(op, left.value, right.value), span)
        pair = self.unify_ints(left, right, node, op.value, node.left, node.right)
        if pair is None:
            return None
        l, r = pair
        if not isinstance(l.type, IntType):
            self.diag.error("SC0302", f"`{op.value}` needs integers, not {l.type}", node)
            return None
        return ir.BinOp(op, l, r, l.type, span)

    def unary(self, node: ast.UnaryOp) -> _Typed | None:
        span = Span.of(node)
        if isinstance(node.op, ast.Not):
            b = self.bool_expr(node.operand)
            return ir.Not(b, span) if b is not None else None
        if isinstance(node.op, ast.USub):
            v = self.expr(node.operand)
            if v is None:
                return None
            if isinstance(v, _Lit):
                return _Lit(-v.value, span)
            if not isinstance(v.type, IntType):
                self.diag.error("SC0302", f"cannot negate {v.type}", node)
                return None
            if not v.type.signed:
                self.diag.error("SC0302", f"cannot negate unsigned {v.type}", node,
                                hint="use a signed type such as i64, or subtract")
                return None
            return ir.Neg(v, v.type, span)
        self.diag.error("SC0302", f"operator `{_op_symbol(node.op)}` is not supported", node)
        return None

    def compare(self, node: ast.Compare) -> _Typed | None:
        if len(node.ops) != 1:
            self.diag.error("SC0302", "chained comparisons are not supported yet", node,
                            hint="split it: `a < b and b < c`")
            return None
        op = _CMPOPS.get(type(node.ops[0]))
        if op is None:
            self.diag.error("SC0302", f"operator `{_op_symbol(node.ops[0])}` is not supported", node,
                            hint="supported: ==, !=, <, <=, >, >=")
            return None
        rnode = node.comparators[0]
        left, right = self.expr(node.left), self.expr(rnode)
        if left is None or right is None:
            return None
        span = Span.of(node)
        if isinstance(left, _Lit) and isinstance(right, _Lit):
            return ir.BoolConst(_compare_consts(op, left.value, right.value), span)
        pair = self.unify_ints(left, right, node, op.value, node.left, rnode)
        if pair is None:
            return None
        l, r = pair
        if isinstance(l.type, (BoolType, AddressType)) and op not in (ir.CompareKind.EQ, ir.CompareKind.NE):
            self.diag.error("SC0302", f"{l.type} values can only be compared with == and !=", node)
            return None
        return ir.Compare(op, l, r, span)

    def if_expr(self, node: ast.IfExp) -> _Typed | None:
        cond = self.bool_expr(node.test)
        a, b = self.expr(node.body), self.expr(node.orelse)
        if cond is None or a is None or b is None:
            return None
        if isinstance(a, _Lit) and isinstance(b, _Lit):
            self.diag.error("SC0307", "cannot infer the integer type of this expression", node,
                            hint="annotate the variable it is assigned to, e.g. `x: u64 = ...`")
            return None
        pair = self.unify_ints(a, b, node, "if/else", node.body, node.orelse)
        if pair is None:
            return None
        return ir.IfExpr(cond, pair[0], pair[1], pair[0].type, Span.of(node))

    def call(self, node: ast.Call) -> _Typed | None:
        name = self.fe._resolve(node.func)
        span = Span.of(node)
        if name in INT_TYPES:
            t = INT_TYPES[name]
            if len(node.args) != 1 or node.keywords:
                self.diag.error("SC0409", f"{t}(...) takes exactly one argument", node)
                return None
            v = self.expr(node.args[0])
            if v is None:
                return None
            if isinstance(v, _Lit):
                return self.coerce(v, t, node.args[0])
            if not isinstance(v.type, IntType):
                self.diag.error("SC0305", f"cannot convert {v.type} to {t}", node)
                return None
            return v if v.type == t else ir.Convert(v, t, span)
        if name == "require":
            self.diag.error("SC0409", "require(...) is a statement, not a value", node)
            return None
        fn = ast.unparse(node.func)
        self.diag.error("SC0102", f"calling `{fn}` is not supported yet", node,
                        hint="v0 supports integer conversions such as u64(x) and require(...)")
        return None


def _op_symbol(op: ast.AST) -> str:
    return {
        ast.Div: "/", ast.Pow: "**", ast.LShift: "<<", ast.RShift: ">>", ast.BitOr: "|",
        ast.BitXor: "^", ast.BitAnd: "&", ast.MatMult: "@", ast.Invert: "~", ast.UAdd: "+",
        ast.Is: "is", ast.IsNot: "is not", ast.In: "in", ast.NotIn: "not in",
        ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.FloorDiv: "//", ast.Mod: "%",
    }.get(type(op), type(op).__name__)
