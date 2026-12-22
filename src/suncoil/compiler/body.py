"""Front end, part 2: statements and expressions of instruction, function and
method bodies → typed IR. Part 1 (``frontend``) handles the module level."""

from __future__ import annotations

import ast
import builtins
import difflib
import hashlib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from .. import base58
from . import ir
from .diagnostics import Span
from .names import ACCOUNT_INFO, ACTIONS, ADDRESSES, FUNCTIONS, HASHES, SUNCOIL_NAMES, WRAPPING, Action
from .types import (
    ADDRESS, BOOL, I64, INT_TYPES, U8, U64, ArrayType, IntType, ListType, OptionType, StructType, TextType, ValueType,
)

if TYPE_CHECKING:
    from .frontend import Frontend, FunctionInfo

MAX_CONSTANT_BITS = 1024
"""Constants may be larger than any type while they are calculated, but not without end."""
MAX_BUFFER = 2048
"""Encoded data for calls, events and hashes is built on the stack."""


# ---- Helpers ---------------------------------------------------------------


@dataclass
class Literal:
    """An integer literal (or literal-only expression) not yet given a type."""

    value: int
    span: Span


Typed = ir.Expr | Literal

_BINOPS: dict[type[ast.operator], ir.BinOpKind] = {
    ast.Add: ir.BinOpKind.ADD,
    ast.Sub: ir.BinOpKind.SUB,
    ast.Mult: ir.BinOpKind.MUL,
    ast.FloorDiv: ir.BinOpKind.FLOORDIV,
    ast.Mod: ir.BinOpKind.MOD,
    ast.Pow: ir.BinOpKind.POW,
    ast.LShift: ir.BinOpKind.SHL,
    ast.RShift: ir.BinOpKind.SHR,
    ast.BitAnd: ir.BinOpKind.AND,
    ast.BitOr: ir.BinOpKind.OR,
    ast.BitXor: ir.BinOpKind.XOR,
}
_COUNT_OPS = (ir.BinOpKind.POW, ir.BinOpKind.SHL, ir.BinOpKind.SHR)
"""Operators whose right side is a count, with a type of its own."""

_FOLD: dict[ir.BinOpKind, Callable[[int, int], int]] = {
    ir.BinOpKind.ADD: lambda a, b: a + b,
    ir.BinOpKind.SUB: lambda a, b: a - b,
    ir.BinOpKind.MUL: lambda a, b: a * b,
    ir.BinOpKind.FLOORDIV: lambda a, b: a // b,
    ir.BinOpKind.MOD: lambda a, b: a % b,
    ir.BinOpKind.POW: lambda a, b: int(a**b),
    ir.BinOpKind.SHL: lambda a, b: a << b,
    ir.BinOpKind.SHR: lambda a, b: a >> b,
    ir.BinOpKind.AND: lambda a, b: a & b,
    ir.BinOpKind.OR: lambda a, b: a | b,
    ir.BinOpKind.XOR: lambda a, b: a ^ b,
}

_CMPOPS: dict[type[ast.cmpop], ir.CompareKind] = {
    ast.Eq: ir.CompareKind.EQ,
    ast.NotEq: ir.CompareKind.NE,
    ast.Lt: ir.CompareKind.LT,
    ast.LtE: ir.CompareKind.LE,
    ast.Gt: ir.CompareKind.GT,
    ast.GtE: ir.CompareKind.GE,
}

_COMPARE: dict[ir.CompareKind, Callable[[int, int], bool]] = {
    ir.CompareKind.EQ: lambda a, b: a == b,
    ir.CompareKind.NE: lambda a, b: a != b,
    ir.CompareKind.LT: lambda a, b: a < b,
    ir.CompareKind.LE: lambda a, b: a <= b,
    ir.CompareKind.GT: lambda a, b: a > b,
    ir.CompareKind.GE: lambda a, b: a >= b,
}

_SYMBOLS: dict[type[ast.AST], str] = {
    ast.Div: "/", ast.MatMult: "@", ast.UAdd: "+", ast.Is: "is", ast.IsNot: "is not", ast.Invert: "~",
    ast.In: "in", ast.NotIn: "not in",
    **{node: kind.value for node, kind in _BINOPS.items()},
    **{node: kind.value for node, kind in _CMPOPS.items()},
}

# Fields of the library's account types, besides `.key`.
_TOKEN_FIELDS: dict[ir.AccountKind, dict[str, ValueType]] = {
    ir.AccountKind.TOKEN_ACCOUNT: {"mint": ADDRESS, "owner": ADDRESS, "amount": U64},
    ir.AccountKind.MINT: {"supply": U64, "decimals": U8},
}

_INFO_TYPES: dict[ir.Info, ValueType] = {
    ir.Info.LAMPORTS: U64,
    ir.Info.SIZE: U64,
    ir.Info.OWNER: ADDRESS,
    ir.Info.IS_SIGNER: BOOL,
    ir.Info.IS_WRITABLE: BOOL,
}

_RUNTIME_CALLS: dict[str, tuple[tuple[ValueType, ...], ValueType]] = {
    "now": ((), I64),
    "current_slot": ((), U64),
    "current_epoch": ((), U64),
    "program_id": ((), ADDRESS),
    "minimum_balance": ((U64,), U64),
}

_FRESH = (ir.StructNew, ir.ListNew, ir.Call, ir.NoneConst, ir.BytesConst, ir.ReadData, ir.ReturnedValue, ir.Hash)
"""Expressions that give a new value, not a view of an existing one."""


def is_docstring(stmt: ast.stmt) -> bool:
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)


def describe(node: ast.AST) -> str:
    names = {
        ast.Assign: "an assignment", ast.AnnAssign: "an assignment", ast.AugAssign: "an assignment",
        ast.For: "a `for` loop", ast.While: "a `while` loop", ast.Try: "`try`", ast.With: "`with`",
        ast.Expr: "an expression", ast.If: "an `if` statement", ast.Raise: "`raise`",
        ast.Assert: "`assert`", ast.Delete: "`del`", ast.Global: "`global`", ast.Nonlocal: "`nonlocal`",
        ast.Match: "`match`", ast.Import: "an import", ast.ImportFrom: "an import",
        ast.FunctionDef: "a function", ast.ClassDef: "a class",
    }
    return names.get(type(node), f"`{type(node).__name__}`")


_INSTEAD = {
    ast.Try: "a failure undoes the whole transaction, so nothing can be caught; check first, with `if`",
    ast.Match: "use if/elif",
    ast.FunctionDef: "define functions at module level",
    ast.Import: "import at the top of the file",
    ast.ImportFrom: "import at the top of the file",
}


def suggest(name: str, known: Iterable[str]) -> str | None:
    """A hint for a misspelt name."""
    close = difflib.get_close_matches(name, sorted(known), n=1)
    return f"did you mean `{close[0]}`?" if close else None


def always_returns(body: Sequence[ir.Stmt]) -> bool:
    """True if every path through ``body`` ends in ``return`` or ``raise``."""
    for s in body:
        if isinstance(s, (ir.Return, ir.Raise)):
            return True
        if isinstance(s, ir.If) and always_returns(s.then) and always_returns(s.else_):
            return True
    return False


def is_mutable(t: ValueType) -> bool:
    """True if Python can change a value of the type in place."""
    match t:
        case ListType() | ArrayType():
            return not t.is_bytes
        case OptionType():
            return is_mutable(t.item)
    return isinstance(t, StructType)


def type_name(p: ir.AccountParam) -> str:
    """The Suncoil type of an account parameter, without ``Mut``/``Init``."""
    if p.account is not None:
        return p.account.name
    names = {
        ir.AccountKind.SIGNER: "Payer" if p.payer else "Signer",
        ir.AccountKind.WALLET: "Wallet",
        ir.AccountKind.TOKEN_ACCOUNT: "TokenAccount",
        ir.AccountKind.MINT: "Mint",
        ir.AccountKind.PROGRAM: "Program",
        ir.AccountKind.ANY: "AnyAccount",
        ir.AccountKind.TRANSACTION: "Transaction",
    }
    return names.get(p.kind, p.kind.value)


def _is_pure(node: ast.expr) -> bool:
    """True if evaluating ``node`` twice is the same as evaluating it once."""
    return not any(isinstance(n, ast.Call) for n in ast.walk(node))


def byte_items(node: ast.expr) -> ast.List | None:
    """The list in ``bytes([...])``."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "bytes" \
            and len(node.args) == 1 and not node.keywords and isinstance(node.args[0], ast.List):
        return node.args[0]
    return None


@dataclass(frozen=True)
class Flow:
    """What has happened to accounts on the way to a statement."""

    withdrawn: str | None = None  # an account whose lamports were moved directly
    closed: frozenset[str] = frozenset()

    def merge(self, other: Flow) -> Flow:
        return Flow(self.withdrawn or other.withdrawn, self.closed | other.closed)


@dataclass
class Variable:
    type: ValueType
    fresh: bool = True  # False: a copy of a value stored elsewhere
    has_shared_parts: bool = False  # True: an item or field of it is such a copy
    changes: list[ast.expr] = field(default_factory=list)  # where its value is changed in place
    transaction: ir.AccountParam | None = None  # set: it is an instruction of the transaction, by its index


PlacePath = tuple[str, ...]
"""A variable or account field, then the fields and items inside it."""


def path_of(place: ir.Expr) -> PlacePath | None:
    """The path of a place; ``*`` is an item whose index is not constant."""
    match place:
        case ir.Local():
            return ("", place.name)
        case ir.FieldRef():
            return (place.account.name, place.field.name)
        case ir.StructField():
            base = path_of(place.base)
            return (*base, place.name) if base is not None else None
        case ir.Index():
            base = path_of(place.base)
            item = str(place.index.value) if isinstance(place.index, ir.IntConst) else "*"
            return (*base, item) if base is not None else None
        case ir.Unwrap():
            return path_of(place.value)
    return None


def is_inside(inner: PlacePath, outer: PlacePath) -> bool:
    """True if ``inner`` may be ``outer``, or a part of it."""
    return len(inner) >= len(outer) and all(a == b or "*" in (a, b) for a, b in zip(inner, outer))


# ---- The checker -----------------------------------------------------------


class BodyChecker:
    """Checks one body. ``accounts`` and ``args`` are the parameters in scope;
    ``returns`` is the return type (None: returns nothing)."""

    def __init__(
        self,
        fe: Frontend,
        accounts: list[ir.AccountParam],
        args: list[ir.DataParam],
        returns: ValueType | None = None,
        rest: ir.RestParam | None = None,
        is_instruction: bool = False,
    ) -> None:
        self.fe = fe
        self.diag = fe.diag
        self.accounts = {p.name: p for p in accounts}
        self.args = {p.name: p for p in args}
        self.returns = returns
        self.rest = rest
        self.is_instruction = is_instruction
        self.scopes: list[dict[str, Variable]] = []
        self.loop_depth = 0
        self.flow = Flow()
        # Effects, for callers and for the instruction's implicit accounts.
        self.programs: set[ir.AccountKind] = set()
        self.program_calls: list[ast.AST] = []
        self.withdraws = False
        self.replaces: set[PlacePath] = set()  # account fields that get a new value
        self.reads_bump = False  # of `self`
        self.returns_fresh = True
        self.iterated: list[PlacePath] = []  # lists that loops around this statement go over

    @property
    def calls_programs(self) -> bool:
        return bool(self.program_calls)

    def whole_body(self, fn: ast.FunctionDef) -> list[ir.Stmt]:
        body = self.block(fn.body, docstring_ok=True)
        if self.returns is not None and not always_returns(body) and not self.diag:
            self.diag.error("SC0416", f"`{fn.name}` must return a {self.returns} on every path", fn,
                            hint="add a `return` at the end")
        return body

    # ---- statements --------------------------------------------------------

    def block(self, stmts: list[ast.stmt], docstring_ok: bool = False) -> list[ir.Stmt]:
        accounts = dict(self.accounts)
        self.scopes.append({})
        out: list[ir.Stmt] = []
        for i, s in enumerate(stmts):
            if docstring_ok and i == 0 and is_docstring(s):
                continue
            r = self.stmt(s)
            if r is not None:
                out.append(r)
        self.scopes.pop()
        self.accounts = accounts
        return out

    def stmt(self, s: ast.stmt) -> ir.Stmt | None:
        span = Span.of(s)
        match s:
            case ast.Pass():
                return None
            case ast.Return():
                return self.return_(s)
            case ast.Expr():
                return self.expression_statement(s)
            case ast.If():
                return self.if_(s)
            case ast.While():
                return self.while_(s)
            case ast.For():
                return self.for_(s)
            case ast.Raise():
                return self.raise_(s)
            case ast.Assert():
                return self.require_condition(s.test, s.msg, s)
            case ast.Break() | ast.Continue():
                if self.loop_depth == 0:
                    self.diag.error("SC0101", f"`{ast.unparse(s)}` outside a loop", s)
                    return None
                return ir.Break(span) if isinstance(s, ast.Break) else ir.Continue(span)
            case ast.Assign():
                if len(s.targets) != 1 or not isinstance(s.targets[0], (ast.Name, ast.Attribute, ast.Subscript)):
                    self.diag.error("SC0101", "only single assignments like `x = ...` are supported", s)
                    return None
                return self.assign(s.targets[0], s.value, None, span)
            case ast.AnnAssign():
                if not isinstance(s.target, ast.Name) or s.value is None:
                    self.diag.error("SC0101", "annotated assignments need a variable and a value, e.g. `x: u64 = 0`", s)
                    return None
                t = self.fe.value_type(s.annotation)
                return self.assign(s.target, s.value, t, span) if t is not None else None
            case ast.AugAssign():
                return self.aug_assign(s)
        hint = _INSTEAD.get(type(s), "not supported in Suncoil programs")
        self.diag.error("SC0102", f"{describe(s)} is not supported", s, hint=hint)
        return None

    def return_(self, s: ast.Return) -> ir.Stmt | None:
        if self.returns is None:
            if s.value is not None:
                self.diag.error("SC0406", "a function annotated `-> None` cannot return a value", s.value,
                                hint="annotate the function with the type it returns")
                return None
            return ir.Return(None, Span.of(s))
        if s.value is None:
            self.diag.error("SC0406", f"`return` needs a value of type {self.returns}", s)
            return None
        value = self.expect(s.value, self.returns)
        if value is None:
            return None
        self.returns_fresh = self.returns_fresh and self.is_fresh(value)
        return ir.Return(value, Span.of(s))

    def if_(self, s: ast.If) -> ir.Stmt | None:
        cond = self.bool_expr(s.test)
        before = self.flow
        then = self.block(s.body)
        after_then = self.flow
        self.flow = before
        else_ = self.block(s.orelse)
        # A branch that returns does not reach the statements after the `if`.
        if always_returns(else_):
            self.flow = after_then
        elif not always_returns(then):
            self.flow = after_then.merge(self.flow)
        return ir.If(cond, then, else_, Span.of(s)) if cond is not None else None

    # ---- loops ----

    def while_(self, s: ast.While) -> ir.Stmt | None:
        self.no_loop_else(s)
        before, calls_before = self.flow, len(self.program_calls)
        cond = self.bool_expr(s.test)  # part of every round
        body = self.loop_body(s.body, before=before, calls_before=calls_before)
        return ir.While(cond, body, Span.of(s)) if cond is not None else None

    def for_(self, s: ast.For) -> ir.Stmt | None:
        self.no_loop_else(s)
        span = Span.of(s)
        if not isinstance(s.target, ast.Name):
            self.diag.error("SC0102", "a `for` loop needs one variable", s.target,
                            hint="for an index, loop over `range(len(items))`")
            return None
        name = s.target.id
        if not self.check_new_name(name, s.target):
            return None
        if isinstance(s.iter, ast.Call) and isinstance(s.iter.func, ast.Name) and s.iter.func.id == "range":
            return self.for_range(name, s.iter, s.body, span)
        if self.rest is not None and isinstance(s.iter, ast.Name) and s.iter.id == self.rest.name:
            account = self.rest_account(name, s.target)
            self.accounts[name] = account
            body = self.loop_body(s.body)
            del self.accounts[name]
            return ir.ForAccounts(account, self.rest, body, span)
        transaction = self.instructions_of(s.iter)
        if transaction is not None:
            count = ir.TransactionInfo("count", transaction, [], U64, span)
            body = self.loop_body(s.body, {name: Variable(U64, transaction=transaction)})
            return ir.ForRange(name, U64, ir.IntConst(0, U64, span), count, body, span)
        items = self.value(s.iter)
        if items is None:
            return None
        if not isinstance(items.type, (ListType, ArrayType)):
            self.diag.error("SC0305", f"cannot loop over {items.type}", s.iter, hint="loop over a list or `range(...)`")
            return None
        path = path_of(items)
        self.iterated += [path] if path is not None else []
        body = self.loop_body(s.body, {name: Variable(items.type.item, fresh=False)})
        self.iterated = self.iterated[:-1] if path is not None else self.iterated
        return ir.ForEach(name, items, items.type.item, body, span)

    def for_range(self, name: str, call: ast.Call, stmts: list[ast.stmt], span: Span) -> ir.Stmt | None:
        """``for i in range(stop)`` or ``for i in range(start, stop)``."""
        if len(call.args) not in (1, 2) or call.keywords:
            self.diag.error("SC0102", "only `range(stop)` and `range(start, stop)` are supported", call,
                            hint="use a `while` loop for other steps")
            return None
        stop_node = call.args[-1]
        start_node = call.args[0] if len(call.args) == 2 else stop_node
        start: Typed | None = self.expr(start_node) if len(call.args) == 2 else Literal(0, Span.of(call))
        stop = self.expr(stop_node)
        if start is None or stop is None:
            return None
        if isinstance(start, Literal) and isinstance(stop, Literal):
            t = U64 if start.value >= 0 and stop.value >= 0 else I64
            first, last = self.coerce(start, t, start_node), self.coerce(stop, t, stop_node)
        else:
            pair = self.unify(start, stop, call, "range", start_node, stop_node)
            if pair is None:
                return None
            first, last = pair
        if first is None or last is None:
            return None
        if not isinstance(first.type, IntType):
            self.diag.error("SC0305", f"range needs integers, not {first.type}", call)
            return None
        body = self.loop_body(stmts, {name: Variable(first.type)})
        return ir.ForRange(name, first.type, first, last, body, span)

    def no_loop_else(self, s: ast.While | ast.For) -> None:
        if s.orelse:
            self.diag.error("SC0102", "`else` after a loop is not supported", s.orelse[0])

    def loop_body(
        self, stmts: list[ast.stmt], variables: dict[str, Variable] | None = None,
        before: Flow | None = None, calls_before: int | None = None,
    ) -> list[ir.Stmt]:
        """``before`` and ``calls_before`` describe the start of a round, if
        that is not the body itself."""
        before = before or self.flow
        calls_before = len(self.program_calls) if calls_before is None else calls_before
        outside = [v for scope in self.scopes for v in scope.values() if v.fresh]
        changes_before = [len(v.changes) for v in outside]
        self.scopes.append(dict(variables or {}))
        self.loop_depth += 1
        body = self.block(stmts)
        self.loop_depth -= 1
        self.scopes.pop()
        if before.withdrawn is None and self.flow.withdrawn is not None:
            # The next round would call a program after this round's withdrawal.
            for node in self.program_calls[calls_before:]:
                self.check_order(node)
        for variable, count in zip(outside, changes_before):
            if not variable.fresh:
                # The next round would change what this round stored elsewhere.
                for change in variable.changes[count:]:
                    self.changes_copy(change)
        self.flow = before.merge(self.flow)
        return body

    def rest_account(self, name: str, node: ast.AST) -> ir.AccountParam:
        assert self.rest is not None
        return ir.AccountParam(name, ir.AccountKind.ANY, None, Span.of(node), writable=self.rest.writable)

    # ---- assignments ----

    def lookup(self, name: str) -> Variable | None:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return None

    def assign(self, target: ast.expr, value: ast.expr, ann: ValueType | None, span: Span) -> ir.Stmt | None:
        if not isinstance(target, ast.Name):
            place = self.place(target)
            if place is None:
                self.expr(value)  # still report errors on the right-hand side
                return None
            v = self.expect(value, place.type)
            if v is None:
                return None
            self.store_part(place, v)
            self.check_replaced(path_of(place), target)
            return ir.Assign(place, v, span)

        name = target.id
        existing = self.lookup(name)
        if existing is None and not self.check_new_name(name, target):
            return None
        if existing is not None and existing.transaction is not None:
            self.diag.error("SC0410", f"`{name}` is an instruction and cannot get a new value", target,
                            hint="use another name")
            return None
        if existing is not None:
            if ann is not None:
                self.diag.error("SC0203", f"`{name}` is already defined", target,
                                hint="annotate a variable only where it is first assigned")
                return None
            v = self.expect(value, existing.type)
            if v is None:
                return None
            existing.fresh = existing.fresh and self.is_fresh(v)
            existing.has_shared_parts = existing.has_shared_parts or self.has_shared_parts(v)
            self.share(v)
            self.check_replaced(("", name), target)
            return ir.Assign(ir.Local(name, existing.type, Span.of(target)), v, span)

        if self.rest is not None and isinstance(value, ast.Subscript) and isinstance(value.value, ast.Name) \
                and value.value.id == self.rest.name:
            index = self.index_value(value.slice)
            if index is None:
                return None
            account = self.rest_account(name, target)
            self.accounts[name] = account
            return ir.LetAccount(account, self.rest, index, span)
        if ann is None and self.gives_instruction(value):
            found = self.instruction(value)
            if found is None:
                return None
            self.scopes[-1][name] = Variable(U64, transaction=found[0])
            return ir.Let(name, U64, found[1], span)
        if ann is not None:
            v = self.expect(value, ann)
        else:
            typed = self.expr(value)
            if isinstance(typed, Literal):
                self.diag.error("SC0307", f"cannot infer the integer type of `{name}`", target,
                                hint=f"annotate it, e.g. `{name}: u64 = {ast.unparse(value)}`")
                return None
            v = typed
        if v is None:
            return None
        self.scopes[-1][name] = Variable(v.type, self.is_fresh(v), self.has_shared_parts(v))
        self.share(v)
        return ir.Let(name, v.type, v, span)

    def is_fresh(self, value: ir.Expr) -> bool:
        """False if Python would share a mutable value that is stored
        elsewhere, where the compiled program has a copy."""
        if not is_mutable(value.type):
            return True
        match value:
            case ir.Some():
                return self.is_fresh(value.value)
            case ir.IfExpr():
                return self.is_fresh(value.then) and self.is_fresh(value.else_)
            case ir.Call():
                return value.function.returns_fresh
            case ir.Local():
                variable = self.lookup(value.name)
                return variable is not None and variable.fresh
        return isinstance(value, _FRESH)

    def has_shared_parts(self, value: ir.Expr) -> bool:
        """True if a part of ``value`` is not fresh, or is a variable."""
        match value:
            case ir.Some():
                return self.has_shared_parts(value.value)
            case ir.IfExpr():
                return self.has_shared_parts(value.then) or self.has_shared_parts(value.else_)
            case ir.StructNew():
                return any(self.is_shared_part(v) for v in value.values)
            case ir.ListNew():
                return any(self.is_shared_part(v) for v in value.items)
            case ir.Local():
                variable = self.lookup(value.name)
                return variable is not None and variable.has_shared_parts
        return False

    def is_shared_part(self, value: ir.Expr) -> bool:
        is_named = isinstance(value, ir.Local) and is_mutable(value.type)
        return is_named or not self.is_fresh(value) or self.has_shared_parts(value)

    def store_part(self, place: ir.Expr, value: ir.Expr) -> None:
        """``value`` becomes a part of ``place``."""
        root = ir.root(place)
        variable = self.lookup(root.name) if isinstance(root, ir.Local) else None
        if variable is not None and self.is_shared_part(value):
            variable.has_shared_parts = True
        self.share(value)

    def share(self, value: ir.Expr) -> None:
        """Another place gets ``value``. Python would see later changes of a
        variable in both places; the compiled program has two copies."""
        match value:
            case ir.Local() if is_mutable(value.type):
                variable = self.lookup(value.name)
                assert variable is not None
                variable.fresh = False
            case ir.Some():
                self.share(value.value)
            case ir.IfExpr():
                self.share(value.then)
                self.share(value.else_)
            case ir.StructNew():
                for v in value.values:
                    self.share(v)
            case ir.ListNew():
                for v in value.items:
                    self.share(v)

    def changes_copy(self, node: ast.expr) -> None:
        root = node
        while isinstance(root, (ast.Attribute, ast.Subscript)):
            root = root.value
        self.diag.error("SC0411", f"`{ast.unparse(root)}` is a copy; changing it does not change the original", node,
                        hint="its value is also stored elsewhere: change that directly, e.g. "
                             "`poll.options[i].votes += 1`, or change the variable before storing it")

    def check_replaced(self, path: PlacePath | None, node: ast.AST) -> None:
        """Python would go on with the old list."""
        if path is None:
            return
        self.replaces.add(path)
        if any(is_inside(looped, path) for looped in self.iterated):
            self.diag.error("SC0420", f"`{'.'.join(p for p in path[:2] if p)}` gets a new value inside a loop over it",
                            node, hint="loop over a copy: assign the list to a variable before the loop")

    def check_new_name(self, name: str, target: ast.AST) -> bool:
        """Checks that ``name`` can be a new local variable."""
        if name in self.accounts or name in self.args or (self.rest is not None and name == self.rest.name):
            self.diag.error("SC0410", f"cannot assign to parameter `{name}`", target,
                            hint=f"parameters are read-only; copy it into a local, e.g. `n = {name}`"
                            if name in self.args else "parameters are read-only")
            return False
        if self.fe.is_global(name):
            self.diag.error("SC0410", f"cannot assign to `{name}`", target,
                            hint="the program already uses this name; choose another one")
            return False
        if self.lookup(name) is not None:
            self.diag.error("SC0203", f"`{name}` is already defined", target)
            return False
        return True

    def aug_assign(self, s: ast.AugAssign) -> ir.Stmt | None:
        op = _BINOPS.get(type(s.op))
        if op is None:
            self.diag.error("SC0302", f"operator `{_symbol(s.op)}=` is not supported", s,
                            hint="use //= for integer division" if isinstance(s.op, ast.Div) else None)
            return None
        current: ir.Place | None
        if isinstance(s.target, ast.Name):
            variable = self.lookup(s.target.id)
            if variable is None:
                if s.target.id in self.accounts or s.target.id in self.args:
                    self.check_new_name(s.target.id, s.target)
                else:
                    self.undefined(s.target)
                return None
            current = ir.Local(s.target.id, variable.type, Span.of(s.target))
        else:
            current = self.place(s.target)
        if current is None:
            self.expr(s.value)  # still report errors on the right-hand side
            return None
        if op is ir.BinOpKind.ADD and isinstance(current.type, (ListType, TextType)):
            added = self.extension(current.type, s.value)
            if added is None or not self.check_mutable(current, s.target):
                return None
            if isinstance(current.type, ListType) and is_mutable(current.type.item) and self.is_shared_part(added):
                self.store_part(current, added)
            if isinstance(current.type, ListType) and current.type.is_bytes:
                self.check_replaced(path_of(current), s.target)  # `+=` makes a new `bytes`
            return ir.Extend(current, added, Span.of(s))
        if not isinstance(current.type, IntType):
            self.diag.error("SC0302", f"`{_symbol(s.op)}=` needs an integer, not {current.type}", s.target)
            return None
        new = self.arithmetic(op, current, s.value, s)
        return ir.Assign(current, new, Span.of(s), augmented=True) if new is not None else None

    def extension(self, t: ListType | TextType, node: ast.expr) -> ir.Expr | None:
        """The value of ``items += value``: more items of the same type."""
        if isinstance(node, ast.List) and isinstance(t, ListType):
            return self.list_new(node, ArrayType(t.item, len(node.elts)))
        typed = self.value(node)
        if typed is None:
            return None
        value = self.plain(typed)
        assert not isinstance(value, Literal)
        same = isinstance(value.type, TextType) if isinstance(t, TextType) else (
            isinstance(value.type, (ListType, ArrayType)) and value.type.item == t.item)
        if not same:
            self.diag.error("SC0305", f"expected {t}, found {value.type}", node,
                            hint="add one item with `append(...)`" if isinstance(t, ListType) and not t.is_bytes
                            else None)
            return None
        return value

    def place(self, target: ast.expr) -> ir.Place | None:
        """A field or item that can be changed."""
        value = self.value(target)
        if value is None:
            return None
        if not isinstance(value, (ir.FieldRef, ir.StructField, ir.Index, ir.Local)):
            self.diag.error("SC0411", f"`{ast.unparse(target)}` cannot be assigned", target)
            return None
        if isinstance(value, ir.Index) and isinstance(value.base.type, (ListType, ArrayType)) \
                and value.base.type.is_bytes:
            self.diag.error("SC0411", "bytes cannot be changed in place", target,
                            hint="use `list[u8]` instead of `bytes` to change single items")
            return None
        container = value.base if isinstance(value, (ir.StructField, ir.Index)) else value
        return value if self.check_mutable(value, target, container) else None

    def check_mutable(self, place: ir.Expr, node: ast.expr, changed: ir.Expr | None = None) -> bool:
        """``changed`` is the object that changes, if not ``place`` itself:
        ``p`` in ``p.x = 1``."""
        text = ast.unparse(node)
        root = ir.root(place)
        if isinstance(root, ir.Local):
            variable = self.lookup(root.name)
            is_part = not isinstance(changed or place, ir.Local)
            is_copy = variable is not None and (not variable.fresh or (is_part and variable.has_shared_parts))
            if is_copy and is_mutable(root.type):
                self.changes_copy(node)
                return False
            if variable is not None:
                variable.changes.append(node)
            return True
        if not isinstance(root, ir.FieldRef):
            hint = f"copy it into a local first: `x = {root.param.name}`" if isinstance(root, ir.Arg) else None
            self.diag.error("SC0411", f"`{text}` cannot be changed", node, hint=hint)
            return False
        acct = root.account
        assert acct.account is not None
        if acct.is_self:
            acct.writable = True  # the method changes its account
        elif not acct.writable:
            self.diag.error("SC0411", f"cannot write to `{acct.name}`: it is read-only", node,
                            hint=f"declare the parameter as `{acct.name}: Mut[{acct.account.name}]`")
            return False
        if root.field.implicit:
            self.diag.error("SC0411", f"`{text}` cannot be assigned", node,
                            hint="the bump of a PDA is set automatically when the account is created")
            return False
        if root.field.name in acct.account.seed_fields() and not acct.init:
            self.diag.error("SC0414", f"cannot change `{text}`: it is a seed of the account's address", node,
                            hint=f"seed fields are set when the account is created (`Init[{acct.account.name}]`) "
                                 "and never change")
            return False
        return True

    # ---- calls as statements -----------------------------------------------

    def expression_statement(self, s: ast.Expr) -> ir.Stmt | None:
        call = s.value
        if not isinstance(call, ast.Call):
            self.diag.error("SC0101", "this expression has no effect", s,
                            hint="did you mean to assign it to a variable?")
            return None
        name = self.fe.resolve(call.func)
        if name == "require":
            return self.require(call)
        if name == "emit":
            return self.emit(call)
        if name in ACTIONS:
            return self.action(name, call)
        if isinstance(call.func, ast.Name) and call.func.id == "print" and not self.fe.visible("print"):
            return self.print_(call)
        if isinstance(call.func, ast.Attribute) and call.func.attr in ("append", "clear", "pop"):
            changed = self.list_change(call.func, call)
            if changed is not None or self.diag:
                return changed
        value = self.user_call(call)
        if value is not None:
            return ir.ExprStmt(value, Span.of(call))
        if self.is_unknown_call(call):
            self.unknown_call(call)
        return None

    def list_change(self, func: ast.Attribute, call: ast.Call) -> ir.Stmt | None:
        """``items.append(x)``, ``items.clear()``, ``items.pop()``"""
        if self.method_of(func) is not None:
            return None
        if func.attr == "pop":
            popped = self.pop(call)
            return ir.ExprStmt(popped, Span.of(call)) if popped is not None else None
        items = self.list_place(func)
        if items is None:
            return None
        bound = self.bind(call, func.attr, ["value"] if func.attr == "append" else [])
        if bound is None:
            return None
        if func.attr == "clear":
            return ir.Clear(items, Span.of(call))
        assert isinstance(items.type, ListType)
        value = self.expect(bound["value"], items.type.item)
        if value is None:
            return None
        self.store_part(items, value)
        return ir.Append(items, value, Span.of(call))

    def list_place(self, func: ast.Attribute) -> ir.Expr | None:
        items = self.value(func.value)
        if items is None:
            return None
        if not isinstance(items.type, ListType) or items.type.is_bytes:
            hint = "add bytes with `data += bytes([value])`; remove all with `data = b\"\"`" if isinstance(
                items.type, ListType) else None
            self.diag.error("SC0303", f"{items.type} has no `{func.attr}`", func,
                            hint=hint or "only lists with a `Max(...)` size can grow and shrink")
            return None
        return items if self.check_mutable(items, func.value) else None

    def pop(self, call: ast.Call) -> ir.Pop | None:
        assert isinstance(call.func, ast.Attribute)
        items = self.list_place(call.func)
        if items is None or self.bind(call, "pop", []) is None:
            return None
        assert isinstance(items.type, ListType)
        return ir.Pop(items, items.type.item, Span.of(call))

    def bind(
        self, call: ast.Call, what: str, params: Sequence[str], optional: Sequence[str] = (),
    ) -> dict[str, ast.expr] | None:
        """Match positional and keyword arguments to parameter names."""
        names = [*params, *optional]
        given: dict[str, ast.expr] = dict(zip(names, call.args))
        problem = None
        if len(call.args) > len(names):
            count = "one argument" if len(names) == 1 else f"{len(names) or 'no'} arguments"
            problem = f"takes {count}, {len(call.args)} given"
        for k in call.keywords:
            if k.arg is None or k.arg not in names:
                problem = f"has no parameter `{k.arg}`"
            elif k.arg in given:
                problem = f"got `{k.arg}` twice"
            else:
                given[k.arg] = k.value
        missing = [f"`{n}`" for n in params if n not in given]
        if problem is None and missing:
            problem = f"is missing {', '.join(missing)}"
        if problem is not None:
            usage = ", ".join([*params, *(f"{n}=..." for n in optional)])
            self.diag.error("SC0409", f"`{what}` {problem}", call, hint=f"usage: {what}({usage})")
            return None
        return given if self.check_argument_order(given, names) else None

    def check_argument_order(self, given: dict[str, ast.expr], names: Sequence[str]) -> bool:
        """Values are computed in the order of the parameters, and Python
        computes them as they are written. That matters if one changes
        something that another one reads."""
        computed = [n for n in given if not isinstance(given[n], (ast.Name, ast.Constant))]
        if computed == [n for n in names if n in computed] or not any(self.may_change(given[n]) for n in computed):
            return True
        self.diag.error("SC0409", "these arguments change something, so their order matters", given[computed[0]],
                        hint=f"write them in the order {', '.join(n for n in names if n in given)}, "
                             "or assign them to variables first")
        return False

    def may_change(self, node: ast.expr) -> bool:
        """True if evaluating ``node`` may change an account or a list."""
        for call in ast.walk(node):
            if not isinstance(call, ast.Call):
                continue
            info = self.called_function(call)
            if info is not None and info.state == "new":
                self.fe.check_function(info)
            is_pop = info is None and isinstance(call.func, ast.Attribute) and call.func.attr == "pop"
            if is_pop or (info is not None and info.function.has_effect):
                return True
        return False

    def require(self, call: ast.Call) -> ir.Stmt | None:
        if len(call.args) != 2 or call.keywords:
            self.diag.error("SC0409", "require takes a condition and a message", call,
                            hint='for example: require(amount > 0, "amount must be positive")')
            return None
        return self.require_condition(call.args[0], call.args[1], call)

    def require_condition(self, test: ast.expr, message: ast.expr | None, node: ast.AST) -> ir.Stmt | None:
        """``require(test, "message")`` and ``assert test, "message"``."""
        text = f"failed: {ast.unparse(test)}" if message is None else self.error_message(message)
        if text is None:
            return None
        cond = self.bool_expr(test)
        return ir.Require(cond, self.fe.error_for(text), Span.of(node)) if cond is not None else None

    def raise_(self, s: ast.Raise) -> ir.Stmt | None:
        """``raise ValueError("message")``, with any exception of Python."""
        call = s.exc
        is_valid = isinstance(call, ast.Call) and self.is_exception(call.func) and len(call.args) == 1 \
            and not call.keywords and s.cause is None
        if not is_valid:
            self.diag.error("SC0409", "raise takes an exception of Python with a message", s,
                            hint='for example: raise ValueError("the amount is too large")')
            return None
        assert isinstance(call, ast.Call)
        text = self.error_message(call.args[0])
        return ir.Raise(self.fe.error_for(text), Span.of(s)) if text is not None else None

    def is_exception(self, node: ast.expr) -> bool:
        if not isinstance(node, ast.Name) or self.fe.is_global(node.id):
            return False
        found = getattr(builtins, node.id, None)
        return isinstance(found, type) and issubclass(found, Exception)

    def error_message(self, node: ast.expr) -> str | None:
        """The text of an error. It is part of the program, and has a code."""
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            self.diag.error("SC0409", "the message of an error must be a string literal", node,
                            hint="to see values, print them first: print(f\"...\")")
            return None
        if not node.value:
            self.diag.error("SC0409", "the message of an error cannot be empty", node)
            return None
        return node.value

    def emit(self, call: ast.Call) -> ir.Stmt | None:
        event_call = call.args[0] if len(call.args) == 1 and not call.keywords else None
        name = event_call.func.id if isinstance(event_call, ast.Call) and isinstance(event_call.func, ast.Name) else ""
        event = self.fe.events.get(name) if self.fe.visible(name) else None
        if event is None or not isinstance(event_call, ast.Call):
            self.diag.error("SC0409", "emit takes one event", call,
                            hint="for example: emit(Deposited(amount=amount)), where Deposited is an @event class")
            return None
        values = self.field_values(event_call, name, [(f.name, f.type) for f in event.fields])
        return ir.Emit(event, values, Span.of(call)) if values is not None else None

    def field_values(
        self, call: ast.Call, name: str, fields: Sequence[tuple[str, ValueType]],
    ) -> list[ir.Expr] | None:
        """The values given to a @struct or @event class, in field order."""
        bound = self.bind(call, name, [n for n, _ in fields])
        if bound is None:
            return None
        values = [self.expect(bound[n], t) for n, t in fields]
        checked = [v for v in values if v is not None]
        return checked if len(checked) == len(values) else None

    def print_(self, call: ast.Call) -> ir.Stmt | None:
        """``print("text", value, f"text {value}")``: one line in the log."""
        if call.keywords:
            self.diag.error("SC0409", "print takes no keyword arguments in Suncoil programs", call)
            return None
        parts: list[str | ir.Expr] = []
        for i, arg in enumerate(call.args):
            if i > 0:
                parts.append(" ")
            for piece in arg.values if isinstance(arg, ast.JoinedStr) else [arg]:
                part = self.print_part(piece)
                if part is None:
                    return None
                parts.append(part)
        return ir.Print(parts, Span.of(call))

    def print_part(self, piece: ast.expr) -> str | ir.Expr | None:
        if isinstance(piece, ast.Constant) and isinstance(piece.value, str):
            return piece.value
        if isinstance(piece, ast.FormattedValue):
            if piece.conversion != -1 or piece.format_spec is not None:
                self.diag.error("SC0102", "format options are not supported", piece)
                return None
            piece = piece.value
        value = self.expr(piece)
        if value is None or isinstance(value, Literal):
            return str(value.value) if value is not None else None
        shown = value.type.item if isinstance(value.type, OptionType) else value.type
        if isinstance(shown, (StructType, ListType, OptionType)) or (isinstance(shown, ArrayType) and shown.item != U8):
            self.diag.error("SC0305", f"cannot print {value.type}", piece, hint="print its parts one by one")
            return None
        return value

    # ---- calls to the program's own functions ------------------------------

    def method_of(self, func: ast.Attribute) -> FunctionInfo | None:
        account = self.accounts.get(func.value.id) if isinstance(func.value, ast.Name) else None
        if account is None or account.account is None:
            return None
        return self.fe.methods.get((account.account.name, func.attr))

    def called_function(self, call: ast.Call) -> FunctionInfo | None:
        if isinstance(call.func, ast.Attribute):
            return self.method_of(call.func)
        if isinstance(call.func, ast.Name) and self.fe.visible(call.func.id):
            return self.fe.functions.get(call.func.id)
        return None

    def is_builtin(self, name: str) -> bool:
        """True unless the program gives the name another meaning."""
        return not self.fe.visible(name)

    def is_unknown_call(self, call: ast.Call) -> bool:
        return self.called_function(call) is None

    def unknown_call(self, node: ast.Call) -> None:
        text = ast.unparse(node.func)
        if text in FUNCTIONS:
            self.diag.error("SC0201", f"`{text}` is not imported", node, hint=f"add `from suncoil import {text}`")
        elif text in self.fe.instruction_names:
            self.diag.error("SC0102", f"`{text}` is an instruction and cannot be called from the program", node,
                            hint="move the shared code into a function without a decorator")
        else:
            known = [*self.fe.functions, *self.fe.module.imports, "print", "min", "max", "abs", "len", "bytes"]
            self.diag.error("SC0102", f"calling `{text}` is not supported", node,
                            hint=suggest(text, known)
                            or "programs can call their own functions, what `suncoil` provides, and "
                               "print, min, max, abs and len")

    def user_call(self, call: ast.Call) -> ir.Call | None:
        """A call to a function or method of the program. None if there is no
        such function, or after reporting an error."""
        info = self.called_function(call)
        if info is None:
            return None
        text = ast.unparse(call.func)
        if info.state == "checking":
            self.diag.error("SC0419", f"`{text}` calls itself", call,
                            hint="recursion is not supported, because Solana's call stack is small; use a loop")
            return None
        self.fe.check_function(info)
        function = info.function
        receiver: ir.AccountParam | None = None
        if function.self_ is not None:
            assert isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name)
            receiver = self.accounts[call.func.value.id]
            if not self.check_open(receiver, call) or not self.check_receiver(receiver, function, text, call):
                return None
        bound = self.bind(call, text, [p.name for p in function.params])
        if bound is None:
            return None
        args: list[ir.Expr | ir.AccountParam] = []
        for p in function.params:
            node = bound[p.name]
            arg = self.account_argument(p, node, text) if isinstance(p, ir.AccountParam) else self.expect(node, p.type)
            if arg is None:
                return None
            if isinstance(arg, ir.AccountParam) and arg.account is not None and (arg in args or arg is receiver):
                self.diag.error("SC0418", f"`{arg.name}` is passed to `{text}` twice", node)
                return None
            args.append(arg)
        self.take_over_effects(info, receiver, args, call)
        if info.calls_programs:
            self.calls_program(call, *function.programs)
        if info.withdraws:
            self.withdraws = True
            self.flow = self.flow.merge(Flow(withdrawn=text))
        return ir.Call(function, receiver, args, Span.of(call))

    def take_over_effects(
        self, info: FunctionInfo, receiver: ir.AccountParam | None, args: list[ir.Expr | ir.AccountParam], call: ast.Call,
    ) -> None:
        """What a function does to the fields of its accounts happens here to
        the accounts it gets."""
        accounts = {p.name: a.name for p, a in zip(info.function.params, args) if isinstance(a, ir.AccountParam)}
        if receiver is not None:
            accounts["self"] = receiver.name
            if info.reads_bump:
                self.read_bump(receiver, call)
        for account, *rest in info.replaces:
            if account in accounts:
                self.check_replaced((accounts[account], *rest), call)

    def read_bump(self, account: ir.AccountParam, node: ast.AST) -> None:
        if account.is_self:
            self.reads_bump = True
        elif account.init:
            self.diag.error("SC0418", f"the bump of `{account.name}` is not known before the instruction ends", node,
                            hint="the account is created then; use the bump in a later instruction")

    def check_receiver(self, receiver: ir.AccountParam, function: ir.Function, text: str, call: ast.Call) -> bool:
        """A method that changes its account needs a writable one."""
        assert function.self_ is not None and receiver.account is not None
        if not function.self_.writable:
            return True
        if receiver.is_self:
            receiver.writable = True
        elif not receiver.writable:
            self.diag.error("SC0411", f"`{text}` changes `{receiver.name}`, which is read-only", call,
                            hint=f"declare the parameter as `{receiver.name}: Mut[{receiver.account.name}]`")
            return False
        return True

    def account_argument(self, p: ir.AccountParam, node: ast.expr, text: str) -> ir.AccountParam | None:
        """An account passed on to a function parameter."""
        account = self.accounts.get(node.id) if isinstance(node, ast.Name) else None
        wanted = f"Mut[{type_name(p)}]" if p.writable and not p.payer else type_name(p)
        if account is None or account.is_self:
            self.diag.error("SC0418", f"`{p.name}` of {text} must be an account ({wanted})", node)
            return None
        if not self.check_open(account, node):
            return None
        same = account.kind is p.kind and account.account is p.account
        wallet = p.kind is ir.AccountKind.WALLET and account.kind is ir.AccountKind.SIGNER
        if not (same or wallet or p.kind is ir.AccountKind.ANY):
            self.diag.error("SC0418", f"`{p.name}` of {text} must be a {wanted}, not {type_name(account)}", node)
            return None
        if p.address is not None and p.address != account.address:
            self.diag.error("SC0418", f"`{p.name}` of {text} accepts only one address", node,
                            hint=f"declare `{account.name}` with the same `At(...)`")
            return None
        if account.init and account.account is not None and account.account.pda:
            self.diag.error("SC0418", f"`{account.name}` is created when the instruction ends and cannot be passed on",
                            node, hint="set its fields here, or with a method of its class")
            return None
        if account.account is not None and account.writable and p.account is None:
            # The function would work on the account's data, and the caller on its own copy.
            self.diag.error("SC0418", f"`{account.name}` cannot be passed as `{type_name(p)}`, because its data "
                                      "may have changed here", node,
                            hint=f"declare `{p.name}: Mut[{account.account.name}]`, or pass "
                                 f"`address_of({account.name})` if the address is enough")
            return None
        if p.writable and not account.writable:
            self.diag.error("SC0411", f"`{text}` changes `{account.name}`, which is read-only", node,
                            hint=f"declare the parameter as `{account.name}: {wanted}`")
            return None
        return account

    # ---- calls to other programs, lamports, closing ------------------------

    def calls_program(self, node: ast.AST, *programs: ir.AccountKind) -> None:
        """Record a call to another program. Solana compares balances at that
        point and rejects the call if lamports were moved directly before."""
        self.programs.update(programs)
        self.program_calls.append(node)
        self.check_order(node)

    def check_order(self, node: ast.AST) -> None:
        if self.flow.withdrawn is not None:
            self.diag.error("SC0415", f"this must come before lamports are taken out of `{self.flow.withdrawn}`", node,
                            hint="Solana rejects calls to other programs after a direct withdrawal; "
                                 "move transfers from signers, token calls and `invoke` up")

    def check_open(self, account: ir.AccountParam, node: ast.AST) -> bool:
        if account.name in self.flow.closed:
            self.diag.error("SC0417", f"`{account.name}` is already closed here", node)
            return False
        return True

    def action(self, name: str, call: ast.Call) -> ir.Stmt | None:
        shape: Action = ACTIONS[name]
        bound = self.bind(call, name, shape.params, shape.optional)
        if bound is None:
            return None
        errors_before = len(self.diag.items)
        handler: Callable[[str, dict[str, ast.expr], ast.Call], ir.Stmt | None] = {
            "transfer_lamports": self.transfer_lamports,
            "close_account": self.close_account,
            "create_token_account": self.create_token_account,
            "create_mint": self.create_mint,
            "invoke": self.invoke,
            "write": self.write,
            "resize": self.resize,
        }.get(name, self.token_call)
        result = handler(name, bound, call)
        assert result is not None or len(self.diag.items) > errors_before
        return result

    def account_of(
        self, action: str, role: str, node: ast.expr, kinds: Sequence[ir.AccountKind], wanted: str,
        writable: bool = True,
    ) -> ir.AccountParam | None:
        """The account passed as ``role`` of ``action``, checked for its kind."""
        account = self.accounts.get(node.id) if isinstance(node, ast.Name) else None
        if account is None or account.is_self:
            self.diag.error("SC0418", f"`{role}` of {action} must be an account parameter", node)
            return None
        if not self.check_open(account, node):
            return None
        if account.kind not in kinds:
            hint = "use transfer_tokens for tokens" if (
                action == "transfer_lamports" and account.kind is ir.AccountKind.TOKEN_ACCOUNT) else None
            self.diag.error("SC0418", f"`{role}` of {action} must be {wanted}, not a {type_name(account)}", node,
                            hint=hint)
            return None
        if writable and not account.writable:
            self.diag.error("SC0411", f"{action} changes `{account.name}`, which is read-only", node,
                            hint=f"declare the parameter as `{account.name}: Mut[{type_name(account)}]`")
            return None
        return account

    def authority(
        self, action: str, role: str, bound: dict[str, ast.expr], writable: bool = False,
    ) -> ir.Authority | None:
        """Who signs a call: a signer, an account of this program with stored
        seeds, or a PDA whose seeds are given with ``seeds=(...)``."""
        node = bound[role]
        any_kind = list(ir.AccountKind)
        account = self.account_of(action, role, node, any_kind, "an account", writable)
        if account is None:
            return None
        if "seeds" in bound:
            if account.account is not None or account.kind is ir.AccountKind.SIGNER:
                self.diag.error("SC0418", f"`{account.name}` does not need `seeds`", bound["seeds"],
                                hint="`seeds` is for PDAs without data, declared as `AnyAccount` or `Wallet`")
                return None
            seeds = self.seed_values(bound["seeds"])
            return ir.PdaAuthority(account, seeds) if seeds is not None else None
        if account.kind is ir.AccountKind.SIGNER:
            return account
        if account.account is not None and account.account.pda and not account.init:
            return account
        self.diag.error("SC0418", f"`{account.name}` cannot authorize {action}", node,
                        hint="it must be a signer, an account of this program that has `seeds()` and already exists, "
                             "or a PDA with `seeds=(...)`")
        return None

    def seed_values(self, node: ast.expr) -> list[ir.Expr] | None:
        if not isinstance(node, ast.Tuple):
            self.diag.error("SC0413", "seeds must be a tuple", node, hint='for example: seeds=("vault", owner.key)')
            return None
        return self.seed_list(node.elts, node)

    def seed_list(self, nodes: list[ast.expr], node: ast.AST) -> list[ir.Expr] | None:
        if len(nodes) > ir.MAX_SEEDS:
            self.diag.error("SC0413", f"too many seeds: {len(nodes)} (at most {ir.MAX_SEEDS})", node)
            return None
        seeds: list[ir.Expr] = []
        for e in nodes:
            value = self.typed_value(e, "an integer seed")
            if value is None:
                return None
            size = ir.seed_size(value.type)
            if size is None or size > ir.MAX_SEED_LEN:
                self.diag.error("SC0413", f"a seed can be at most {ir.MAX_SEED_LEN} bytes; this is a {value.type}", e)
                return None
            seeds.append(value)
        return seeds

    def typed_value(self, node: ast.expr, what: str) -> ir.Expr | None:
        """A value to encode as bytes; bare integers have no width."""
        value = self.expr(node)
        if isinstance(value, Literal):
            self.diag.error("SC0413", f"{what} needs a type", node,
                            hint=f"give its width, e.g. `u8({ast.unparse(node)})`; its little-endian bytes are used")
            return None
        return value

    def constant_seed(self, node: ast.expr) -> bytes | None:
        """The bytes of a constant in ``seeds()`` of an account class."""
        is_constant = isinstance(node, (ast.Constant, ast.Name)) or (
            isinstance(node, ast.Call) and (self.fe.resolve(node.func) or "") in {*INT_TYPES, "Address"})
        value = self.typed_value(node, "an integer seed") if is_constant else None
        data: bytes | None = None
        match value:
            case ir.IntConst():
                data = value.value.to_bytes(value.type.size, "little", signed=value.type.signed)
            case ir.TextConst():
                data = value.value.encode()
            case ir.BytesConst() | ir.AddressConst():
                data = value.value
        if data is None:
            if not is_constant or value is not None:
                self.diag.error("SC0413", f"`{ast.unparse(node)}` cannot be a seed", node,
                                hint="a seed is text, bytes, a typed constant such as `u8(1)`, "
                                     "or a field of the account, e.g. `self.owner`")
            return None
        if len(data) > ir.MAX_SEED_LEN:
            self.diag.error("SC0413", f"a seed can be at most {ir.MAX_SEED_LEN} bytes; this one is {len(data)}", node)
            return None
        return data

    def transfer_lamports(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        kinds = ir.AccountKind
        amount = self.expect(bound["amount"], U64)
        source_node = bound["source"]
        named = self.accounts.get(source_node.id) if isinstance(source_node, ast.Name) else None
        source: ir.Authority | None
        if named is not None and named.account is not None and "seeds" not in bound:
            source = self.account_of(name, "source", source_node, [kinds.PROGRAM_ACCOUNT], "", writable=True)
            if named.init:
                self.diag.error("SC0418", f"`{named.name}` is created by this instruction and cannot be the source",
                                source_node)
                return None
        else:
            source = self.authority(name, "source", bound, writable=True)
        holders = [kinds.SIGNER, kinds.WALLET, kinds.PROGRAM_ACCOUNT, kinds.ANY]
        target = self.account_of(name, "target", bound["target"], holders, "a signer, wallet or account")
        if amount is None or source is None or target is None:
            return None
        if isinstance(source, ir.AccountParam) and source.account is not None:
            self.withdraws = True
            self.flow = self.flow.merge(Flow(withdrawn=source.name))
        else:
            self.calls_program(call, kinds.SYSTEM_PROGRAM)
        return ir.TransferLamports(source, target, amount, Span.of(call))

    def close_account(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        kinds = ir.AccountKind
        if not self.is_instruction or self.loop_depth > 0:
            self.diag.error("SC0417", "close_account can only be used directly in an instruction, outside loops", call)
            return None
        account = self.account_of(name, "account", bound["account"], [kinds.PROGRAM_ACCOUNT],
                                  "an account of this program")
        holders = [kinds.SIGNER, kinds.WALLET, kinds.PROGRAM_ACCOUNT, kinds.ANY]
        target = self.account_of(name, "target", bound["target"], holders, "a signer, wallet or account")
        if account is None or target is None:
            return None
        if account.init or account is target:
            self.diag.error("SC0418", f"`{account.name}` cannot be closed here", call,
                            hint="it is created by this instruction" if account.init else "send the rent elsewhere")
            return None
        self.withdraws = True
        self.flow = self.flow.merge(Flow(account.name, frozenset({account.name})))
        return ir.CloseAccount(account, target, Span.of(call))

    def token_call(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        """transfer_tokens, mint_tokens, burn_tokens, close_token_account"""
        kinds = ir.AccountKind
        amount: ir.Expr | None = None
        if "amount" in bound:
            amount = self.expect(bound["amount"], U64)
            if amount is None:
                return None
        accounts: list[ir.AccountParam] = []
        mint: ir.AccountParam | None = None
        for role in bound:
            node = bound[role]
            allowed, wanted, writable = [kinds.TOKEN_ACCOUNT], "a TokenAccount", True
            if role in ("authority", "amount", "seeds"):
                continue
            if role == "mint":
                allowed, wanted, writable = [kinds.MINT], "a Mint", name != "transfer_tokens"
            elif role == "target" and name == "close_token_account":
                allowed = [kinds.SIGNER, kinds.WALLET, kinds.PROGRAM_ACCOUNT, kinds.ANY]
                wanted = "a signer, wallet or account"
            elif role == "target":
                # An account created by create_token_account in this instruction.
                allowed = [kinds.TOKEN_ACCOUNT, kinds.ANY]
            account = self.account_of(name, role, node, allowed, wanted, writable)
            if account is None:
                return None
            if role == "mint" and name == "transfer_tokens":
                mint = account
            else:
                accounts.append(account)
        authority = self.authority(name, "authority", bound)
        if authority is None:
            return None
        self.calls_program(call, kinds.TOKEN_PROGRAM)
        short = {"transfer_tokens": "transfer", "mint_tokens": "mint", "burn_tokens": "burn"}.get(name, "close")
        order = [p for p in ACTIONS[name].params if p in bound and p not in ("authority", "amount")]
        by_role = dict(zip([r for r in bound if r in order], accounts))
        first, second = (by_role[role] for role in order)
        return ir.TokenCall(short, (first, second), authority, amount, mint, Span.of(call))

    def create_token_account(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        kinds = ir.AccountKind
        payer = self.account_of(name, "payer", bound["payer"], [kinds.SIGNER], "a Payer")
        account = self.account_of(name, "account", bound["account"], [kinds.ANY, kinds.TOKEN_ACCOUNT],
                                  "a Mut[AnyAccount]")
        owner = self.account_of(name, "owner", bound["owner"], list(kinds), "an account", writable=False)
        mint = self.account_of(name, "mint", bound["mint"], [kinds.MINT, kinds.ANY, kinds.SIGNER], "a Mint",
                               writable=False)
        if payer is None or account is None or owner is None or mint is None:
            return None
        self.calls_program(call, kinds.SYSTEM_PROGRAM, kinds.TOKEN_PROGRAM, kinds.ASSOCIATED_TOKEN_PROGRAM)
        return ir.CreateTokenAccount(payer, account, owner, mint, Span.of(call))

    def create_mint(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        kinds = ir.AccountKind
        payer = self.account_of(name, "payer", bound["payer"], [kinds.SIGNER], "a Payer")
        mint = self.authority(name, "mint", bound, writable=True)
        authority = self.expect(bound["authority"], ADDRESS)
        decimals = self.expect(bound["decimals"], U8)
        if payer is None or mint is None or authority is None or decimals is None:
            return None
        self.calls_program(call, kinds.SYSTEM_PROGRAM, kinds.TOKEN_PROGRAM)
        return ir.CreateMint(payer, mint, authority, decimals, Span.of(call))

    def invoke(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        """``invoke(program, accounts=[...], data=(...), authority=..., seeds=(...))``"""
        program = self.account_of(name, "program", bound["program"], [ir.AccountKind.PROGRAM], "a Program",
                                  writable=False)
        authority = self.authority(name, "authority", bound) if "authority" in bound else None
        if "seeds" in bound and "authority" not in bound:
            self.diag.error("SC0409", "`seeds` needs `authority`: the account that signs", bound["seeds"])
        if program is None or (authority is None and ("authority" in bound or "seeds" in bound)):
            return None
        signer = authority.account if isinstance(authority, ir.PdaAuthority) else authority
        nodes = bound["accounts"]
        if not isinstance(nodes, (ast.List, ast.Tuple)):
            self.diag.error("SC0409", "`accounts` must be a list of accounts", nodes,
                            hint="for example: accounts=[source, target, readonly(owner)]")
            return None
        accounts: list[tuple[ir.AccountParam, bool, bool]] = []
        rest: ir.RestParam | None = None
        for i, node in enumerate(nodes.elts):
            if isinstance(node, ast.Starred) and self.rest is not None and isinstance(node.value, ast.Name) \
                    and node.value.id == self.rest.name and i == len(nodes.elts) - 1:
                rest = self.rest
                continue
            passed = self.passed_account(node, signer)
            if passed is None:
                return None
            accounts.append(passed)
        if signer is not None and rest is None and not any(account is signer for account, _, _ in accounts):
            self.diag.error("SC0418", f"`{signer.name}` signs the call but is not in `accounts`", call)
            return None
        data_node = bound["data"]
        parts = data_node.elts if isinstance(data_node, ast.Tuple) else [data_node]
        data = self.encoded_values(parts, call)
        if data is None:
            return None
        self.calls_program(call)
        return ir.Invoke(program, accounts, rest, data, authority, Span.of(call))

    def passed_account(
        self, node: ast.expr, signer: ir.AccountParam | None,
    ) -> tuple[ir.AccountParam, bool, bool] | None:
        """(account, writable, signer): the rights its type gives, or none
        with ``readonly(account)``."""
        inner = node
        read_only = isinstance(node, ast.Call) and self.fe.resolve(node.func) == "readonly" and len(node.args) == 1
        if read_only and isinstance(node, ast.Call):
            inner = node.args[0]
        account = self.account_of("invoke", "accounts", inner, list(ir.AccountKind), "an account", writable=False)
        if account is None:
            return None
        if account.init and account.account is not None and account.account.pda:
            self.diag.error("SC0418", f"`{account.name}` is created when the instruction ends and cannot be passed on",
                            node)
            return None
        if read_only:
            return account, False, account is signer
        return account, account.writable, account.kind is ir.AccountKind.SIGNER or account is signer

    def encoded_values(self, nodes: list[ast.expr], where: ast.AST) -> list[tuple[ir.Expr, bool]] | None:
        """Values written one after another, for ``invoke`` data."""
        data: list[tuple[ir.Expr, bool]] = []
        for node in nodes:
            is_raw = isinstance(node, ast.Call) and self.fe.resolve(node.func) == "raw" and len(node.args) == 1
            inner = node.args[0] if is_raw and isinstance(node, ast.Call) else node
            value = self.typed_value(inner, "an integer here")
            if value is None:
                return None
            data.append((value, is_raw))
        return data if self.check_buffer([value for value, _ in data], where) else None

    def check_buffer(self, values: list[ir.Expr], where: ast.AST) -> bool:
        size = sum(v.type.size for v in values)
        if size > MAX_BUFFER:
            self.diag.error("SC0404", f"this data can need {size} bytes; at most {MAX_BUFFER} are supported", where)
            return False
        return True

    def write(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        account = self.account_of(name, "account", bound["account"], [ir.AccountKind.ANY], "a Mut[AnyAccount]")
        offset = self.expect(bound["offset"], U64)
        value = self.typed_value(bound["value"], "an integer here")
        if account is None or offset is None or value is None or not self.check_buffer([value], call):
            return None
        return ir.WriteData(account, offset, value, Span.of(call))

    def resize(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        account = self.account_of(name, "account", bound["account"], [ir.AccountKind.ANY], "a Mut[AnyAccount]")
        size = self.expect(bound["size"], U64)
        return ir.ResizeData(account, size, Span.of(call)) if account is not None and size is not None else None

    # ---- expressions -------------------------------------------------------

    def bool_expr(self, node: ast.expr) -> ir.Expr | None:
        return self.expect(node, BOOL)

    def value(self, node: ast.expr) -> ir.Expr | None:
        """An expression that is not a bare integer literal."""
        typed = self.expr(node)
        if isinstance(typed, Literal):
            self.diag.error("SC0307", f"cannot infer the integer type of `{ast.unparse(node)}`", node,
                            hint=f"write e.g. `u64({ast.unparse(node)})`")
            return None
        return typed

    def expect(self, node: ast.expr, t: ValueType) -> ir.Expr | None:
        """Check ``node`` and give it type ``t`` (literals adapt)."""
        span = Span.of(node)
        plain = t.item if isinstance(t, OptionType) else t
        if isinstance(node, ast.IfExp):
            # The expected type flows into both branches: `x: u8 = 1 if c else 2`.
            cond = self.bool_expr(node.test)
            then, else_ = self.expect(node.body, t), self.expect(node.orelse, t)
            if cond is None or then is None or else_ is None:
                return None
            return ir.IfExpr(cond, then, else_, t, span)
        if isinstance(node, ast.Constant) and node.value is None and isinstance(t, OptionType):
            return ir.NoneConst(t, span)
        items = byte_items(node) if self.is_builtin("bytes") else None
        if isinstance(node, ast.List):
            items = node
        if items is not None and isinstance(plain, (ListType, ArrayType)):
            new = self.list_new(items, plain)
            return self.coerce(new, t, node) if new is not None else None
        typed = self.expr(node)
        return self.coerce(typed, t, node) if typed is not None else None

    def list_new(self, node: ast.List, t: ListType | ArrayType) -> ir.Expr | None:
        limit = t.max if isinstance(t, ListType) else t.count
        if len(node.elts) > limit or (isinstance(t, ArrayType) and len(node.elts) != limit):
            self.diag.error("SC0306", f"{len(node.elts)} items do not fit {t}", node)
            return None
        items = [self.expect(e, t.item) for e in node.elts]
        checked = [i for i in items if i is not None]
        return ir.ListNew(t, checked, Span.of(node)) if len(checked) == len(items) else None

    def coerce(self, typed: Typed, t: ValueType, node: ast.AST) -> ir.Expr | None:
        if isinstance(typed, Literal):
            if isinstance(t, OptionType):
                inner = self.coerce(typed, t.item, node)
                return ir.Some(inner, t, typed.span) if inner is not None else None
            if not isinstance(t, IntType):
                self.diag.error("SC0305", f"expected {t}, found an integer", node)
                return None
            if not t.fits(typed.value):
                self.diag.error("SC0306", f"{typed.value} does not fit in {t} ({t.min}..={t.max})", node)
                return None
            return ir.IntConst(typed.value, t, typed.span)
        if typed.type == t:
            return typed
        if isinstance(t, OptionType):
            inner = self.coerce(typed, t.item, node)
            return ir.Some(inner, t, typed.span) if inner is not None else None
        if isinstance(typed.type, OptionType) and typed.type.item == t:
            return ir.Unwrap(typed, t, typed.span)
        if isinstance(typed, ir.TextConst) and isinstance(t, TextType):
            if typed.type.max > t.max:
                self.diag.error("SC0306", f"this text has {typed.type.max} bytes; {t} is expected", node)
                return None
            return ir.TextConst(typed.value, t, typed.span)
        if isinstance(typed, ir.BytesConst) and isinstance(t, ListType) and t.item == U8 and len(typed.value) <= t.max:
            return ir.BytesConst(typed.value, t, typed.span)
        hint = f"convert explicitly: {t}({ast.unparse(node)})" if (
            isinstance(t, IntType) and isinstance(typed.type, IntType)) else None
        self.diag.error("SC0305", f"expected {t}, found {typed.type}", node, hint=hint)
        return None

    def plain(self, typed: Typed) -> Typed:
        """``T | None`` where a ``T`` is needed: None aborts."""
        if not isinstance(typed, Literal) and isinstance(typed.type, OptionType):
            return ir.Unwrap(typed, typed.type.item, typed.span)
        return typed

    def expr(self, node: ast.expr) -> Typed | None:
        span = Span.of(node)
        match node:
            case ast.Constant():
                return self.constant(node)
            case ast.Name():
                return self.name(node)
            case ast.Attribute():
                return self.attribute(node)
            case ast.Subscript():
                return self.subscript(node)
            case ast.BinOp():
                return self.binop(node)
            case ast.UnaryOp():
                return self.unary(node)
            case ast.Compare():
                return self.compare(node)
            case ast.BoolOp():
                values = [self.bool_expr(v) for v in node.values]
                checked = [v for v in values if v is not None]
                if len(checked) != len(values):
                    return None
                return ir.BoolOp("and" if isinstance(node.op, ast.And) else "or", checked, span)
            case ast.IfExp():
                return self.if_expr(node)
            case ast.Call():
                return self.call(node)
            case ast.List():
                self.diag.error("SC0307", "cannot infer the type of this list", node,
                                hint="annotate the variable, e.g. `items: Annotated[list[u64], Max(10)] = [...]`")
                return None
        self.diag.error("SC0102", f"`{ast.unparse(node)}` is not supported", node)
        return None

    def constant(self, node: ast.Constant) -> Typed | None:
        span = Span.of(node)
        v = node.value
        match v:
            case bool():
                return ir.BoolConst(v, span)
            case int():
                return self.literal(v, node)
            case str():
                return ir.TextConst(v, TextType(len(v.encode())), span)
            case bytes():
                return ir.BytesConst(v, ArrayType(U8, len(v), is_bytes=True), span)
            case float():
                self.diag.error("SC0303", "floating-point numbers are not supported", node,
                                hint="use integers, e.g. amounts in the smallest unit")
            case None:
                self.diag.error("SC0305", "None is only possible where the type is `T | None`", node)
            case _:
                self.diag.error("SC0304", f"`{ast.unparse(node)}` is not supported here", node)
        return None

    def name(self, node: ast.Name) -> Typed | None:
        span = Span.of(node)
        variable = self.lookup(node.id)
        if variable is not None and variable.transaction is not None:
            self.diag.error("SC0412", f"`{node.id}` is an instruction, not a value", node,
                            hint=f"use `{node.id}.program`, `{node.id}.accounts` or `{node.id}.calls(...)`")
            return None
        if variable is not None:
            return ir.Local(node.id, variable.type, span)
        if node.id in self.args:
            return ir.Arg(self.args[node.id], span)
        if node.id in self.accounts:
            p = self.accounts[node.id]
            hint = f"use `{node.id}.key` for its address"
            if p.account is not None:
                hint = f"use one of its fields, or `address_of({node.id})` for its address"
            self.diag.error("SC0412", f"account `{node.id}` cannot be used as a value", node, hint=hint)
            return None
        if self.fe.visible(node.id) and node.id in self.fe.constants:
            return replace(self.fe.constants[node.id], span=span)
        library_name = self.fe.resolve(node)
        if library_name in ADDRESSES:
            return ir.AddressConst(ADDRESSES[library_name], span)
        if self.fe.is_global(node.id) or (self.rest is not None and node.id == self.rest.name):
            self.diag.error("SC0412", f"`{node.id}` cannot be used as a value", node)
            return None
        self.undefined(node)
        return None

    def undefined(self, node: ast.Name) -> None:
        known = [*self.accounts, *self.args, *(n for scope in self.scopes for n in scope), *self.fe.module.names]
        hint = f"add `from suncoil import {node.id}`" if node.id in SUNCOIL_NAMES else suggest(node.id, known)
        self.diag.error("SC0201", f"`{node.id}` is not defined", node, hint=hint)

    def attribute(self, node: ast.Attribute) -> ir.Expr | None:
        span = Span.of(node)
        base = node.value
        if isinstance(base, ast.Name) and base.id in self.fe.enums and self.fe.visible(base.id):
            enum = self.fe.enums[base.id]
            if node.attr not in enum.variants:
                self.diag.error("SC0303", f"`{enum}` has no variant `{node.attr}`", node,
                                hint=suggest(node.attr, enum.variants) or f"variants: {', '.join(enum.variants)}")
                return None
            return ir.EnumConst(node.attr, enum, span)
        if isinstance(base, ast.Name) and base.id in self.accounts:
            return self.account_attribute(self.accounts[base.id], node)
        if self.gives_instruction(base):
            return self.instruction_attribute(node)
        value = self.value(base)
        if value is None:
            return None
        unwrapped = self.plain(value)
        assert not isinstance(unwrapped, Literal)
        t = unwrapped.type
        field_type = t.field(node.attr) if isinstance(t, StructType) else None
        if field_type is None:
            fields = [n for n, _ in t.fields] if isinstance(t, StructType) else []
            self.diag.error("SC0303", f"`{ast.unparse(base)}` ({t}) has no attribute `{node.attr}`", node,
                            hint=suggest(node.attr, fields) or (f"fields: {', '.join(fields)}" if fields else None))
            return None
        return ir.StructField(unwrapped, node.attr, field_type, span)

    def account_attribute(self, p: ir.AccountParam, node: ast.Attribute) -> ir.Expr | None:
        span = Span.of(node)
        if p.account is None:
            if node.attr == "key":
                return ir.KeyRef(p, span)
            token_fields = _TOKEN_FIELDS.get(p.kind, {})
            if node.attr in token_fields:
                return ir.TokenField(p, node.attr, token_fields[node.attr], span)
            if p.kind is ir.AccountKind.TRANSACTION:
                return self.transaction_attribute(p, node)
            self.diag.error("SC0303", f"a {type_name(p)} has no attribute `{node.attr}`", node,
                            hint=f"attributes: {', '.join(['key', *token_fields])}")
            return None
        if not self.check_open(p, node):
            return None
        fld = p.account.field(node.attr)
        if fld is not None and fld.implicit and isinstance(node.ctx, ast.Load):
            self.read_bump(p, node)
        if fld is not None:
            return ir.FieldRef(p, fld, span)
        names = [f.name for f in p.account.fields]
        hint = suggest(node.attr, names) or f"fields: {', '.join(names) or 'none'}"
        if node.attr == "key":
            hint = f"use `address_of({p.name})` for its address"
        if (p.account.name, node.attr) in self.fe.methods:
            hint = f"`{node.attr}` is a method; call it with `{ast.unparse(node)}(...)`"
        self.diag.error("SC0303", f"`{p.account.name}` has no field `{node.attr}`", node, hint=hint)
        return None

    def subscript(self, node: ast.Subscript) -> ir.Expr | None:
        if self.rest is not None and isinstance(node.value, ast.Name) and node.value.id == self.rest.name:
            self.diag.error("SC0412", "an account cannot be used as a value", node,
                            hint=f"give it a name first: `account = {ast.unparse(node)}`")
            return None
        if self.instructions_of(node.value) is not None:
            self.diag.error("SC0412", "an instruction cannot be used as a value", node,
                            hint=f"use `{ast.unparse(node)}.program`, `.accounts` or `.calls(...)`")
            return None
        if isinstance(node.value, ast.Attribute) and self.gives_instruction(node.value.value) \
                and node.value.attr == "accounts":
            return self.instruction_account(node.value.value, node)
        items = self.value(node.value)
        if items is None:
            return None
        unwrapped = self.plain(items)
        assert not isinstance(unwrapped, Literal)
        if not isinstance(unwrapped.type, (ListType, ArrayType)):
            self.diag.error("SC0303", f"{unwrapped.type} has no items", node)
            return None
        index = self.index_value(node.slice)
        if index is None:
            return None
        if isinstance(index, ir.IntConst) and isinstance(unwrapped.type, ArrayType) \
                and index.value >= unwrapped.type.count:
            self.diag.error("SC0306", f"index {index.value} is out of range for {unwrapped.type}", node.slice)
            return None
        return ir.Index(unwrapped, index, unwrapped.type.item, Span.of(node))

    def index_value(self, node: ast.expr) -> ir.Expr | None:
        if isinstance(node, ast.Slice):
            self.diag.error("SC0102", "slices are not supported", node, hint="use a loop over the indexes")
            return None
        index = self.expr(node)
        if index is None:
            return None
        if isinstance(index, Literal) and index.value >= 0:
            return self.coerce(index, U64, node)
        if isinstance(index, Literal) or not isinstance(index.type, IntType) or index.type.signed:
            self.diag.error("SC0305", "an index must be an unsigned integer", node,
                            hint="for the last item use `items[len(items) - 1]`")
            return None
        return index

    # ---- operators ----

    def unify(
        self, a: Typed, b: Typed, node: ast.AST, what: str, na: ast.AST, nb: ast.AST,
    ) -> tuple[ir.Expr, ir.Expr] | None:
        """Bring two operands to one type; literals adapt to the other side."""
        a_adapts = isinstance(a, (Literal, ir.TextConst, ir.BytesConst))
        b_adapts = isinstance(b, (Literal, ir.TextConst, ir.BytesConst))
        if a_adapts and not isinstance(b, Literal) and not b_adapts:
            fitted = self.coerce(a, b.type, na)
            return (fitted, b) if fitted is not None else None
        if b_adapts and not isinstance(a, Literal) and not a_adapts:
            fitted = self.coerce(b, a.type, nb)
            return (a, fitted) if fitted is not None else None
        if isinstance(a, Literal) or isinstance(b, Literal):
            self.diag.error("SC0305", f"cannot combine these values in `{what}`", node)
            return None
        if a.type == b.type:
            return a, b
        hint = None
        if isinstance(a.type, IntType) and isinstance(b.type, IntType):
            wide, narrow = (a.type, nb) if a.type.bits >= b.type.bits else (b.type, na)
            hint = f"convert explicitly, e.g. {wide}({ast.unparse(narrow)})"
        self.diag.error("SC0302", f"cannot combine {a.type} and {b.type} in `{what}`", node, hint=hint)
        return None

    def binop(self, node: ast.BinOp) -> Typed | None:
        op = _BINOPS.get(type(node.op))
        if op is None:
            hint = "use // for integer division" if isinstance(node.op, ast.Div) else None
            self.diag.error("SC0302", f"operator `{_symbol(node.op)}` is not supported", node, hint=hint)
            return None
        left = self.expr(node.left)
        if left is None:
            self.expr(node.right)  # still report errors on the right-hand side
            return None
        return self.arithmetic(op, left, node.right, node, node.left)

    def arithmetic(
        self, op: ir.BinOpKind, left: Typed, right_node: ast.expr, node: ast.AST, left_node: ast.expr | None = None,
    ) -> ir.Expr | None:
        """``left op right``. The result is a ``Literal`` if both sides are;
        callers that pass a typed ``left`` get an ``ir.Expr``."""
        right = self.expr(right_node)
        if right is None:
            return None
        left, right = self.plain(left), self.plain(right)
        if op in _COUNT_OPS:
            return self.power_or_shift(op, left, right, right_node, node)
        if isinstance(left, Literal) and isinstance(right, Literal):
            return self.fold(op, left.value, right.value, None, node)
        pair = self.unify(left, right, node, op.value, left_node or node, right_node)
        if pair is None:
            return None
        l, r = pair
        if not isinstance(l.type, IntType):
            self.diag.error("SC0302", f"`{op.value}` needs integers, not {l.type}", node)
            return None
        if isinstance(l, ir.IntConst) and isinstance(r, ir.IntConst):
            return self.fold(op, l.value, r.value, l.type, node)
        return ir.BinOp(op, l, r, l.type, Span.of(node))

    def power_or_shift(
        self, op: ir.BinOpKind, left: Typed, right: Typed, right_node: ast.expr, node: ast.AST,
    ) -> ir.Expr | None:
        count = right.value if isinstance(right, (Literal, ir.IntConst)) else None
        if count is not None and not 0 <= count <= 256:
            self.diag.error("SC0306", f"the right side of `{op.value}` must be between 0 and 256", right_node)
            return None
        if count is not None and isinstance(left, (Literal, ir.IntConst)):
            return self.fold(op, left.value, count, left.type if isinstance(left, ir.IntConst) else None, node)
        if isinstance(left, Literal):
            self.diag.error("SC0307", f"cannot infer the integer type of `{op.value}`", node,
                            hint=f"give the left side a type, e.g. `u64({left.value})`")
            return None
        if isinstance(right, Literal):
            exponent: ir.Expr = ir.IntConst(right.value, INT_TYPES["u32"], right.span)
        else:
            if not isinstance(right.type, IntType) or right.type.signed:
                self.diag.error("SC0305", f"the right side of `{op.value}` must be an unsigned integer", right_node)
                return None
            exponent = right if right.type.name == "u32" else ir.Convert(right, INT_TYPES["u32"], right.span)
        if not isinstance(left.type, IntType):
            self.diag.error("SC0302", f"`{op.value}` needs integers, not {left.type}", node)
            return None
        return ir.BinOp(op, left, exponent, left.type, Span.of(node))

    def fold(self, op: ir.BinOpKind, a: int, b: int, t: IntType | None, node: ast.AST) -> ir.Expr | None:
        """Arithmetic on constants is done, and checked, at compile time."""
        if op in (ir.BinOpKind.FLOORDIV, ir.BinOpKind.MOD) and b == 0:
            self.diag.error("SC0308", "division by zero", node)
            return None
        literal = self.literal(_FOLD[op](a, b), node)
        if literal is None or t is None:
            return literal  # type: ignore[return-value]  # see ``arithmetic``
        value = literal.value
        if not t.fits(value):
            self.diag.error("SC0306", f"{value} does not fit in {t} ({t.min}..={t.max})", node)
            return None
        return ir.IntConst(value, t, Span.of(node))

    def literal(self, value: int, node: ast.AST) -> Literal | None:
        if value.bit_length() > MAX_CONSTANT_BITS:
            self.diag.error("SC0306", "this number is too large", node, hint="the largest type is u128")
            return None
        return Literal(value, Span.of(node))

    def unary(self, node: ast.UnaryOp) -> Typed | None:
        span = Span.of(node)
        if isinstance(node.op, ast.Not):
            b = self.bool_expr(node.operand)
            return ir.Not(b, span) if b is not None else None
        operand = self.expr(node.operand)
        if operand is None:
            return None
        v = self.plain(operand)
        if isinstance(node.op, ast.UAdd):
            self.diag.error("SC0302", "operator `+` is not supported here", node)
            return None
        negate = isinstance(node.op, ast.USub)
        if isinstance(v, Literal):
            return Literal(-v.value if negate else ~v.value, span)
        if not isinstance(v.type, IntType):
            self.diag.error("SC0302", f"cannot {'negate' if negate else 'invert'} {v.type}", node)
            return None
        if not v.type.signed:
            self.diag.error("SC0302", f"cannot {'negate' if negate else 'invert'} unsigned {v.type}", node,
                            hint="use a signed type such as i64, or subtract" if negate
                            else f"to flip all bits, write `{v.type}({v.type.max}) ^ x`")
            return None
        if isinstance(v, ir.IntConst) and v.type.fits(-v.value):
            return ir.IntConst(-v.value if negate else ~v.value, v.type, span)
        return ir.Neg(v, v.type, span) if negate else ir.Invert(v, v.type, span)

    def compare(self, node: ast.Compare) -> Typed | None:
        if len(node.ops) != 1:
            return self.chained_compare(node)
        op_node, rnode = node.ops[0], node.comparators[0]
        span = Span.of(node)
        if isinstance(op_node, (ast.Is, ast.IsNot)):
            return self.compare_none(node.left, rnode, isinstance(op_node, ast.IsNot), node)
        if isinstance(op_node, (ast.In, ast.NotIn)):
            return self.contains(node.left, rnode, isinstance(op_node, ast.NotIn), node)
        op = _CMPOPS[type(op_node)]
        left, right = self.expr(node.left), self.expr(rnode)
        if left is None or right is None:
            return None
        if isinstance(left, Literal) and isinstance(right, Literal):
            return ir.BoolConst(_COMPARE[op](left.value, right.value), span)
        if op not in (ir.CompareKind.EQ, ir.CompareKind.NE):
            left, right = self.plain(left), self.plain(right)
        elif not isinstance(left, Literal) and isinstance(left.type, OptionType):
            fitted = self.coerce(right, left.type, rnode)
            return ir.Compare(op, left, fitted, span) if fitted is not None else None
        elif not isinstance(right, Literal) and isinstance(right.type, OptionType):
            fitted = self.coerce(left, right.type, node.left)
            return ir.Compare(op, fitted, right, span) if fitted is not None else None
        pair = self.unify(left, right, node, op.value, node.left, rnode)
        if pair is None:
            return None
        l, r = pair
        if not isinstance(l.type, IntType) and op not in (ir.CompareKind.EQ, ir.CompareKind.NE):
            self.diag.error("SC0302", f"{l.type} values can only be compared with == and !=", node)
            return None
        return ir.Compare(op, l, r, span)

    def chained_compare(self, node: ast.Compare) -> Typed | None:
        """``a < b < c`` is ``a < b and b < c`` with ``b`` evaluated once."""
        operands = [node.left, *node.comparators]
        for middle in operands[1:-1]:
            if not _is_pure(middle):
                self.diag.error("SC0302", "a chained comparison cannot contain a call in the middle", middle,
                                hint="assign it to a variable first")
                return None
        pairs: list[ir.Expr] = []
        for left, op, right in zip(operands, node.ops, operands[1:]):
            pair = ast.copy_location(ast.Compare(left, [op], [right]), node)
            pair.suncoil_file = Span.of(node).file  # type: ignore[attr-defined]
            checked = self.compare(pair)
            if checked is None or isinstance(checked, Literal):
                return None
            pairs.append(checked)
        return ir.BoolOp("and", pairs, Span.of(node))

    def compare_none(self, left: ast.expr, right: ast.expr, negated: bool, node: ast.Compare) -> ir.Expr | None:
        if not (isinstance(right, ast.Constant) and right.value is None):
            self.diag.error("SC0302", "`is` only compares with None", node, hint="use == to compare values")
            return None
        value = self.value(left)
        if value is None:
            return None
        if not isinstance(value.type, OptionType):
            self.diag.error("SC0305", f"this is a {value.type}, which is never None", left)
            return None
        is_none = ir.IsNone(value, Span.of(node))
        return ir.Not(is_none, Span.of(node)) if negated else is_none

    def contains(self, left: ast.expr, right: ast.expr, negated: bool, node: ast.Compare) -> ir.Expr | None:
        span = Span.of(node)
        if isinstance(right, (ast.Tuple, ast.List)):
            # `x in (A, B)` is `x == A or x == B`.
            if not _is_pure(left) or not right.elts:
                self.diag.error("SC0302", "`in` needs a simple value on the left and choices on the right", node)
                return None
            tests: list[ir.Expr] = []
            for choice in right.elts:
                test = ast.copy_location(ast.Compare(left, [ast.Eq()], [choice]), node)
                test.suncoil_file = span.file  # type: ignore[attr-defined]
                checked = self.compare(test)
                if checked is None or isinstance(checked, Literal):
                    return None
                tests.append(checked)
            found: ir.Expr = ir.BoolOp("or", tests, span)
        else:
            items = self.value(right)
            if items is None:
                return None
            if not isinstance(items.type, (ListType, ArrayType)):
                self.diag.error("SC0305", f"`in` needs a list, not {items.type}", right)
                return None
            item = self.expect(left, items.type.item)
            if item is None:
                return None
            found = ir.Contains(item, items, span)
        return ir.Not(found, span) if negated else found

    def if_expr(self, node: ast.IfExp) -> Typed | None:
        cond = self.bool_expr(node.test)
        a, b = self.expr(node.body), self.expr(node.orelse)
        if cond is None or a is None or b is None:
            return None
        if isinstance(a, Literal) and isinstance(b, Literal):
            self.diag.error("SC0307", "cannot infer the integer type of this expression", node,
                            hint="annotate the variable it is assigned to, e.g. `x: u64 = ...`")
            return None
        pair = self.unify(a, b, node, "if/else", node.body, node.orelse)
        if pair is None:
            return None
        return ir.IfExpr(cond, pair[0], pair[1], pair[0].type, Span.of(node))

    # ---- calls that give a value -------------------------------------------

    def call(self, node: ast.Call) -> Typed | None:
        name = self.fe.resolve(node.func)
        if name is not None:
            return self.library_call(name, node)
        builtin = node.func.id if isinstance(node.func, ast.Name) else ""
        if not self.fe.visible(builtin):
            if builtin in ("min", "max", "abs"):
                return self.int_call(builtin, node)
            if builtin == "len":
                return self.length(node)
            if builtin == "bytes":
                items = byte_items(node)
                if items is None:
                    self.diag.error("SC0409", "bytes(...) takes a list of values", node,
                                    hint="for example: bytes([1, 2]) or bytes([value])")
                    return None
                return self.list_new(items, ArrayType(U8, len(items.elts), is_bytes=True))
        elif builtin in self.fe.structs:
            struct = self.fe.structs[builtin]
            values = self.field_values(node, builtin, struct.fields)
            return ir.StructNew(struct, values, Span.of(node)) if values is not None else None
        elif builtin in self.fe.events:
            self.diag.error("SC0409", "an event can only be used in emit(...)", node)
            return None
        if isinstance(node.func, ast.Attribute) and self.gives_instruction(node.func.value):
            return self.instruction_method(node, node.func)
        if isinstance(node.func, ast.Attribute) and node.func.attr == "pop" and self.method_of(node.func) is None:
            return self.pop(node)
        if self.is_unknown_call(node):
            self.unknown_call(node)
            return None
        c = self.user_call(node)
        if c is not None and c.function.returns is None:
            self.diag.error("SC0409", f"`{ast.unparse(node.func)}` does not return a value", node)
            return None
        return c

    def library_call(self, name: str, node: ast.Call) -> Typed | None:
        span = Span.of(node)
        if name in INT_TYPES:
            return self.convert(INT_TYPES[name], node)
        if name == "Address":
            return self.address(node)
        if name in WRAPPING:
            return self.int_call(name, node)
        if name in _RUNTIME_CALLS:
            params, result = _RUNTIME_CALLS[name]
            bound = self.bind(node, name, ["size"] if params else [])
            if bound is None:
                return None
            args = [self.expect(value, t) for value, t in zip(bound.values(), params)]
            checked = [a for a in args if a is not None]
            return ir.RuntimeCall(name, checked, result, span) if len(checked) == len(args) else None
        if name in HASHES:
            hashed = [self.typed_value(a, "an integer here") for a in node.args]
            values = [v for v in hashed if v is not None]
            if len(values) != len(hashed) or not self.check_buffer(values, node):
                return None
            return ir.Hash(name, values, span)
        if name == "find_address":
            seeds = self.seed_list(node.args, node)
            return ir.FindAddress(seeds, span) if seeds is not None else None
        if name == "discriminator":
            text = node.args[0] if len(node.args) == 1 else None
            if not (isinstance(text, ast.Constant) and isinstance(text.value, str)):
                self.diag.error("SC0409", "discriminator(...) takes a text literal", node,
                                hint='for example: discriminator("global:swap"), for an Anchor instruction `swap`')
                return None
            digest = hashlib.sha256(text.value.encode()).digest()[:ir.DISCRIMINATOR_SIZE]
            return ir.BytesConst(digest, ArrayType(U8, len(digest), is_bytes=True), span)
        if name == "address_of" or name in ACCOUNT_INFO:
            return self.account_info(name, node)
        if name in ("read", "returned_value"):
            return self.read(name, node)
        what = "is a statement, not a value" if name in ACTIONS or name in ("require", "emit") else "cannot be used here"
        self.diag.error("SC0409", f"{name}(...) {what}", node)
        return None

    def convert(self, t: IntType, node: ast.Call) -> ir.Expr | None:
        if len(node.args) != 1 or node.keywords:
            self.diag.error("SC0409", f"{t}(...) takes exactly one argument", node)
            return None
        typed = self.expr(node.args[0])
        if typed is None:
            return None
        v = self.plain(typed)
        if isinstance(v, Literal):
            return self.coerce(v, t, node.args[0])
        if not isinstance(v.type, IntType):
            self.diag.error("SC0305", f"cannot convert {v.type} to {t}", node)
            return None
        if isinstance(v, ir.IntConst):
            return self.coerce(Literal(v.value, Span.of(node)), t, node.args[0])
        return v if v.type == t else ir.Convert(v, t, Span.of(node))

    def address(self, node: ast.Call) -> ir.Expr | None:
        text = node.args[0] if len(node.args) == 1 and not node.keywords else None
        if not (isinstance(text, ast.Constant) and isinstance(text.value, str)):
            self.diag.error("SC0409", "Address(...) takes the address as text", node,
                            hint='for example: Address("11111111111111111111111111111111")')
            return None
        try:
            return ir.AddressConst(base58.decode_address(text.value), Span.of(node))
        except ValueError as e:
            self.diag.error("SC0306", f"not a Solana address: {e}", text)
            return None

    def account_info(self, name: str, node: ast.Call) -> ir.Expr | None:
        arg = node.args[0] if len(node.args) == 1 and not node.keywords else None
        if arg is None:
            self.diag.error("SC0409", f"{name}(...) takes one account", node)
            return None
        if name == "data_size" and self.gives_instruction(arg):
            return self.instruction_info("data_size", arg, [], U64, node)
        account = self.accounts.get(arg.id) if isinstance(arg, ast.Name) else None
        if account is None or account.is_self:
            self.diag.error("SC0418", f"{name}(...) takes one account parameter", arg)
            return None
        if name == "address_of":
            return ir.KeyRef(account, Span.of(node))
        if not self.check_open(account, arg):
            return None
        info = ir.Info(name)
        if account.init and account.account is not None and account.account.pda:
            self.diag.error("SC0418", f"`{account.name}` is created when the instruction ends and has no state yet",
                            node)
            return None
        return ir.AccountInfo(info, account, _INFO_TYPES[info], Span.of(node))

    def read(self, name: str, node: ast.Call) -> ir.Expr | None:
        """``read(account, offset, T)`` and ``returned_value(program, T)``"""
        is_read = name == "read"
        bound = self.bind(node, name, ["account", "offset", "type"] if is_read else ["program", "type"])
        if bound is None:
            return None
        t = self.fe.value_type(bound["type"])
        if is_read and self.gives_instruction(bound["account"]):
            position = self.expect(bound["offset"], U64)
            if t is None or position is None:
                return None
            return self.instruction_info("read", bound["account"], [position], t, node)
        if is_read:
            kinds = [k for k in ir.AccountKind if k is not ir.AccountKind.PROGRAM_ACCOUNT]
            account = self.account_of(name, "account", bound["account"], kinds, "an AnyAccount", writable=False)
            offset = self.expect(bound["offset"], U64)
            if t is None or account is None or offset is None:
                return None
            return ir.ReadData(account, offset, t, Span.of(node))
        program = self.account_of(name, "program", bound["program"], [ir.AccountKind.PROGRAM], "a Program",
                                  writable=False)
        return ir.ReturnedValue(program, t, Span.of(node)) if t is not None and program is not None else None

    def length(self, node: ast.Call) -> ir.Expr | None:
        arg = node.args[0] if len(node.args) == 1 and not node.keywords else None
        if arg is None:
            self.diag.error("SC0409", "len(...) takes one list, text or bytes", node)
            return None
        if self.rest is not None and isinstance(arg, ast.Name) and arg.id == self.rest.name:
            return ir.RuntimeCall("rest_length", [], U64, Span.of(node))
        transaction = self.instructions_of(arg)
        if transaction is not None:
            return ir.TransactionInfo("count", transaction, [], U64, Span.of(node))
        if isinstance(arg, ast.Attribute) and arg.attr == "accounts" and self.gives_instruction(arg.value):
            return self.instruction_info("account_count", arg.value, [], U64, node)
        items = self.value(arg)
        if items is None:
            return None
        if isinstance(items.type, TextType):
            self.diag.error("SC0305", "len(...) of text is not supported", node,
                            hint="Python counts characters and Solana counts bytes; compare with \"\" to test for empty text")
            return None
        if not isinstance(items.type, (ListType, ArrayType)):
            self.diag.error("SC0305", f"{items.type} has no length", node)
            return None
        return ir.Length(items, Span.of(node))

    # ---- the running transaction ----

    def instructions_of(self, node: ast.expr) -> ir.AccountParam | None:
        """The ``Transaction`` account, if ``node`` is ``transaction.instructions``."""
        if not (isinstance(node, ast.Attribute) and node.attr == "instructions" and isinstance(node.value, ast.Name)):
            return None
        account = self.accounts.get(node.value.id)
        return account if account is not None and account.kind is ir.AccountKind.TRANSACTION else None

    def gives_instruction(self, node: ast.expr) -> bool:
        """True for ``transaction.instructions[i]`` and variables that hold one."""
        if isinstance(node, ast.Name):
            variable = self.lookup(node.id)
            return variable is not None and variable.transaction is not None
        return isinstance(node, ast.Subscript) and self.instructions_of(node.value) is not None

    def instruction(self, node: ast.expr) -> tuple[ir.AccountParam, ir.Expr] | None:
        """The ``Transaction`` account and the index of an instruction."""
        span = Span.of(node)
        if isinstance(node, ast.Name):
            variable = self.lookup(node.id)
            assert variable is not None and variable.transaction is not None
            return variable.transaction, ir.Local(node.id, U64, span)
        assert isinstance(node, ast.Subscript)
        account = self.instructions_of(node.value)
        assert account is not None
        index = self.expr(node.slice) if not isinstance(node.slice, ast.Slice) else self.index_value(node.slice)
        if isinstance(index, Literal) and index.value < 0:
            back = ir.IntConst(-index.value, U64, span)
            return account, ir.TransactionInfo("from_end", account, [back], U64, span)
        checked = self.coerce(index, U64, node.slice) if index is not None else None
        return (account, ir.TransactionInfo("at", account, [checked], U64, span)) if checked is not None else None

    def instruction_info(
        self, name: str, instruction: ast.expr, args: list[ir.Expr], t: ValueType, node: ast.AST,
    ) -> ir.Expr | None:
        found = self.instruction(instruction)
        return ir.TransactionInfo(name, found[0], [found[1], *args], t, Span.of(node)) if found is not None else None

    def transaction_attribute(self, p: ir.AccountParam, node: ast.Attribute) -> ir.Expr | None:
        if node.attr == "current_index":
            return ir.TransactionInfo("current_index", p, [], U64, Span.of(node))
        if node.attr == "instructions":
            self.diag.error("SC0412", "the instructions cannot be used as a value", node,
                            hint=f"use `{ast.unparse(node)}[-1]`, `len(...)` or a `for` loop")
            return None
        self.diag.error("SC0303", f"a Transaction has no attribute `{node.attr}`", node,
                        hint="attributes: key, instructions, current_index")
        return None

    def instruction_attribute(self, node: ast.Attribute) -> ir.Expr | None:
        if node.attr == "program":
            return self.instruction_info("program", node.value, [], ADDRESS, node)
        hint = "attributes: program, accounts, calls(...); for its data, use `read(instruction, offset, type)`"
        if node.attr == "accounts":
            self.diag.error("SC0412", "the accounts of an instruction cannot be used as a value", node,
                            hint=f"use `{ast.unparse(node)}[i]` or `len({ast.unparse(node)})`")
        else:
            self.diag.error("SC0303", f"an instruction has no attribute `{node.attr}`", node, hint=hint)
        return None

    def instruction_account(self, instruction: ast.expr, node: ast.Subscript) -> ir.Expr | None:
        index = self.index_value(node.slice)
        position = index if index is None or index.type == U64 else ir.Convert(index, U64, index.span)
        return self.instruction_info("account", instruction, [position], ADDRESS, node) if position is not None else None

    def instruction_method(self, node: ast.Call, method: ast.Attribute) -> ir.Expr | None:
        if method.attr == "calls":
            return self.instruction_calls(node, method.value)
        if method.attr == "verifies":
            return self.instruction_verifies(node, method.value)
        self.diag.error("SC0303", f"an instruction has no method `{method.attr}`", node,
                        hint="methods: calls(...), verifies(...)")
        return None

    def instruction_verifies(self, node: ast.Call, instruction: ast.expr) -> ir.Expr | None:
        """``instruction.verifies(signer, amount, nonce)``"""
        if len(node.args) < 2 or node.keywords:
            self.diag.error("SC0409", "verifies(...) takes the address of the signer, and the message", node,
                            hint="for example: check.verifies(oracle.key, price, timestamp)")
            return None
        found = self.instruction(instruction)
        signer = self.expect(node.args[0], ADDRESS)
        values = [self.typed_value(a, "an integer here") for a in node.args[1:]]
        message = [v for v in values if v is not None]
        if found is None or signer is None or len(message) != len(values) or not self.check_buffer(message, node):
            return None
        return ir.InstructionVerifies(found[0], found[1], signer, message, Span.of(node))

    def instruction_calls(self, node: ast.Call, instruction: ast.expr) -> ir.Expr | None:
        """``instruction.calls(repay, pool=address_of(pool))``"""
        target = node.args[0] if len(node.args) == 1 else None
        names = [k.arg for k in node.keywords if k.arg is not None]
        if not (isinstance(target, ast.Name) and target.id in self.fe.instruction_names and self.fe.visible(target.id)) \
                or len(names) != len(node.keywords):
            self.diag.error("SC0409", "calls(...) takes an instruction of this program, and addresses of its accounts",
                            node, hint="for example: last.calls(repay, pool=address_of(pool))")
            return None
        found = self.instruction(instruction)
        addresses = [self.expect(k.value, ADDRESS) for k in node.keywords]
        checked = [a for a in addresses if a is not None]
        if found is None or len(checked) != len(addresses):
            return None
        call = ir.InstructionCalls(found[0], found[1], target.id, names, checked, Span.of(node))
        self.fe.instruction_calls.append((call, node))
        return call

    def int_call(self, name: str, node: ast.Call) -> Typed | None:
        """min, max, abs and wrapping_add/sub/mul"""
        count = 1 if name == "abs" else 2
        if len(node.args) != count or node.keywords:
            self.diag.error("SC0409", f"{name}(...) takes {'one integer' if count == 1 else 'two integers'}", node)
            return None
        typed = [self.expr(a) for a in node.args]
        values = [self.plain(v) for v in typed if v is not None]
        if len(values) != count:
            return None
        literals = [v.value for v in values if isinstance(v, Literal)]
        if len(literals) == count:
            functions: dict[str, Callable[..., int]] = {"min": min, "max": max, "abs": abs}
            if name in functions:
                return Literal(functions[name](*literals), Span.of(node))
            self.diag.error("SC0307", f"cannot infer the integer type of `{name}`", node)
            return None
        if count == 2:
            pair = self.unify(values[0], values[1], node, name, node.args[0], node.args[1])
            if pair is None:
                return None
            values = list(pair)
        args = [v for v in values if not isinstance(v, Literal)]
        t = args[0].type
        if not isinstance(t, IntType):
            self.diag.error("SC0302", f"`{name}` needs integers, not {t}", node)
            return None
        if name == "abs" and not t.signed:
            return args[0]
        return ir.IntCall(name, args, t, Span.of(node))


def _symbol(op: ast.AST) -> str:
    return _SYMBOLS.get(type(op), type(op).__name__)
