"""Front end, part 2: statements and expressions of instruction, function and
method bodies → typed IR. Part 1 (``frontend``) handles the module level."""

from __future__ import annotations

import ast
import difflib
import hashlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, TypeVar

from .. import base58
from . import ir
from .closures import Closures, LocalFunction, own_parts
from .diagnostics import Span
from .homes import Home, Homes, is_moved
from .idioms import ReturnValue, Idioms, Step, placed
from .texts import CHARACTER, Texts
from .names import ACCOUNT_INFO, ACTIONS, ADDRESSES, FULL_WIDTH, FUNCTIONS, HASHES, SUNCOIL_NAMES, WRAPPING, Action
from .dicts import Dicts, same_content
from .typed import Literal, Typed, has_order, is_mutable, is_temporary, shown_name, without_none
from .types import (
    ADDRESS, BOOL, I64, INT_TYPES, U8, U64, AddressType, ArrayType, BoolType, DictType, EnumType, IntType, ListType, OptionType,
    SetType, StructType, TextType, TupleType, ValueType,
)

if TYPE_CHECKING:
    from .frontend import Frontend, FunctionInfo

MAX_CONSTANT_BITS = 1024
"""Constants may be larger than any type while they are calculated, but not without end."""
MAX_BUFFER = 2048
"""Encoded data for calls, events and hashes is built on the stack."""
MAX_STEP = 2**31
MAX_FORMATTED = 256
"""The size of a line in the runtime's `log` module, where f-strings are put together."""


# ---- Helpers ---------------------------------------------------------------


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
    ir.AccountKind.TOKEN_ACCOUNT: {"mint": ADDRESS, "owner": ADDRESS, "amount": U64, "delegate": OptionType(ADDRESS),
                                   "delegated_amount": U64, "is_frozen": BOOL},
    ir.AccountKind.MINT: {"supply": U64, "decimals": U8, "mint_authority": OptionType(ADDRESS),
                          "freeze_authority": OptionType(ADDRESS)},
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

_FRESH = (ir.Compute, ir.CollectionNew, ir.Slice, ir.Copied, ir.StructNew, ir.ListNew, ir.Call, ir.NoneConst, ir.BytesConst, ir.ReadData, ir.ReturnedValue, ir.Hash)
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


_LIST_METHODS: dict[str, list[str]] = {
    "append": ["value"], "clear": [], "extend": ["items"], "insert": ["index", "value"], "pop": [], "remove": ["value"],
    "reverse": [], "sort": [],
}
"""The methods that change a list, with their parameters."""

_INSTEAD = {
    ast.Try: "a failure undoes the whole transaction, so nothing can be caught; check first, with `if`",
    ast.Nonlocal: "a nested function sees the variables around it, but cannot give them new values; return the value",
    ast.Global: "a program has no variables between instructions; keep data in accounts",
    ast.Import: "import at the top of the file",
    ast.ImportFrom: "import at the top of the file",
}


_NO_VALUE: dict[type[ast.expr], str] = {
    ast.ListComp: "annotate the variable, e.g. `items: Annotated[list[u64], Max(10)] = [...]`",
    ast.GeneratorExp: "this only works inside of sum, min, max, any, all and sorted",
    ast.Dict: "use a list of a @struct class with a key, or one account for each key, with `seeds()`",
    ast.DictComp: "use a list of a @struct class with a key, or one account for each key, with `seeds()`",
    ast.Set: "use a list, and `if item not in items` before `append`",
    ast.SetComp: "use a list, and `if item not in items` before `append`",
    ast.Lambda: "assign it to a variable of a function, or use it as `key=...`; or write a function",
    ast.Starred: "write the items one by one, or join lists with `+`: `items + [9]`",
}
"""What to write instead of an expression."""


def suggest(name: str, known: Iterable[str]) -> str | None:
    """A hint for a misspelt name."""
    close = difflib.get_close_matches(word=name, possibilities=sorted(known), n=1)
    return f"did you mean `{close[0]}`?" if close else None


def has_break(body: Sequence[ir.Stmt]) -> bool:
    """True if a ``break`` in ``body`` ends the loop around it."""
    for s in body:
        if isinstance(s, ir.Break):
            return True
        if isinstance(s, ir.If) and (has_break(s.then) or has_break(s.else_)):
            return True
    return False


def is_endless(s: ir.Stmt) -> bool:
    """True for ``while True`` that only a ``return`` or an error can end."""
    return isinstance(s, ir.While) and isinstance(s.cond, ir.BoolConst) and s.cond.value and not has_break(s.body)


def always_returns(body: Sequence[ir.Stmt]) -> bool:
    """True if every path through ``body`` ends in ``return`` or ``raise``."""
    for s in body:
        if isinstance(s, (ir.Return, ir.Raise)) or is_endless(s):
            return True
        if isinstance(s, ir.If) and always_returns(s.then) and always_returns(s.else_):
            return True
    return False


def always_leaves(body: Sequence[ir.Stmt]) -> bool:
    """True if the statements after ``body`` in the same block never run after it."""
    for s in body:
        if isinstance(s, (ir.Return, ir.Raise, ir.Break, ir.Continue)) or is_endless(s):
            return True
        if isinstance(s, ir.If) and always_leaves(s.then) and always_leaves(s.else_):
            return True
    return False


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


def shown_size(t: ValueType) -> int:
    """The most characters that a value has when it is printed."""
    match t:
        case IntType():
            return max(len(str(t.min)), len(str(t.max)))
        case TextType():
            return t.max
        case EnumType():
            return max(len(f"{t.name}.{variant}") for variant in t.variants)
        case OptionType():
            return max(shown_size(t.item), len("None"))
        case ArrayType():
            return 2 * t.count  # hexadecimal
        case AddressType():
            return 44
    return len("False")


def _never_fails(node: ast.expr) -> bool:
    """True for constants, names and attributes."""
    allowed = (ast.Constant, ast.Name, ast.Attribute, ast.UnaryOp, ast.USub, ast.expr_context)
    return all(isinstance(n, allowed) for n in ast.walk(node))


def _is_pure(node: ast.expr) -> bool:
    """True if evaluating ``node`` twice is the same as evaluating it once."""
    return not any(isinstance(n, (ast.Call, ast.NamedExpr)) for n in ast.walk(node))


def byte_items(node: ast.expr) -> ast.List | None:
    """The list in ``bytes([...])``."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "bytes" \
            and len(node.args) == 1 and not node.keywords and isinstance(node.args[0], ast.List):
        return node.args[0]
    return None


MAX_ZEROS = 1024  # of `bytes(n)`

_BUILTINS = (
    "print", "len", "min", "max", "abs", "sum", "any", "all", "sorted", "pow", "divmod", "str", "bool", "bytes", "list", "next",
    "ord", "chr", "dict", "set",
)
"""Functions of Python that programs can call, besides those in loops."""
_BUILTIN_PARAMS = {"pow": ["base", "exp"], "str": ["object"], "bool": ["value"]}
_NAMED_PARAMS: dict[str, list[str]] = {
    "require": ["condition", "message"], "emit": ["event"], "Address": ["value"], "discriminator": ["name"],
    "address_of": ["account"], "readonly": ["account"], "raw": ["value"], **{name: ["account"] for name in ACCOUNT_INFO},
    **{name: ["value"] for name in INT_TYPES}, **{name: ["a", "b"] for name in WRAPPING},
}
"""Functions of ``suncoil`` whose arguments are read by position here. Callers can also name them."""
_CONTENT_METHODS: dict[str, list[str]] = {
    "startswith": ["prefix"], "endswith": ["suffix"], "encode": [], "decode": [], "hex": [],
}
"""Methods of text and bytes, with their parameters."""
_INSTEAD_OF_CALL = {
    "int": "use a sized type, such as u64(...) or i64(...)",
    "float": "use integers, e.g. amounts in the smallest unit",
    "round": "use integers, e.g. amounts in the smallest unit",
    "isinstance": "the type of every value is known; use an Enum or `is None` to tell cases apart",
    "tuple": "write the values in parentheses, or use a list",
    "dict": "use a list of a @struct class with a key, or one account for each key, with `seeds()`",
    "set": "use a list, and `if item not in items` before `append`",
    "map": "use a comprehension: `[f(x) for x in items]`",
    "filter": "use a comprehension: `[x for x in items if ...]`",
    "zip": "zip works in `for a, b in zip(...)`",
    "enumerate": "enumerate works in `for i, item in enumerate(...)`",
    "range": "range works in `for i in range(...)`",
    "reversed": "reversed works in `for item in reversed(...)`; `items.reverse()` turns a list around",
    "divmod": "write `quotient, rest = divmod(a, b)`",
    "iter": "use a `for` loop",
    "input": "take the value as an argument of the instruction",
    "open": "programs have no files; keep data in accounts",
    ".format": "use f\"...\"",
    ".zfill": "use a format: f\"{number:08}\"",
    ".ljust": "use a format: f\"{text:<10}\"",
    ".rjust": "use a format: f\"{text:>10}\"",
    ".center": "use a format: f\"{text:^10}\"",
    ".partition": "use `text.split(separator, 1)`",
    ".rfind": "use `find`, or a loop over `reversed(range(len(text)))`",
}
"""What to write instead of functions and methods of Python."""

CheckedType = TypeVar("CheckedType")
PlacePath = ir.PlacePath
Link = tuple[PlacePath, PlacePath]
"""Two places, at least one in an account, that are the same object in Python."""


@dataclass(frozen=True)
class Origin(ir.Origin):
    """What a change means for the copy."""

    def after_change(self, change: Change) -> PlacePath | None:
        """The part of the variable that is out of date after ``change``."""
        object_length = len(change.place) - (0 if change.in_list else 1)
        if object_length < len(self.place) or not overlaps(a=change.place, b=self.place):
            return None
        return (*self.part, *change.place[len(self.place):])

    def after_shift(self, items: PlacePath) -> Origin:
        """Items of the list at ``items`` have moved to other indexes."""
        return Origin(part=self.part, place=shifted(place=self.place, items=items))


def shifted(place: PlacePath, items: PlacePath) -> PlacePath:
    """``place`` after items of the list at ``items`` have moved."""
    if len(place) <= len(items) or not overlaps(a=place, b=items):
        return place
    return (*place[:len(items)], "*", *place[len(items) + 1:])


@dataclass(frozen=True)
class Change:
    """``place`` gets a new value, or the list there changes (``in_list``).
    ``shifts``: other items of the list may get new indexes."""

    place: PlacePath
    in_list: bool = False
    shifts: bool = False


@dataclass(frozen=True)
class Flow:
    """What has happened to accounts on the way to a statement."""

    withdrawn: str | None = None  # an account whose lamports were moved directly
    closed: frozenset[str] = frozenset()
    stale: frozenset[tuple[str, PlacePath]] = frozenset()  # (variable, part): copies whose original has changed

    links: frozenset[Link] = frozenset()
    moved: frozenset[str] = frozenset()  # variables whose object may have left its home

    def merge(self, other: Flow) -> Flow:
        return Flow(withdrawn=self.withdrawn or other.withdrawn, closed=self.closed | other.closed,
                    stale=self.stale | other.stale,
                    links=self.links | other.links, moved=self.moved | other.moved)


@dataclass
class Variable:
    type: ValueType
    fresh: bool = True  # False: a copy of a value stored elsewhere
    has_shared_parts: bool = False  # True: an item or field of it is such a copy
    changes: list[ast.expr] = field(default_factory=list)  # where its value is changed in place
    transaction: ir.AccountParam | None = None  # set: it is an instruction of the transaction, by its index
    function: LocalFunction | None = None  # set: it is a function, not a value
    origins: list[Origin] = field(default_factory=list)
    home: Home | None = None  # where to write its value back after a change
    part_homes: dict[str, Home] = field(default_factory=dict)  # of the parts of a tuple


def path_of(place: ir.Expr) -> PlacePath | None:
    """The path of a place; ``*`` is an item whose index is not constant."""
    match place:
        case ir.Local():
            return ("", place.name)
        case ir.Arg():
            return (f"@{place.param.name}",)
        case ir.FieldRef():
            return (place.account.name, place.field.name)
        case ir.ConstantList():
            return (f"#{place.name}",)
        case ir.StructField():
            base = path_of(place.base)
            return (*base, place.name) if base is not None else None
        case ir.Index():
            base = path_of(place.base)
            is_list = not isinstance(place.base.type, DictType)
            is_known = is_list and isinstance(place.index, ir.IntConst) and place.index.value >= 0
            item = str(place.index.value) if is_known and isinstance(place.index, ir.IntConst) else "*"
            return (*base, item) if base is not None else None
        case ir.Unwrap():
            return path_of(place.value)
    return None


def path_of_argument(place: ir.Expr) -> PlacePath:
    """The part of a value parameter that ``place`` is."""
    match place:
        case ir.StructField():
            return (*path_of_argument(place.base), place.name)
        case ir.Index():
            return (*path_of_argument(place.base), "*")
        case ir.Unwrap():
            return path_of_argument(place.value)
    return ()


def overlaps(a: PlacePath, b: PlacePath) -> bool:
    """True if one of the places may be, or be inside, the other one."""
    return all(x == y or "*" in (x, y) for x, y in zip(a, b))


def _any_item(path: PlacePath) -> PlacePath:
    """``path`` with ``*`` for each index."""
    return tuple("*" if part.isdigit() else part for part in path)


def describe_path(path: PlacePath) -> str:
    """``market.asks[0]``"""
    first, *parts = [part.removeprefix("@").removeprefix("#") for part in path if part]
    first = shown_name(first)
    return first + "".join("[...]" if p == "*" else f"[{p}]" if p.isdigit() else f".{p}" for p in parts)


def condition_hint(value_type: ValueType, text: str) -> str | None:
    """How to write a condition where Python would accept the value itself."""
    if isinstance(value_type, OptionType):
        return f"write `{text} is not None`; instead of `{text} or other`: `{text} if {text} is not None else other`"
    if isinstance(value_type, IntType):
        return f"write `{text} != 0`"
    if isinstance(value_type, TextType):
        return f'write `{text} != ""`'
    if isinstance(value_type, (ListType, DictType, SetType)):
        return f"write `len({text}) > 0`"
    return None


def tests_none(test: ast.expr, value: ast.expr, operator: type[ast.cmpop]) -> bool:
    """True for ``value is None``, or ``value is not None``."""
    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or not isinstance(test.ops[0], operator):
        return False
    return _is_pure(value) and ast.dump(test.left) == ast.dump(value)


def is_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def is_choice_of_numbers(node: ast.expr) -> bool:
    """``1 if a else -1``, also with more than two choices."""
    if isinstance(node, ast.IfExp):
        return all(is_choice_of_numbers(part) or is_number(part) for part in (node.body, node.orelse))
    return False


def is_number(node: ast.expr) -> bool:
    value = node.operand if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) else node
    return isinstance(value, ast.Constant) and type(value.value) is int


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
        title: str = "",
    ) -> None:
        self.fe = fe
        self.diag = fe.diag
        self.accounts = {p.name: p for p in accounts}
        self.args = {p.name: p for p in args}
        self.returns = returns
        self.rest = rest
        self.is_instruction = is_instruction
        self.title = title
        self.placeholder = BOOL  # the type of variables that have no value
        self.has_broken_return_type = False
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
        self.is_in_rest = False  # inside a loop over `rest`
        self.broken: set[str] = set()  # names whose definition has an error; using them is no further one
        self.breaks: list[Flow] = []  # for each loop around this statement, where `break` leaves it
        self.continues: list[Flow] = []
        self.uses_self_account = False
        self.uses_self_state = False  # what the chain knows about it
        self.changes: set[Change] = set()  # to accounts
        self.all_links: set[Link] = set()  # that were there at some time, without variables
        self.returned: list[ir.Origin] = []
        self.statement: ast.stmt | None = None
        self.object_changes: list[tuple[Change, ast.stmt | None]] = []
        self.shared_changes: set[ast.stmt | None] = set()  # those that are reported
        self.value_reads: set[tuple[str, PlacePath]] = set()  # the parts of its value parameters that it reads
        self.copy_reads: list[tuple[str, PlacePath, ast.expr]] = []  # reads of variables, which may be copies
        self.bases: set[ast.expr] = set()  # `a` in `a.b` and `a[i]`: only a part of it is read
        self.idioms = Idioms(self)
        self.closures = Closures(self)
        self.texts = Texts(self)
        self.dicts = Dicts(self)
        self.homes = Homes(self)
        self.declared: list[ir.Let] = []  # variables of `:=` in this statement
        self.on_true: list[str] = []  # those that exist only where the condition is true
        self.last_scope: dict[str, Variable] = {}  # of the block that was checked last
        self.other_branch: dict[str, Variable] = {}  # variables of the `if` branch, while `else` is checked
        self.gone: dict[str, str] = {}  # variables whose block has ended, and why they do not exist after it
        self.types_of_sums: dict[ast.expr, ValueType | None] = {}
        self.copied: set[ast.expr] = set()  # what `deepcopy` copies
        self.iterated: list[PlacePath] = []  # lists that loops around this statement go over

    @property
    def calls_programs(self) -> bool:
        return bool(self.program_calls)

    def know_functions(self, functions: dict[str, LocalFunction]) -> None:
        """Functions around this one that it can call."""
        self.scopes.append({name: Variable(type=self.placeholder, function=f) for name, f in functions.items()})

    def whole_body(self, fn: ast.FunctionDef) -> list[ir.Stmt]:
        body = self.changed_parameters(fn)
        body += self.block(stmts=fn.body, docstring_ok=True)
        self.homes.check_complete()
        if self.returns is not None and not always_returns(body) and not self.diag:
            self.diag.error(code="SC0416", message=f"`{fn.name}` must return a {self.returns} on every path", node=fn,
                            hint="add a `return` at the end")
        return body

    def changed_parameters(self, fn: ast.FunctionDef) -> list[ir.Stmt]:
        """A parameter that gets a new value, as in ``text = text.strip()``,
        becomes a variable. A list or struct does not: a function that changes
        one in place changes it for its caller."""
        targets: list[ast.expr] = []
        for part in own_parts(fn.body):
            if isinstance(part, ast.Assign):
                targets += part.targets
            elif isinstance(part, (ast.AugAssign, ast.NamedExpr)):
                targets.append(part.target)
        assigned = {node.id for target in targets for node in ast.walk(target)
                    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
        variables: dict[str, Variable] = {}
        copies: list[ir.Stmt] = []
        for name, param in self.args.items():
            if name in assigned and not is_mutable(param.type) and name not in self.accounts:
                variables[name] = Variable(param.type)
                copies.append(ir.Let(name=name, type=param.type, value=ir.Arg(param=param, span=param.span),
                                     span=param.span))
        self.scopes.append(variables)
        return copies

    # ---- statements --------------------------------------------------------

    def block(self, stmts: list[ast.stmt], docstring_ok: bool = False) -> list[ir.Stmt]:
        accounts = dict(self.accounts)
        self.scopes.append({})
        out: list[ir.Stmt] = []
        for i, s in enumerate(stmts):
            if docstring_ok and i == 0 and is_docstring(s):
                continue
            for simpler in self.idioms.statements(s):
                outer, self.declared = self.declared, []
                changes_before, stale_before = len(self.object_changes), self.flow.stale
                around = self.homes.start(simpler)
                r = self.stmt(simpler)
                out += self.declared
                self.declared = outer
                if r is not None:
                    out.append(r)
                out += self.homes.write_back(outer=around, changes_before=changes_before, stale_before=stale_before)
        self.closures.check_unused(self.scopes[-1])
        self.last_scope = self.scopes.pop()
        self.gone |= {name: "may not exist here, because not every path assigns it" for name in self.last_scope}
        self.accounts = accounts
        return self.homes.with_pins(out)

    def stmt(self, s: ast.stmt) -> ir.Stmt | None:
        self.statement = s
        span = Span.of(s)
        match s:
            case Step():
                return s.run()
            case ReturnValue() if s.value is not None:
                target = placed(new=ast.Name(id=s.name, ctx=ast.Store()), like=s)
                return self.first_or_new_value(target=target, value=s.value, ann=self.returns, span=span)
            case ast.FunctionDef():
                self.closures.define(s)
                return None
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
                return self.require_condition(test=s.test, message=s.msg, node=s)
            case ast.Break() | ast.Continue():
                if self.loop_depth == 0:
                    self.diag.error(code="SC0101", message=f"`{ast.unparse(s)}` outside a loop", node=s)
                    return None
                exits = self.breaks if isinstance(s, ast.Break) else self.continues
                exits[-1] = exits[-1].merge(self.flow)
                return ir.Break(span) if isinstance(s, ast.Break) else ir.Continue(span)
            case ast.Assign():
                if len(s.targets) != 1 or not isinstance(s.targets[0], (ast.Name, ast.Attribute, ast.Subscript)):
                    self.diag.error(code="SC0101", message="only single assignments like `x = ...` are supported",
                                    node=s)
                    return None
                if isinstance(s.value, ast.Lambda) and isinstance(s.targets[0], ast.Name):
                    self.define_lambda(target=s.targets[0], node=s.value, annotation=None)
                    return None
                return self.first_or_new_value(target=s.targets[0], value=s.value, ann=None, span=span)
            case ast.AnnAssign():
                if isinstance(s.value, ast.Lambda) and isinstance(s.target, ast.Name):
                    self.define_lambda(target=s.target, node=s.value, annotation=s.annotation)
                    return None
                if not isinstance(s.target, ast.Name) or s.value is None:
                    self.diag.error(code="SC0101",
                                    message="annotated assignments need a variable and a value, e.g. `x: u64 = 0`",
                                    node=s)
                    return None
                t = self.fe.value_type(s.annotation)
                if t is None:
                    self.broken.add(s.target.id)
                    return None
                return self.first_or_new_value(target=s.target, value=s.value, ann=t, span=span)
            case ast.AugAssign():
                return self.aug_assign(s)
            case ast.Delete():
                return self.delete(s)
        hint = _INSTEAD.get(type(s), "not supported in Suncoil programs")
        self.diag.error(code="SC0102", message=f"{describe(s)} is not supported", node=s, hint=hint)
        return None

    def define_lambda(self, target: ast.Name, node: ast.Lambda, annotation: ast.expr | None) -> None:
        """``double = lambda x: x * 2``"""
        existing = self.lookup(target.id)
        if existing is not None and existing.function is not None:
            self.diag.error(code="SC0410", message=f"`{target.id}` is a function and cannot get a new value",
                            node=target, hint="use another name")
            return
        function = self.closures.define_lambda(node=node, annotation=annotation)
        if function is None or not self.check_new_name(name=target.id, target=target):
            self.broken.add(target.id)
            return
        self.scopes[-1][target.id] = Variable(type=self.placeholder, function=function)

    def return_(self, s: ast.Return) -> ir.Stmt | None:
        if self.has_broken_return_type and s.value is not None:
            self.report_errors(s.value)
            return None
        if self.returns is None:
            if s.value is not None:
                self.diag.error(code="SC0406", message="a function annotated `-> None` cannot return a value",
                                node=s.value,
                                hint="annotate the function with the type it returns")
                return None
            return ir.Return(value=None, span=Span.of(s))
        if s.value is None:
            self.diag.error(code="SC0406", message=f"`return` needs a value of type {self.returns}", node=s)
            return None
        value = self.expect(node=s.value, t=self.returns)
        if value is None:
            return None
        self.returns_fresh = self.returns_fresh and self.is_fresh(value)
        self.returned += [origin for origin in self.origins(value) if origin.place[0] != ""]
        return ir.Return(value=value, span=Span.of(s))

    def if_(self, s: ast.If) -> ir.Stmt | None:
        cond = self.deciding_condition(s.test)
        before = self.flow
        then = self.block(s.body)
        after_then, then_scope = self.flow, self.last_scope
        self.forget_conditional()
        self.flow = before
        outer_branch, self.other_branch = self.other_branch, {**self.other_branch, **then_scope}
        else_ = self.block(s.orelse)
        else_scope, self.other_branch = self.last_scope, outer_branch
        # A branch that leaves does not reach the statements after the `if`.
        if always_leaves(else_):
            self.flow = after_then
        elif not always_leaves(then):
            self.flow = after_then.merge(self.flow)
        branches = [(body, scope) for body, scope in ((then, then_scope), (else_, else_scope)) if not always_leaves(body)]
        defines = self.defined_in_all(branches)
        return ir.If(cond=cond, then=then, else_=else_, span=Span.of(s), defines=defines) if cond is not None else None

    def defined_in_all(self, branches: list[tuple[list[ir.Stmt], dict[str, Variable]]]) -> list[tuple[str, ValueType]]:
        """Variables that every branch assigns, if it does not leave, also
        exist after the ``if``."""
        defines: list[tuple[str, ValueType]] = []
        for name in branches[0][1] if branches else []:
            found = [scope[name] for _, scope in branches if name in scope]
            is_same = len(found) == len(branches) and all(v.type == found[0].type for v in found)
            if len(found) == len(branches) and not is_same:
                types = " and ".join(str(v.type) for v in found)
                self.gone[name] = f"has a different type in each branch: {types}"
            is_value = all(v.transaction is None and v.function is None for v in found)
            if not is_same or not is_value or is_temporary(name):
                continue
            self.scopes[-1][name] = Variable(
                type=found[0].type, fresh=all(v.fresh for v in found),
                has_shared_parts=any(v.has_shared_parts for v in found),
                changes=[change for v in found for change in v.changes], origins=[o for v in found for o in v.origins])
            for body, _ in branches:
                for statement in body:
                    if isinstance(statement, ir.Let) and statement.name == name:
                        statement.is_declared = True
                    elif isinstance(statement, ir.If):
                        statement.defines = [d for d in statement.defines if d[0] != name]
            defines.append((name, found[0].type))
        return defines

    # ---- loops ----

    def while_(self, s: ast.While) -> ir.Stmt | None:
        before, calls_before, reads_before = self.flow, len(self.program_calls), len(self.copy_reads)
        cond = self.deciding_condition(s.test)  # part of every round
        body = self.loop_body(stmts=s.body, variables=None, before=before, calls_before=calls_before,
                              reads_before=reads_before)
        self.forget_conditional()
        return ir.While(cond=cond, body=body, span=Span.of(s)) if cond is not None else None

    def for_(self, s: ast.For) -> ir.Stmt | None:
        span = Span.of(s)
        items_node, target = s.iter, s.target
        index: ast.Name | None = None
        if self.idioms.is_call(node=s.iter, name="enumerate") and isinstance(s.iter, ast.Call):
            names = target.elts if isinstance(target, ast.Tuple) else []
            if len(names) != 2 or not isinstance(names[0], ast.Name) or len(s.iter.args) != 1 or s.iter.keywords:
                self.diag.error(code="SC0102", message="enumerate needs two variables and one list", node=s.target,
                                hint="for example: for i, item in enumerate(items)")
                return None
            index, target, items_node = self.unnamed(names[0]), names[1], s.iter.args[0]
        if not isinstance(target, ast.Name):
            self.diag.error(code="SC0102", message="a `for` loop needs one variable", node=s.target,
                            hint="for an index: for i, item in enumerate(items)")
            return None
        target = self.unnamed(target)
        name = target.id
        if (not self.check_new_name(name=name, target=target)
            or (index is not None and not self.check_new_name(name=index.id, target=index))):
            return None
        if index is not None and index.id == name:
            self.diag.error(code="SC0203", message=f"`{name}` is already defined", node=target)
            return None
        is_reversed = self.idioms.is_call(node=items_node, name="reversed")
        if is_reversed and isinstance(items_node, ast.Call):
            if len(items_node.args) != 1 or items_node.keywords:
                self.diag.error(code="SC0409", message="reversed(...) takes one list or range", node=items_node)
                return None
            items_node = items_node.args[0]
        index_name = index.id if index is not None else None
        counter = {index_name: Variable(U64)} if index_name is not None else {}
        if index is None and self.idioms.is_call(node=items_node, name="range") and isinstance(items_node, ast.Call):
            return self.for_range(name=name, call=items_node, stmts=s.body, span=span, is_reversed=is_reversed)
        is_rest = self.rest is not None and isinstance(items_node, ast.Name) and items_node.id == self.rest.name
        transaction = self.instructions_of(items_node)
        if is_reversed and (is_rest or transaction is not None):
            self.diag.error(code="SC0102", message="`reversed` works with lists of values and ranges", node=s.iter,
                            hint=f"for i in reversed(range(len({ast.unparse(items_node)})))")
            return None
        if self.rest is not None and is_rest:
            account = self.rest_account(name=name, node=target)
            if account.account is not None and self.is_in_rest:
                self.diag.error(code="SC0418", message=f"a loop over `{self.rest.name}` runs inside another one",
                                node=items_node,
                                hint="both loops could hold the same account; use one loop after the other")
                return None
            self.accounts[name] = account
            was_in_rest, self.is_in_rest = self.is_in_rest, True
            body = self.loop_body(stmts=s.body, variables=counter)
            self.is_in_rest = was_in_rest
            del self.accounts[name]
            return ir.ForAccounts(account=account, rest=self.rest, body=body, span=span, index=index_name)
        if transaction is not None:
            if index is not None:
                self.diag.error(code="SC0102", message="`enumerate` does not work with instructions", node=items_node,
                                hint=f"for i in range(len({ast.unparse(items_node)}))")
                return None
            count = ir.TransactionInfo(name="count", account=transaction, args=[], type=U64, span=span)
            body = self.loop_body(stmts=s.body, variables={name: Variable(type=U64, transaction=transaction)})
            return ir.ForRange(name=name, type=U64, start=ir.IntConst(value=0, type=U64, span=span), stop=count,
                               body=body, span=span)
        view, reads_before = self.dicts.view(items_node), len(self.copy_reads)
        items = self.iterable(view[0] if view is not None else items_node)
        if items is None:
            return None
        if isinstance(items.type, (DictType, SetType)):
            if is_reversed:
                self.diag.error(code="SC0102", message="`reversed` does not work with a dict or set", node=s.iter,
                                hint=f"make a list: `reversed(list({ast.unparse(items_node)}))`")
                return None
            return self.dicts.loop(target=target, items=items, kind=view[1] if view is not None else "keys",
                                   body=s.body, counter=counter, span=span,
                                   reads_before=reads_before)
        if isinstance(items.type, TextType):
            body = self.loop_body(stmts=s.body, variables={name: Variable(CHARACTER), **counter})
            return ir.ForEach(name=name, items=items, type=CHARACTER, body=body, span=span, index=index_name,
                              is_reversed=is_reversed)
        if not isinstance(items.type, (ListType, ArrayType)):
            self.diag.error(code="SC0305", message=f"cannot loop over {items.type}", node=items_node,
                            hint="loop over a list or `range(...)`")
            return None
        path = path_of(items)
        self.iterated += [path] if path is not None else []
        origins = [Origin(part=(), place=(*o.place, "*")) for o in self.origins(items) if not o.part]
        item = Variable(type=items.type.item, fresh=False, origins=origins if is_mutable(items.type.item) else [])
        position = self.homes.index_name()
        item.home = (self.homes.of_item(items=items, item_type=items.type.item, index=position) if not is_reversed
                     else None)
        body = self.loop_body(stmts=s.body, variables={name: item, **counter},
                              reads_before=reads_before)  # each round reads the list
        self.iterated = self.iterated[:-1] if path is not None else self.iterated
        if item.home is not None and item.home.is_used:
            if index_name is not None:
                # The body may give its own index another value.
                body.insert(
                    0, ir.Let(name=position, type=U64, value=ir.Local(name=index_name, type=U64, span=span), span=span))
            index_name = index_name or position
        loop = ir.ForEach(name=name, items=items, type=items.type.item, body=body, span=span, index=index_name,
                          is_reversed=is_reversed)
        if item.home is not None:
            self.homes.pinned[id(loop)] = (loop, item.home)
        return loop

    def unnamed(self, target: ast.Name) -> ast.Name:
        """``_`` takes any value, also many times in a function."""
        return (placed(new=ast.Name(id=self.idioms.temporary("unused"), ctx=ast.Store()), like=target)
                if target.id == "_" else target)

    def iterable(self, node: ast.expr) -> ir.Expr | None:
        """What a loop goes over: a list, ``(1, 2)`` or an ``Enum`` class."""
        if isinstance(node, (ast.Tuple, ast.List)):
            return self.idioms.display(node)
        if isinstance(node, ast.Name) and node.id in self.fe.enums and self.fe.visible(node.id):
            enum, span = self.fe.enums[node.id], Span.of(node)
            return ir.ListNew(type=ArrayType(item=enum, count=len(enum.variants)),
                              items=[ir.EnumConst(variant=v, type=enum, span=span) for v in enum.variants], span=span)
        value = self.known(node)
        if value is None or not isinstance(value.type, TupleType):
            return value
        parts = self.tuple_parts(value)
        if parts is None:
            self.diag.error(code="SC0305", message=f"cannot loop over {value.type}, whose values have different types",
                            node=node)
            return None
        return ir.ListNew(type=ArrayType(item=parts[0].type, count=len(parts)), items=parts, span=Span.of(node))

    @staticmethod
    def tuple_parts(value: ir.Expr) -> list[ir.Expr] | None:
        """The values of a tuple in a variable, if they have one type."""
        assert isinstance(value.type, TupleType)
        types = {t for _, t in value.type.fields}
        if isinstance(value, ir.StructNew) and len(types) == 1:
            return value.values
        if len(types) != 1 or not isinstance(value, (ir.Local, ir.Arg, ir.StructField)):
            return None
        return [ir.StructField(base=value, name=name, type=t, span=value.span) for name, t in value.type.fields]

    def for_range(
        self, name: str, call: ast.Call, stmts: list[ast.stmt], span: Span, is_reversed: bool = False,
    ) -> ir.Stmt | None:
        """``range(stop)``, ``range(start, stop)`` and ``range(start, stop, step)``"""
        if len(call.args) not in (1, 2, 3) or call.keywords:
            self.diag.error(code="SC0409", message="range(...) takes one to three integers", node=call,
                            hint="range(stop), range(start, stop) or range(start, stop, step)")
            return None
        step = self.constant_number(call.args[2]) if len(call.args) == 3 else 1
        if step is None or step == 0:
            self.diag.error(code="SC0102", message="the step of a range must be a constant, and not 0",
                            node=call.args[2],
                            hint="use a `while` loop for a step that is calculated")
            return None
        if is_reversed and step != 1:
            self.diag.error(code="SC0102", message="`reversed` works with ranges that have no step", node=call,
                            hint="write the range that counts down, e.g. range(10, -1, -2)")
            return None
        stop_node = call.args[1] if len(call.args) > 1 else call.args[0]
        start_node = call.args[0]
        start: Typed | None = self.expr(start_node) if len(call.args) > 1 else Literal(value=0, span=Span.of(call))
        stop = self.expr(stop_node)
        if start is None or stop is None:
            return None
        is_unsigned = start.value >= 0 if isinstance(start, Literal) else \
            isinstance(start.type, IntType) and not start.type.signed
        first: ir.Expr | None
        last: ir.Expr | None
        if step < 0 and is_unsigned and isinstance(stop, Literal) and stop.value < 0:
            first, last = self.coerce(typed=start, t=U64, node=start_node) if isinstance(
                start, Literal) else start, None  # down to 0
        elif isinstance(start, Literal) and isinstance(stop, Literal):
            t = U64 if start.value >= 0 and stop.value >= 0 else I64
            first, last = self.coerce(typed=start, t=t, node=start_node), self.coerce(typed=stop, t=t, node=stop_node)
            if last is None:
                return None
        else:
            pair = self.unify(a=start, b=stop, node=call, what="range", na=start_node, nb=stop_node)
            if pair is None:
                return None
            first, last = pair
        if first is None:
            return None
        if not isinstance(first.type, IntType):
            self.diag.error(code="SC0305", message=f"range needs integers, not {first.type}", node=call)
            return None
        body = self.loop_body(stmts=stmts, variables={name: Variable(first.type)})
        return ir.ForRange(name=name, type=first.type, start=first, stop=last, body=body, span=span, step=step,
                           is_reversed=is_reversed)

    def loop_body(
        self, stmts: list[ast.stmt], variables: dict[str, Variable] | None = None,
        before: Flow | None = None, calls_before: int | None = None, reads_before: int | None = None,
    ) -> list[ir.Stmt]:
        """``before``, ``calls_before`` and ``reads_before`` describe the start
        of a round, if that is not the body itself."""
        reads_before = len(self.copy_reads) if reads_before is None else reads_before
        names_outside = {name for scope in self.scopes for name in scope}
        before = before or self.flow
        calls_before = len(self.program_calls) if calls_before is None else calls_before
        object_changes_before = len(self.object_changes)
        writes_before = len(self.homes.writes)
        outside = [v for scope in self.scopes for v in scope.values() if v.fresh]
        changes_before = [len(v.changes) for v in outside]
        self.scopes.append(dict(variables or {}))
        for name in variables or {}:
            self.forget_stale(name=name, is_new=True)
        self.loop_depth += 1
        self.breaks.append(before)  # maybe there is no round at all
        self.continues.append(Flow())
        body = self.block(stmts)
        self.loop_depth -= 1
        after_loop = self.breaks.pop()
        self.flow = self.continues.pop() if always_leaves(body) else self.flow.merge(self.continues.pop())
        self.scopes.pop()
        if before.withdrawn is None and self.flow.withdrawn is not None:
            # The next round would call a program after this round's withdrawal.
            for node in self.program_calls[calls_before:]:
                self.check_order(node)
        for name, part, node in self.copy_reads[reads_before:]:
            if name in names_outside and (name, part) not in before.stale:
                self.check_up_to_date(name=name, part=part, node=node)  # in the next round
        self.homes.check_next_round(before=writes_before, names_outside=names_outside, moved_before=before.moved)
        for object_change, statement in self.object_changes[object_changes_before:]:
            self.check_links(change=object_change, statement=statement,
                             links=self.flow.links - before.links)  # in the next round
        for variable, count in zip(outside, changes_before):
            if not variable.fresh:
                # The next round would change what this round stored elsewhere.
                for change in variable.changes[count:]:
                    self.changes_copy(change)
        self.flow = after_loop.merge(self.flow)
        return body

    def rest_account(self, name: str, node: ast.AST) -> ir.AccountParam:
        assert self.rest is not None
        return ir.AccountParam(name=name, kind=self.rest.kind, account=self.rest.account, span=Span.of(node),
                               writable=self.rest.writable,
                               signer=self.rest.kind is ir.AccountKind.SIGNER)

    # ---- assignments ----

    def lookup(self, name: str) -> Variable | None:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return None

    def is_broken(self, name: str) -> bool:
        """True for a name that is unknown only because of an earlier error."""
        is_known = self.lookup(name) is not None or name in self.accounts or name in self.args
        if is_known or name not in self.broken:
            return False
        assert self.diag
        return True

    def first_or_new_value(
        self, target: ast.expr, value: ast.expr, ann: ValueType | None, span: Span,
    ) -> ir.Stmt | None:
        """``target = value``. If that fails, uses of the name are not reported."""
        assignment = self.assign(target=target, value=value, ann=ann, span=span)
        if assignment is None and isinstance(target, ast.Name):
            self.broken.add(target.id)
        return assignment

    def assign_slice(self, target: ast.Subscript, value: ast.expr | None, span: Span) -> ir.Stmt | None:
        """``items[1:3] = value``. ``value`` None: ``del items[1:3]``."""
        bounds = target.slice
        assert isinstance(bounds, ast.Slice)
        self.bases.add(target.value)
        items = self.value(target.value)
        if items is None:
            return None
        t = items.type
        if not isinstance(t, (ListType, ArrayType)) or t.is_bytes or bounds.step is not None:
            self.diag.error(code="SC0411", message=f"`{ast.unparse(target)}` cannot be assigned", node=target,
                            hint="write the items one by one" if bounds.step is not None else
                            "put the parts together: `data = data[:2] + new_data`")
            return None
        found = self.slice_bounds(bounds)
        added = (self.extension(t=ListType(item=t.item, max=t.max if isinstance(t, ListType) else t.count), node=value)
                 if value is not None else None)
        if (found is None or (value is not None and added is None)
            or not self.check_mutable(place=items, node=target.value)):
            return None
        start, stop = found
        if isinstance(t, ArrayType):
            size = added.type.count if added is not None and isinstance(added.type, ArrayType) else None
            constants = [b.value if isinstance(b, ir.IntConst) else None for b in found]
            first, last, _ = slice(*constants).indices(t.count)
            if any(b is not None and not isinstance(b, ir.IntConst) for b in found) or size != max(last - first, 0):
                self.diag.error(code="SC0306",
                                message=f"{t} always keeps its size, so the new part must have the same size",
                                node=target,
                                hint="use constant bounds, and as many values")
                return None
            start, stop = (ir.IntConst(value=first, type=U64, span=span),
                           ir.IntConst(value=max(first, last), type=U64, span=span))
        if added is not None:
            self.store_items(items=items, added=added)
        self.changed(place=items, in_list=True, shifts=True)
        path = path_of(items)
        if path is not None and is_mutable(t.item):
            self.check_replaced(path=(*path, "*"), node=target)
        return ir.Replace(items=items, start=start, stop=stop, value=added, span=span)

    def assign(self, target: ast.expr, value: ast.expr, ann: ValueType | None, span: Span) -> ir.Stmt | None:
        if isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Slice):
            return self.assign_slice(target=target, value=value, span=span)
        if not isinstance(target, ast.Name):
            place = self.place(target)
            if place is None:
                self.report_errors(value)
                return None
            if self.is_filter(t=place.type, target=target, value=value):
                return self.filter(items=place, target=target, value=value, span=span)
            v = self.expect(node=value, t=place.type)
            if v is None:
                return None
            if isinstance(place, ir.Index) and isinstance(place.base.type, DictType):
                return self.dicts.put(items=place.base, key=place.index, value=v, node=target)
            self.store_part(place=place, value=v)
            self.check_replaced(path=path_of(place), node=target)
            self.changed(place)
            return ir.Assign(target=place, value=v, span=span)

        target = self.unnamed(target)
        name = target.id
        existing = self.lookup(name)
        if existing is None and not self.check_new_name(name=name, target=target):
            return None
        if existing is not None and existing.transaction is not None:
            self.diag.error(code="SC0410", message=f"`{name}` is an instruction and cannot get a new value",
                            node=target,
                            hint="use another name")
            return None
        if existing is not None and existing.function is not None:
            self.diag.error(code="SC0410", message=f"`{name}` is a function and cannot get a new value", node=target,
                            hint="use another name")
            return None
        if existing is not None:
            if ann is not None:
                self.diag.error(code="SC0203", message=f"`{name}` is already defined", node=target,
                                hint="annotate a variable only where it is first assigned")
                return None
            if self.is_filter(t=existing.type, target=target, value=value):
                return self.filter(items=ir.Local(name=name, type=existing.type, span=Span.of(target)), target=target,
                                   value=value, span=span)
            v = self.expect(node=value, t=existing.type)
            if v is None:
                return None
            existing.fresh = existing.fresh and self.is_fresh(v)
            existing.has_shared_parts = existing.has_shared_parts or self.has_shared_parts(v)
            existing.origins += self.origins(v)
            self.remember_copies(path=("", name), origins=self.origins(v))
            self.forget_stale(name)
            self.share(v)
            self.check_replaced(path=("", name), node=target)
            return ir.Assign(target=ir.Local(name=name, type=existing.type, span=Span.of(target)), value=v, span=span)

        if self.rest is not None and isinstance(value, ast.Subscript) and isinstance(value.value, ast.Name) \
                and value.value.id == self.rest.name:
            index = self.index_value(value.slice)
            if index is None:
                return None
            account = self.rest_account(name=name, node=target)
            if account.account is not None:
                self.diag.error(code="SC0418", message=f"`{self.rest.name}` can only be used in a `for` loop",
                                node=value,
                                hint=f"for {name} in {self.rest.name}: ...  (or take `{name}` as a parameter of its own)")
                return None
            self.accounts[name] = account
            return ir.LetAccount(account=account, rest=self.rest, index=index, span=span)
        if ann is None and self.gives_instruction(value):
            found = self.instruction(value)
            if found is None:
                return None
            self.scopes[-1][name] = Variable(type=U64, transaction=found[0])
            return ir.Let(name=name, type=U64, value=found[1], span=span)
        if ann is None and name in self.other_branch and self.needs_type(value):
            ann = self.other_branch[name].type
        if ann is not None:
            v = self.expect(node=value, t=ann)
        else:
            typed = self.expr(value)
            if isinstance(typed, Literal):
                self.diag.error(code="SC0307", message=f"cannot infer the integer type of `{name}`", node=target,
                                hint=f"annotate it, e.g. `{name}: u64 = {ast.unparse(value)}`")
                return None
            v = typed
        if v is None:
            return None
        self.scopes[-1][name] = Variable(type=v.type, fresh=self.is_fresh(v), has_shared_parts=self.has_shared_parts(v),
                                         origins=self.origins(v))
        self.remember_copies(path=("", name), origins=self.origins(v))
        self.forget_stale(name=name, is_new=True)
        self.share(v)
        let = ir.Let(name=name, type=v.type, value=v, span=span)
        self.homes.declare(variable=self.scopes[-1][name], statement=let)
        return let

    def new_variable(self, name: str, value: ir.Expr) -> ir.Stmt:
        """A temporary variable with this value."""
        self.scopes[-1][name] = Variable(type=value.type, fresh=self.is_fresh(value),
                                         has_shared_parts=self.has_shared_parts(value), origins=self.origins(value))
        return ir.Let(name=name, type=value.type, value=value, span=value.span)

    def is_filter(self, t: ValueType, target: ast.expr, value: ast.expr) -> bool:
        """True if ``target = value`` only removes items of a list or dict."""
        if isinstance(t, DictType):
            return self.dicts.is_filter(target=target, value=value)
        return isinstance(t, ListType) and self.idioms.is_filter(target=target, value=value)

    def filter(self, items: ir.Place, target: ast.expr, value: ast.expr, span: Span) -> ir.Stmt | None:
        """``items = [item for item in items if condition]``. The items may be
        shared, because the old list is gone afterwards. For other variables
        this is like removing items: the ones that are left have new places."""
        left: ir.Expr | None
        if isinstance(value, ast.DictComp):
            left = self.dicts.comprehension(node=value, t=items.type, is_filter=True)
        else:
            assert isinstance(items.type, ListType) and isinstance(value, ast.ListComp)
            left = self.idioms.comprehension(node=value, t=items.type, is_filter=True)
        if left is None:
            return None
        self.changed(place=items, in_list=True, shifts=True)
        self.check_replaced(path=path_of(items), node=target)
        return ir.Assign(target=items, value=left, span=span)

    def needs_type(self, node: ast.expr) -> bool:
        """True if ``name = node`` does not say what type the variable has."""
        is_none = isinstance(node, ast.Constant) and node.value is None
        return is_none or isinstance(node, (ast.List, ast.ListComp)) or is_choice_of_numbers(node) \
            or isinstance(self.quiet(node), Literal)

    def is_fresh(self, value: ir.Expr) -> bool:
        """False if Python would share a mutable value that is stored
        elsewhere, where the compiled program has a copy."""
        if not is_mutable(value.type):
            return True
        match value:
            case ir.Compute():
                return self.is_made_here(value) or self.is_fresh(value.result)
            case ir.Some():
                return self.is_fresh(value.value)
            case ir.IfExpr():
                return self.is_fresh(value.then) and self.is_fresh(value.else_)
            case ir.Call():
                return value.function.returns_fresh
            case ir.Local():
                variable = self.lookup(value.name)
                return variable is not None and variable.fresh
            case ir.StructField(base=ir.Local(name=name)) if is_temporary(name):
                # `a, b = function()`: nothing else has the parts of the tuple.
                variable = self.lookup(name)
                return variable is not None and variable.fresh and not variable.has_shared_parts
        return isinstance(value, _FRESH)

    def is_made_here(self, value: ir.Compute) -> bool:
        """True if the result is a variable of these statements alone, not
        something that existed before."""
        root = ir.root(value.result)
        return isinstance(root, ir.Local) and is_temporary(root.name) and self.lookup(root.name) is None

    def has_shared_parts(self, value: ir.Expr) -> bool:
        """True if a part of ``value`` is not fresh, or is a variable."""
        match value:
            case ir.Compute():
                return not self.is_made_here(value) and self.has_shared_parts(value.result)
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

    def origins(self, value: ir.Expr, part: PlacePath = ()) -> list[Origin]:
        """What ``value`` is a copy of, as a whole or in parts. ``part`` is
        where it is stored in its variable."""
        if not is_mutable(value.type):
            return []
        match value:
            case ir.Compute():
                return self.origins(value=value.result, part=part) if not self.is_made_here(value) else []
            case ir.Some():
                return self.origins(value=value.value, part=part)
            case ir.IfExpr():
                return [*self.origins(value=value.then, part=part), *self.origins(value=value.else_, part=part)]
            case ir.StructNew():
                names = [name for name, _ in value.type.fields]
                return [o for name, v in zip(names, value.values) for o in self.origins(value=v, part=(*part, name))]
            case ir.ListNew():
                return [o for i, v in enumerate(value.items) for o in self.origins(value=v, part=(*part, str(i)))]
            case ir.Call():
                found = [o for origin in value.function.returned for o in self.at_caller(origin=origin, call=value)]
                return [Origin(part=(*part, *o.part), place=o.place) for o in found]
            case ir.Pop():
                # The item is gone from the list, but may be stored elsewhere.
                popped_from = path_of(value.items)
                return self.same_objects(path=(*popped_from, "*"), part=part) if popped_from is not None else []
        path = path_of(value)
        root = ir.root(value)
        if isinstance(root, ir.Arg):
            path = (f"@{root.param.name}", *path_of_argument(value))
        if path is None:
            return []
        if isinstance(value, ir.StructField) and isinstance(root, ir.Local) and is_temporary(root.name):
            return self.same_objects(path=path, part=part)  # the tuple itself is gone
        return [Origin(part=part, place=path), *self.same_objects(path=path, part=part)]

    def same_objects(self, path: PlacePath, part: PlacePath = ()) -> list[Origin]:
        """Other places with the object that is at ``path``, or parts of it."""
        variable = self.lookup(path[1]) if path[0] == "" else None
        known = [((*path[:2], *o.part), o.place) for o in variable.origins] if variable is not None else []
        known += [link for a, b in self.flow.links for link in ((a, b), (b, a))]
        found = []
        for place, other in known:
            if overlaps(a=place, b=path):
                found.append(Origin(part=(*part, *place[len(path):]), place=(*other, *path[len(place):])))
        return found

    def at_caller(self, origin: ir.Origin, call: ir.Call) -> list[Origin]:
        """A place in a function, by the names that its caller uses."""
        name, *inner = origin.place
        if name.startswith("#"):
            return [Origin(part=origin.part, place=origin.place)]  # a constant is the same everywhere
        if call.receiver is not None and name == "self":
            return [Origin(part=origin.part, place=(call.receiver.name, *inner))]
        for param, argument in zip(call.function.params, call.args):
            if isinstance(argument, ir.AccountParam):
                if param.name == name:
                    return [Origin(part=origin.part, place=(argument.name, *inner))]
            elif f"@{param.name}" == name:
                return [Origin(part=(*origin.part, *o.part[len(inner):]), place=(*o.place, *inner[len(o.part):]))
                        for o in self.origins(argument) if overlaps(a=o.part, b=tuple(inner))]
        return []

    def link(self, a: PlacePath, b: PlacePath) -> None:
        """Python has one object at both places from now on."""
        if a == b and "*" not in a:
            return
        for place, other in ((a, b), (b, a)):
            variable = self.lookup(place[1]) if place[0] == "" else None
            if variable is not None:
                variable.origins.append(Origin(part=place[2:], place=other))
                variable.fresh = False
                return
        self.flow = replace(self.flow, links=self.flow.links | {(a, b)})
        self.all_links.add((a, b))

    def check_links(self, change: Change, statement: ast.stmt | None, links: frozenset[Link]) -> None:
        """The compiled program changes only one of two places that Python
        sees as the same object."""
        for a, b in links:
            for place, other in ((a, b), (b, a)):
                if Origin(part=other, place=place).after_change(change) is None or statement in self.shared_changes:
                    continue
                self.shared_changes.add(statement)
                assert statement is not None
                self.diag.error(
                    code="SC0411",
                    message=f"`{describe_path(place)}` and `{describe_path(other)}` are the same object in Python, "
                            "but this changes only one of them", node=statement,
                    hint="store a copy: `from copy import deepcopy`, then e.g. `account.a = deepcopy(account.b)`")

    @staticmethod
    def place_path(place: ir.Expr) -> PlacePath | None:
        """See ``path_of``."""
        return path_of(place)

    def changed(self, place: ir.Expr, in_list: bool = False, shifts: bool = False) -> None:
        """``place`` gets a new value, or its list changes."""
        path = path_of(place)
        if path is not None:
            self.apply_change(Change(place=path, in_list=in_list, shifts=shifts))

    def apply_change(self, change: Change) -> None:
        """Copies of what changes are out of date."""
        if change.place[0] != "":
            self.changes.add(change)
        stale: set[tuple[str, PlacePath]] = set()
        for scope in self.scopes:
            for name, variable in scope.items():
                parts = [origin.after_change(change) for origin in variable.origins]
                stale.update((name, part) for part in parts if part is not None)
                if change.shifts:
                    variable.origins = [origin.after_shift(change.place) for origin in variable.origins]
        self.flow = self.flow.merge(Flow(stale=frozenset(stale)))
        self.object_changes.append((change, self.statement))
        self.move_homes(change)
        self.check_links(change=change, statement=self.statement, links=self.flow.links)
        if change.shifts:
            links = {(shifted(place=a, items=change.place), shifted(place=b, items=change.place)) for a,
                     b in self.flow.links}
            self.flow = replace(self.flow, links=frozenset(links))

    def move_homes(self, change: Change) -> None:
        """After the change, some variables name objects that may be gone."""
        moved = set(self.flow.moved)
        for scope in self.scopes:
            for name, variable in scope.items():
                path = path_of(variable.home.place) if variable.home is not None else None
                if path is not None and is_moved(home=path, change=change):
                    moved.add(name)
        self.flow = replace(self.flow, moved=frozenset(moved))

    def forget_stale(self, name: str, is_new: bool = False) -> None:
        """The variable ``name`` has a new value."""
        self.flow = replace(self.flow, stale=frozenset(s for s in self.flow.stale if s[0] != name))
        self.move_homes(Change(("", name)))
        moved = self.flow.moved - {name} if is_new else self.flow.moved | {name}
        self.flow = replace(self.flow, moved=moved)

    def check_read(self, value: ir.Expr, node: ast.expr) -> None:
        """``value``, a place, is read as it is."""
        root = ir.root(value)
        path = path_of(value)
        if isinstance(root, ir.Arg):
            parts = path_of_argument(value)
            self.value_reads.add((root.param.name, parts))
        variable = self.lookup(root.name) if isinstance(root, ir.Local) else None
        if path is None or variable is None or not isinstance(root, ir.Local):
            return
        self.copy_reads.append((root.name, path[2:], node))
        self.check_up_to_date(name=root.name, part=path[2:], node=node)

    def check_up_to_date(self, name: str, part: PlacePath, node: ast.expr) -> None:
        """Python would see the change of the original through the variable."""
        if any(name == stale and overlaps(a=part, b=changed) for stale, changed in self.flow.stale):
            self.out_of_date(name=name, node=node)

    def out_of_date(self, name: str, node: ast.expr) -> None:
        variable = self.lookup(name)
        assert variable is not None
        original = describe_path(variable.origins[-1].place)
        self.diag.error(code="SC0422",
                        message=f"`{shown_name(name)}` is a copy of `{original}`, which has changed since", node=node,
                        hint=f"read `{original}` again, or keep the number you need in a variable before the change")

    def store_part(self, place: ir.Expr, value: ir.Expr, as_item: bool = False) -> None:
        """``value`` becomes ``place``, or an item of the list there."""
        root = ir.root(place)
        variable = self.lookup(root.name) if isinstance(root, ir.Local) else None
        path = path_of(place)
        if variable is not None and path is not None:
            variable.origins += self.origins(value=value, part=(*path[2:], "*") if as_item else path[2:])
            self.remember_copies(path=(*path, "*") if as_item else path, origins=self.origins(value))
        elif path is not None:
            self.store_in_account(path=(*path, "*") if as_item else path, origins=self.origins(value))
        if variable is not None and self.is_shared_part(value):
            variable.has_shared_parts = True
        self.share(value)

    def remember_copies(self, path: PlacePath, origins: Sequence[Origin]) -> None:
        """After ``b = a``, a change of ``b`` makes the variable ``a`` out of
        date, like a change of ``a`` does with ``b``."""
        for origin in origins:
            variable = self.lookup(origin.place[1]) if origin.place[0] == "" else None
            if variable is not None and origin.place[:2] != path[:2]:
                variable.origins.append(Origin(part=origin.place[2:], place=(*path, *origin.part)))

    def store_in_account(self, path: PlacePath, origins: Sequence[Origin]) -> None:
        if "*" not in path:
            kept = {link for link in self.flow.links if not any(place[:len(path)] == path for place in link)}
            self.flow = replace(self.flow, links=frozenset(kept))
        for origin in origins:
            self.link(a=(*path, *origin.part), b=origin.place)

    def store_items(self, items: ir.Expr, added: ir.Expr) -> None:
        """``items.extend(added)``"""
        assert isinstance(items.type, (ListType, ArrayType))
        if not is_mutable(items.type.item):
            return
        if isinstance(added, ir.ListNew):
            for item in added.items:
                self.store_part(place=items, value=item, as_item=True)
            return
        path, root = path_of(items), ir.root(items)
        origins = [Origin(part=(), place=(*o.place, "*")) for o in self.origins(added) if not o.part]
        origins += [Origin(part=o.part[1:], place=o.place) for o in self.origins(added) if o.part]
        variable = self.lookup(root.name) if isinstance(root, ir.Local) else None
        if variable is not None and path is not None:
            variable.origins += [Origin(part=(*path[2:], "*", *o.part), place=o.place) for o in origins]
            self.remember_copies(path=(*path, "*"), origins=origins)
            variable.has_shared_parts = True
        elif path is not None:
            self.store_in_account(path=(*path, "*"), origins=origins)
        self.share(added)

    def share(self, value: ir.Expr) -> None:
        """Another place gets ``value``. Python would see later changes of a
        variable in both places; the compiled program has two copies."""
        match value:
            case ir.Local() if is_mutable(value.type):
                variable = self.lookup(value.name)
                assert variable is not None
                variable.fresh = False
            case ir.Compute():
                if not self.is_made_here(value):
                    self.share(value.result)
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

    def changes_copy(self, node: ast.expr, is_place_known: bool = False) -> None:
        root = node
        while isinstance(root, (ast.Attribute, ast.Subscript)):
            root = root.value
        if is_place_known:
            self.diag.error(code="SC0411",
                            message=f"`{ast.unparse(root)}` is stored elsewhere, too, and cannot be changed inside "
                                    "a larger expression", node=node,
                            hint="change it in a statement of its own, e.g. `last = found.items.pop()`")
            return
        self.diag.error(code="SC0411",
                        message=f"`{ast.unparse(root)}` is a copy; changing it does not change the original", node=node,
                        hint="its value is also stored elsewhere: change that directly, e.g. "
                             "`poll.options[i].votes += 1`, or change the variable before storing it")

    def check_replaced(self, path: PlacePath | None, node: ast.AST) -> None:
        """Python would go on with the old list."""
        if path is None:
            return
        self.replaces.add(path)
        if any(is_inside(inner=looped, outer=path) for looped in self.iterated):
            self.diag.error(code="SC0420",
                            message=f"`{'.'.join(p for p in path[:2] if p)}` gets a new value inside a loop over it",
                            node=node, hint="loop over a copy: assign the list to a variable before the loop")

    def is_taken(self, name: str) -> bool:
        """True if ``name`` has a meaning here already."""
        is_parameter = name in self.accounts or name in self.args or (self.rest is not None and name == self.rest.name)
        return is_parameter or self.lookup(name) is not None or self.fe.is_global(name)

    def check_new_name(self, name: str, target: ast.AST) -> bool:
        """Checks that ``name`` can be a new local variable."""
        if name in self.accounts or name in self.args or (self.rest is not None and name == self.rest.name):
            self.diag.error(code="SC0410", message=f"cannot assign to parameter `{name}`", node=target,
                            hint=f"parameters are read-only; copy it into a local, e.g. `n = {name}`"
                            if name in self.args else "parameters are read-only")
            return False
        # Instructions cannot be called here, so their names are free.
        is_instruction = name in self.fe.instruction_names and name not in self.fe.functions
        if self.fe.is_global(name) and not is_instruction:
            self.diag.error(code="SC0410", message=f"cannot assign to `{name}`", node=target,
                            hint="the program already uses this name; choose another one")
            return False
        if self.lookup(name) is not None:
            self.diag.error(code="SC0203", message=f"`{name}` is already defined", node=target)
            return False
        return True

    def report_errors(self, node: ast.expr) -> None:
        """Look for errors in a value whose target is wrong. What only lacks
        a type because of that is no error."""
        if isinstance(node, (ast.List, ast.Tuple)):
            for item in node.elts:
                self.report_errors(item)
        elif is_choice_of_numbers(node) and isinstance(node, ast.IfExp):
            self.bool_expr(node.test)
        else:
            before = len(self.diag.items)
            self.expr(node)
            self.diag.items[before:] = [d for d in self.diag.items[before:] if d.code != "SC0307"]

    def aug_assign(self, s: ast.AugAssign) -> ir.Stmt | None:
        op = _BINOPS.get(type(s.op))
        if op is None:
            self.diag.error(code="SC0302", message=f"operator `{_symbol(s.op)}=` is not supported", node=s,
                            hint="use //= for integer division" if isinstance(s.op, ast.Div) else None)
            return None
        current: ir.Expr | None
        if isinstance(s.target, ast.Name):
            variable = self.lookup(s.target.id)
            parameter = self.args.get(s.target.id)
            grows = parameter is not None and is_mutable(parameter.type)
            if variable is None and not grows:
                if s.target.id in self.accounts or s.target.id in self.args:
                    self.check_new_name(name=s.target.id, target=s.target)
                else:
                    self.undefined(s.target)
                return None
            if variable is not None:
                current = ir.Local(name=s.target.id, type=variable.type, span=Span.of(s.target))
            else:
                assert parameter is not None
                current = ir.Arg(param=parameter, span=Span.of(s.target))  # Python adds to the list of the caller
        else:
            current = self.place(s.target)
        if current is None:
            self.report_errors(s.value)
            return None
        if isinstance(current.type, OptionType):
            current = ir.Unwrap(value=current, type=current.type.item, span=current.span)
        if isinstance(current.type, (DictType, SetType)):
            return self.dicts.assigned(items=current, op=s.op, value=s.value, node=s)
        if op is ir.BinOpKind.ADD and isinstance(current.type, (ListType, TextType)):
            added = self.extension(t=current.type, node=s.value, items=current)
            if added is None or not self.check_mutable(place=current, node=s.target):
                return None
            if isinstance(current.type, ListType):
                self.store_items(items=current, added=added)
            if isinstance(current.type, ListType) and current.type.is_bytes:
                self.check_replaced(path=path_of(current), node=s.target)  # `+=` makes a new `bytes`
            self.changed(place=current, in_list=is_mutable(current.type))
            return ir.Extend(items=current, value=added, span=Span.of(s))
        if not isinstance(current.type, IntType) or not isinstance(current, ir.Place):
            self.diag.error(code="SC0302", message=f"`{_symbol(s.op)}=` needs an integer, not {current.type}",
                            node=s.target)
            return None
        new = self.arithmetic(op=op, left=current, right_node=s.value, node=s)
        self.changed(current)
        return ir.Assign(target=current, value=new, span=Span.of(s), augmented=True) if new is not None else None

    def extension(self, t: ListType | TextType, node: ast.expr, items: ir.Expr | None = None) -> ir.Expr | None:
        """The value of ``items += value``: more items of the same type."""
        if isinstance(node, (ast.ListComp, ast.GeneratorExp)) and isinstance(t, ListType) and not t.is_bytes:
            path = path_of(items) if items is not None else None
            if isinstance(node, ast.GeneratorExp) and path is not None \
                    and any(self.changes_list(change=Change(path), node=g.iter) for g in node.generators):
                self.diag.error(code="SC0420", message="this list grows while it is read, which never ends", node=node,
                                hint="write `[...]` around it, so that Python makes the new items first")
                return None
            return self.idioms.comprehension(node=node, t=ListType(item=t.item, max=t.max))
        if isinstance(node, ast.List) and isinstance(t, ListType):
            return self.list_new(node=node, t=ArrayType(item=t.item, count=len(node.elts)))
        typed = self.value(node)
        if typed is None:
            return None
        value = self.plain(typed)
        assert not isinstance(value, Literal)
        same = isinstance(value.type, TextType) if isinstance(t, TextType) else (
            isinstance(value.type, (ListType, ArrayType)) and value.type.item == t.item)
        if not same:
            self.diag.error(code="SC0305", message=f"expected {t}, found {value.type}", node=node,
                            hint="add one item with `append(...)`" if isinstance(t, ListType) and not t.is_bytes
                            else None)
            return None
        return value

    def place(self, target: ast.expr) -> ir.Place | None:
        """A field or item that can be changed."""
        self.bases.add(target)  # written, not read
        value = self.value(target)
        if value is None:
            return None
        if not isinstance(value, (ir.FieldRef, ir.StructField, ir.Index, ir.Local)):
            self.diag.error(code="SC0411", message=f"`{ast.unparse(target)}` cannot be assigned", node=target,
                            hint="put the parts together: `items = items[:2] + new_items`"
                            if isinstance(value, ir.Slice) else None)
            return None
        if isinstance(value, ir.Index) and isinstance(value.base.type, (ListType, ArrayType)) \
                and value.base.type.is_bytes:
            self.diag.error(code="SC0411", message="bytes cannot be changed in place", node=target,
                            hint="use `list[u8]` instead of `bytes` to change single items")
            return None
        container = value.base if isinstance(value, (ir.StructField, ir.Index)) else value
        if isinstance(container.type, TupleType) and container is not value:
            self.diag.error(code="SC0411", message="a tuple cannot be changed", node=target,
                            hint="make a new one, or use a @struct class")
            return None
        return value if self.check_mutable(place=value, node=target, changed=container) else None

    def check_mutable(
        self, place: ir.Expr, node: ast.expr, changed: ir.Expr | None = None, is_home: bool = False,
    ) -> bool:
        """``changed`` is the object that changes, if not ``place`` itself:
        ``p`` in ``p.x = 1``. ``is_home``: a changed copy is written back."""
        text = ast.unparse(node)
        root = ir.root(place)
        if isinstance(root, ir.Local):
            variable = self.lookup(root.name)
            is_part = not isinstance(changed or place, ir.Local)
            is_copy = variable is not None and (not variable.fresh or (is_part and variable.has_shared_parts))
            can_store = is_home and variable is not None and variable.home is not None  # it is checked next
            if is_copy and is_mutable(root.type) and not can_store:
                assert variable is not None
                if self.homes.change(name=root.name, variable=variable, is_part=is_part, node=node):
                    return True
                self.changes_copy(node=node, is_place_known=variable.home is not None and not variable.has_shared_parts)
                return False
            if variable is not None:
                if not is_home and self.homes.is_twin(name=root.name, variable=variable):
                    # Two names for a new object: the first one sees the change.
                    self.homes.change(name=root.name, variable=variable, is_part=is_part, node=node)
                variable.changes.append(node)
            return True
        if isinstance(root, ir.Arg) and is_mutable(root.type) and not root.param.is_fixed:
            root.param.is_changed = True  # it is a list or struct of the caller
            return True
        if not isinstance(root, ir.FieldRef):
            hint = f"copy it into a local first: `x = {root.param.name}`" if isinstance(root, ir.Arg) else None
            self.diag.error(code="SC0411", message=f"`{text}` cannot be changed", node=node, hint=hint)
            return False
        acct = root.account
        assert acct.account is not None
        if acct.is_self:
            acct.writable = True  # the method changes its account
        elif not acct.writable:
            self.diag.error(code="SC0411", message=f"cannot write to `{acct.name}`: it is read-only", node=node,
                            hint=f"declare the parameter as `{acct.name}: Mut[{acct.account.name}]`")
            return False
        if root.field.implicit:
            self.diag.error(code="SC0411", message=f"`{text}` cannot be assigned", node=node,
                            hint="the bump of a PDA is set automatically when the account is created")
            return False
        if root.field.name in acct.account.seed_fields() and not acct.init:
            self.diag.error(code="SC0414", message=f"cannot change `{text}`: it is a seed of the account's address",
                            node=node,
                            hint="set seed fields in the instruction that creates the account, not in a method"
                            if acct.is_self else "seed fields are set when the account is created "
                                                 f"(`Init[{acct.account.name}]`) and never change")
            return False
        return True

    # ---- calls as statements -----------------------------------------------

    def expression_statement(self, s: ast.Expr) -> ir.Stmt | None:
        call = s.value
        if not isinstance(call, ast.Call):
            self.diag.error(code="SC0101", message="this expression has no effect", node=s,
                            hint="did you mean to assign it to a variable?")
            return None
        name = self.fe.resolve(call.func)
        call = self.without_names(call=call, name=name, known=_NAMED_PARAMS)
        local = self.closures.lambda_of(call.func)
        if local is not None:
            typed = self.closures.call_lambda(function=local, call=call)
            return (ir.ExprStmt(value=typed, span=Span.of(call)) if typed is not None
                    and not isinstance(typed, Literal) else None)
        if name == "require":
            return self.require(call)
        if name == "emit":
            return self.emit(call)
        if name in ACTIONS:
            return self.action(name=name, call=call)
        if isinstance(call.func, ast.Name) and call.func.id == "print" and not self.fe.visible("print"):
            return self.print_(call)
        dict_method = self.dicts.method(call)
        if dict_method is not None:
            return self.dicts.statement(node=call, name=dict_method)
        if isinstance(call.func, ast.Attribute) and call.func.attr in _LIST_METHODS:
            changed = self.list_change(func=call.func, call=call)
            if changed is not None or self.diag:
                return changed
        value = self.user_call(call)
        if value is not None:
            return ir.ExprStmt(value=value, span=Span.of(call))
        if self.is_unknown_call(call):
            self.unknown_call(call)
        return None

    def list_change(self, func: ast.Attribute, call: ast.Call) -> ir.Stmt | None:
        """``items.append(x)`` and the other methods that change a list."""
        if self.own_method(func) is not None:
            return None
        if func.attr in ("sort", "reverse"):
            return self.reorder(func=func, call=call)
        if func.attr == "remove":
            return self.remove(func=func, call=call)
        if func.attr == "pop":
            popped = self.pop(call)
            return ir.ExprStmt(value=popped, span=Span.of(call)) if popped is not None else None
        items = self.list_place(func)
        if items is None:
            return None
        bound = self.bind(call=call, what=func.attr, params=_LIST_METHODS[func.attr])
        if bound is None:
            return None
        assert isinstance(items.type, ListType)
        if func.attr == "clear":
            self.changed(place=items, in_list=True)
            return ir.Clear(items=items, span=Span.of(call))
        if func.attr == "extend":
            added = self.extension(t=items.type, node=bound["items"], items=items)
            if added is None:
                return None
            self.store_items(items=items, added=added)
            self.changed(place=items, in_list=True)
            return ir.Extend(items=items, value=added, span=Span.of(call))
        index = self.index_value(node=bound["index"], can_be_last=False) if func.attr == "insert" else None
        value = self.expect(node=bound["value"], t=items.type.item)
        if value is None or (index is None and func.attr == "insert"):
            return None
        self.store_part(place=items, value=value, as_item=True)
        self.changed(place=items, in_list=True, shifts=index is not None)
        if index is None:
            return ir.Append(items=items, value=value, span=Span.of(call))
        self.check_items_replaced(items=items, node=call)
        return ir.Insert(items=items, index=index, value=value, span=Span.of(call))

    def reorder(self, func: ast.Attribute, call: ast.Call) -> ir.Stmt | None:
        """``items.sort()`` and ``items.reverse()``"""
        self.bases.add(func.value)
        items = self.known(func.value)
        if items is None:
            return None
        if not isinstance(items.type, (ListType, ArrayType)) or items.type.is_bytes:
            self.diag.error(code="SC0303", message=f"{items.type} has no `{func.attr}`", node=func)
            return None
        order = self.idioms.sort_order(call=call, arguments=0) if func.attr == "sort" else (False, None)
        if func.attr == "reverse" and self.bind(call=call, what="reverse", params=[]) is None:
            return None
        if (order is None
            or (func.attr == "sort" and order[1] is None and not self.idioms.can_sort(t=items.type, node=call))):
            return None
        if not self.check_mutable(place=items, node=func.value):
            return None
        is_descending, key = order
        keys = self.idioms.keys(items=func.value, t=items.type, key=key, node=call) if key is not None else None
        if key is not None and keys is None:
            return None
        self.changed(place=items, in_list=True, shifts=True)
        path = path_of(items)
        if path is not None and is_mutable(items.type.item):
            self.check_replaced(path=(*path, "*"), node=call)
        if keys is not None:
            sort = self.idioms.sort(items=items, is_descending=is_descending, span=Span.of(call), keys=keys.result)
            return ir.If(cond=ir.BoolConst(value=True, span=sort.span), then=[*keys.stmts, sort], else_=[],
                         span=sort.span)  # a block of its own
        return self.idioms.sort(items=items, is_descending=is_descending, span=Span.of(call)) if func.attr == "sort" \
            else ir.Reverse(items=items, span=Span.of(call))

    def remove(self, func: ast.Attribute, call: ast.Call) -> ir.Stmt | None:
        """``items.remove(value)``: ``items.pop(items.index(value))``"""
        items = self.list_place(func)
        found = self.position(call=call, func=func) if items is not None else None
        if items is None or found is None:
            return None
        assert isinstance(items.type, ListType)
        self.changed(place=items, in_list=True, shifts=True)
        self.check_items_replaced(items=items, node=call)
        return ir.ExprStmt(value=ir.Pop(items=items, type=items.type.item, span=Span.of(call), index=found),
                           span=Span.of(call))

    def delete(self, s: ast.Delete) -> ir.Stmt | None:
        """``del items[index]``"""
        target = s.targets[0]
        if len(s.targets) != 1 or not isinstance(target, ast.Subscript):
            self.diag.error(code="SC0102", message="`del` removes one item of a list", node=s,
                            hint="for example `del items[0]`; variables end with their block, and `close_account` "
                                 "deletes accounts")
            return None
        if isinstance(target.slice, ast.Slice):
            return self.assign_slice(target=target, value=None, span=Span.of(s))
        if self.dicts.type_at(target.value) is not None:
            return self.dicts.delete(target=target, node=s)
        items = self.growing_list(node=target.value, what="del")
        index = self.index_value(target.slice)
        if items is None or index is None:
            return None
        popped = self.pop_at(items=items, index=index, node=s)
        return ir.ExprStmt(value=popped, span=Span.of(s))

    def pop_at(self, items: ir.Expr, index: ir.Expr | None, node: ast.AST) -> ir.Pop:
        assert isinstance(items.type, ListType)
        self.changed(place=items, in_list=True, shifts=index is not None)
        if index is not None:
            self.check_items_replaced(items=items, node=node)
        return ir.Pop(items=items, type=items.type.item, span=Span.of(node), index=index)

    def check_items_replaced(self, items: ir.Expr, node: ast.AST) -> None:
        """Items of the list move, so a loop over a list inside one would go
        on in another list."""
        path = path_of(items)
        assert isinstance(items.type, ListType)
        if path is not None and is_mutable(items.type.item):
            self.check_replaced(path=(*path, "*"), node=node)

    def position(self, call: ast.Call, func: ast.Attribute) -> ir.Position | None:
        """``items.index(value)``, and the parts of ``items.count(value)``"""
        items = self.known(func.value)
        bound = self.bind(call=call, what=func.attr, params=["value"])
        if items is None or bound is None:
            return None
        if not isinstance(items.type, (ListType, ArrayType)) or items.type.is_bytes:
            self.diag.error(code="SC0303", message=f"{items.type} has no `{func.attr}`", node=func)
            return None
        value = self.expect(node=bound["value"], t=items.type.item)
        return ir.Position(item=value, items=items, span=Span.of(call)) if value is not None else None

    def list_place(self, func: ast.Attribute) -> ir.Expr | None:
        return self.growing_list(node=func.value, what=func.attr)

    def growing_list(self, node: ast.expr, what: str) -> ir.Expr | None:
        """A list with a ``Max`` size that may be changed here."""
        self.bases.add(node)
        items = self.known(node)
        if items is None:
            return None
        if not isinstance(items.type, ListType) or items.type.is_bytes:
            hint = "add bytes with `data += bytes([value])`; remove all with `data = b\"\"`" if isinstance(
                items.type, ListType) else None
            self.diag.error(code="SC0303", message=f"{items.type} has no `{what}`", node=node,
                            hint=hint or "only lists with a `Max(...)` size can grow and shrink")
            return None
        return items if self.check_mutable(place=items, node=node) else None

    def pop(self, call: ast.Call) -> ir.Pop | None:
        assert isinstance(call.func, ast.Attribute)
        items = self.list_place(call.func)
        bound = self.bind(call=call, what="pop", params=[], optional=["index"])
        if items is None or bound is None:
            return None
        index = self.index_value(bound["index"]) if "index" in bound else None
        if index is None and "index" in bound:
            return None
        return self.pop_at(items=items, index=index, node=call)

    def bind(
        self, call: ast.Call, what: str, params: Sequence[str], optional: Sequence[str] = (),
        keyword_only: frozenset[str] = frozenset(),
    ) -> dict[str, ast.expr] | None:
        """Match positional and keyword arguments to parameter names."""
        names = [*params, *optional]
        positional = [name for name in names if name not in keyword_only]
        given: dict[str, ast.expr] = dict(zip(positional, call.args))
        problem = None
        if len(call.args) > len(positional):
            count = "one argument" if len(positional) == 1 else f"{len(positional) or 'no'} arguments"
            count += " without a name" if keyword_only else ""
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
            self.diag.error(code="SC0409", message=f"`{what}` {problem}", node=call, hint=f"usage: {what}({usage})")
            return None
        return given if self.check_argument_order(given=given, names=names) else None

    def without_names(self, call: ast.Call, name: str | None, known: Mapping[str, list[str]]) -> ast.Call:
        """``require(message="no", condition=test)`` as ``require(test, "no")``. A call with wrong names
        stays as it is, for the error of the function."""
        params = known.get(name or "", [])
        given: dict[str | None, ast.expr] = dict(zip(params, call.args))
        names = [keyword.arg for keyword in call.keywords]
        is_complete = sorted([*given, *names], key=str) == sorted(params) and len(given) == len(call.args)
        if not names or not is_complete:
            return call
        values = {str(param): value for param, value in given.items()}
        values |= {str(keyword.arg): keyword.value for keyword in call.keywords}
        self.check_argument_order(given=values, names=params)
        return placed(new=ast.Call(func=call.func, args=[values[param] for param in params], keywords=[]), like=call)

    def check_argument_order(self, given: dict[str, ast.expr], names: Sequence[str]) -> bool:
        """Values are computed in the order of the parameters, and Python
        computes them as they are written. That matters if one changes
        something that another one reads."""
        computed = [n for n in given if not isinstance(given[n], (ast.Name, ast.Constant))]
        if computed == [n for n in names if n in computed] or not any(self.may_change(given[n]) for n in computed):
            return True
        self.diag.error(code="SC0409", message="these arguments change something, so their order matters",
                        node=given[computed[0]],
                        hint=f"write them in the order {', '.join(n for n in names if n in given)}, "
                             "or assign them to variables first")
        return False

    def is_fixed_value(self, node: ast.expr) -> bool:
        """True for a value that is the same whenever it is computed."""
        names = [n for n in ast.walk(node) if isinstance(n, ast.Name)]
        is_local = any(self.lookup(n.id) is not None or n.id in self.args or n.id in self.accounts for n in names)
        return _is_pure(node) and not is_local

    def may_change(self, node: ast.expr) -> bool:
        """True if evaluating ``node`` may change an account or a list."""
        for call in ast.walk(node):
            if isinstance(call, ast.NamedExpr):
                return True
            if isinstance(call, ast.keyword) and call.arg == "key" and not isinstance(call.value, ast.Lambda):
                called = placed(new=ast.Call(func=call.value, args=[], keywords=[]), like=node)
                if self.may_change(called):
                    return True
            local = self.closures.lambda_of(call.func) if isinstance(call, ast.Call) else None
            if local is not None and isinstance(local.node, ast.Lambda) and local.node not in self.closures.active:
                self.closures.active.append(local.node)
                found = self.may_change(local.node.body)
                self.closures.active.pop()
                if found:
                    return True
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
            self.diag.error(code="SC0409", message="require takes a condition and a message", node=call,
                            hint='for example: require(amount > 0, "amount must be positive")')
            return None
        return self.require_condition(test=call.args[0], message=call.args[1], node=call)

    def require_condition(self, test: ast.expr, message: ast.expr | None, node: ast.AST) -> ir.Stmt | None:
        """``require(test, "message")`` and ``assert test, "message"``."""
        text = f"failed: {ast.unparse(test)}" if message is None else self.error_message(message)
        if text is None:
            return None
        cond = self.condition(test)
        return ir.Require(cond=cond, error=self.fe.error_for(text), span=Span.of(node)) if cond is not None else None

    def raise_(self, s: ast.Raise) -> ir.Stmt | None:
        """``raise ValueError("message")``, with any exception of Python."""
        call = s.exc
        no_cause = s.cause is None or (isinstance(s.cause, ast.Constant) and s.cause.value is None)
        name = call.func if isinstance(call, ast.Call) and not call.args and not call.keywords else call
        if isinstance(name, ast.Name) and self.fe.visible(name.id) and name.id in self.fe.exceptions and no_cause:
            return ir.Raise(error=self.fe.error_for(self.fe.exceptions[name.id]), span=Span.of(s))
        is_valid = isinstance(call, ast.Call) and self.is_exception(call.func) and len(call.args) == 1 \
            and not call.keywords and no_cause
        if not is_valid:
            self.diag.error(code="SC0409", message="raise takes an exception of Python with a message", node=s,
                            hint='for example: raise ValueError("the amount is too large")')
            return None
        assert isinstance(call, ast.Call)
        text = self.error_message(call.args[0])
        return ir.Raise(error=self.fe.error_for(text), span=Span.of(s)) if text is not None else None

    def is_exception(self, node: ast.expr) -> bool:
        return isinstance(node, ast.Name) and self.fe.is_exception(node.id)

    def error_message(self, node: ast.expr) -> str | None:
        """The text of an error. It is part of the program, and has a code."""
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            self.diag.error(code="SC0409", message="the message of an error must be a string literal", node=node,
                            hint="to see values, print them first: print(f\"...\")")
            return None
        if not node.value:
            self.diag.error(code="SC0409", message="the message of an error cannot be empty", node=node)
            return None
        return node.value

    def emit(self, call: ast.Call) -> ir.Stmt | None:
        event_call = call.args[0] if len(call.args) == 1 and not call.keywords else None
        name = event_call.func.id if isinstance(event_call, ast.Call) and isinstance(event_call.func, ast.Name) else ""
        event = self.fe.events.get(name) if self.fe.visible(name) else None
        if event is None or not isinstance(event_call, ast.Call):
            self.diag.error(code="SC0409", message="emit takes one event", node=call,
                            hint="for example: emit(Deposited(amount=amount)), where Deposited is an @event class")
            return None
        values = self.field_values(call=event_call, name=name, fields=[(f.name, f.type) for f in event.fields])
        return ir.Emit(event=event, values=values, span=Span.of(call)) if values is not None else None

    def field_values(
        self, call: ast.Call, name: str, fields: Sequence[tuple[str, ValueType]],
    ) -> list[ir.Expr] | None:
        """The values given to a @struct or @event class, in field order."""
        bound = self.bind(call=call, what=name, params=[n for n, _ in fields if (name, n) not in self.fe.defaults],
                          optional=[n for n, _ in fields if (name, n) in self.fe.defaults])
        if bound is None:
            return None
        values = [self.expect(node=bound[n], t=t) if n in bound else self.fe.default_value(owner=name, name=n) for n,
                  t in fields]
        checked = [v for v in values if v is not None]
        return checked if len(checked) == len(values) else None

    def print_(self, call: ast.Call) -> ir.Stmt | None:
        """``print("text", value, f"text {value}")``: one line in the log."""
        if call.keywords:
            self.diag.error(code="SC0409", message="print takes no keyword arguments in Suncoil programs", node=call)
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
        return ir.Print(parts=parts, span=Span.of(call))

    def print_part(self, piece: ast.expr) -> str | ir.Expr | None:
        if isinstance(piece, ast.Constant) and isinstance(piece.value, str):
            return piece.value
        if isinstance(piece, ast.FormattedValue):
            if piece.conversion not in (-1, ord("s")):
                shown = self.type_of(piece.value)
                if not isinstance(shown, (IntType, BoolType)) and not isinstance(self.quiet(piece.value), Literal):
                    self.diag.error(code="SC0102", message="`!r` and `=` only work with numbers and True or False",
                                    node=piece,
                                    hint="write the name in the text: `f\"name: {name}\"`")
                    return None
            if piece.format_spec is not None:
                return self.texts.formatted(piece)
            piece = piece.value
        value = self.expr(piece)
        if value is None or isinstance(value, Literal):
            return str(value.value) if value is not None else None
        if isinstance(value, ir.NoneConst):
            return "None"
        shown = value.type.item if isinstance(value.type, OptionType) else value.type
        if isinstance(shown, (StructType, ListType, DictType, SetType, OptionType)) or (isinstance(shown, ArrayType) and shown.item != U8):
            self.diag.error(code="SC0305", message=f"cannot print {value.type}", node=piece,
                            hint="print its parts one by one")
            return None
        return value

    # ---- calls to the program's own functions ------------------------------

    def method_of(self, func: ast.Attribute) -> FunctionInfo | None:
        """The method in ``account.method`` or ``Class.method``."""
        if not isinstance(func.value, ast.Name):
            return None
        name = func.value.id
        if self.lookup(name) is None and name not in self.args and name in self.fe.class_nodes and self.fe.visible(name):
            found = self.fe.struct_methods.get((name, func.attr))
            return found if found is not None and found.is_static else None
        account = self.accounts.get(name)
        if account is None or account.account is None:
            return None
        key = (account.account.name, func.attr)
        return self.fe.methods.get(key) or self.fe.struct_methods.get(key)

    def struct_method(self, func: ast.Attribute) -> FunctionInfo | None:
        """The method in ``value.method``, for a struct or Enum variant."""
        if not any(name == func.attr for _, name in self.fe.struct_methods):
            return None
        t = without_none(self.type_of(func.value))
        return self.fe.struct_methods.get((t.name, func.attr)) if isinstance(t, (StructType, EnumType)) else None

    def type_of(self, node: ast.expr) -> ValueType | None:
        """The type of a value, also if it is the result of a call, which
        cannot be looked at twice."""
        if not isinstance(node, ast.BinOp):
            return self.find_type(node)
        # Each part of a long sum asks for the type of the parts before it.
        if node not in self.types_of_sums:
            self.types_of_sums[node] = self.find_type(node)
        return self.types_of_sums[node]

    def find_type(self, node: ast.expr) -> ValueType | None:
        """See ``type_of``."""
        if _is_pure(node):
            value = self.quiet_value(node)
            return value.type if value is not None else None
        if isinstance(node, ast.Call):
            info = self.called_function(node)
            if info is not None:
                return info.function.returns
            text_method = self.texts.method(node)
            if text_method is not None:
                return self.texts.type_of(node=node, name=text_method)
            dict_method = self.dicts.method(node)
            if dict_method is not None:
                return self.dicts.type_of(node=node, name=dict_method)
            if self.idioms.is_call(node=node, name="str") or self.idioms.is_call(node=node, name="chr"):
                return TextType(MAX_FORMATTED)
            if isinstance(node.func, ast.Attribute) and node.func.attr == "pop":
                items = self.type_of(node.func.value)
                return items.item if isinstance(items, ListType) else None
            name = node.func.id if isinstance(node.func, ast.Name) and self.fe.visible(node.func.id) else ""
            number = INT_TYPES.get(self.fe.resolve(node.func) or "")
            return number or self.fe.structs.get(name) or self.fe.enums.get(name)
        if isinstance(node, ast.JoinedStr) or (
                isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and isinstance(self.type_of(node.left), TextType)):
            return TextType(MAX_FORMATTED)
        if isinstance(node, (ast.Attribute, ast.Subscript)):
            t = self.type_of(node.value)
            if isinstance(t, TextType) and isinstance(node, ast.Subscript):
                return t
            if isinstance(node, ast.Attribute):
                return t.field(node.attr) if isinstance(t, StructType) else None
            if isinstance(t, DictType):
                return t.value
            return t.item if isinstance(t, (ListType, ArrayType)) and not isinstance(node.slice, ast.Slice) else None
        return None

    def own_method(self, func: ast.Attribute) -> FunctionInfo | None:
        """A method that the program defines, for an account or a value."""
        return self.method_of(func) or self.struct_method(func)

    def quiet_value(self, node: ast.expr) -> ir.Expr | None:
        """``node`` as it will be, without reporting anything. For values
        without calls, which can be looked at twice."""
        typed = self.quiet(node)
        return typed if not isinstance(typed, Literal) else None

    def quiet(self, node: ast.expr) -> Typed | None:
        if not _is_pure(node):
            return None
        errors, reads = len(self.diag.items), len(self.copy_reads)
        kept = (set(self.value_reads), self.reads_bump, self.uses_self_account, self.uses_self_state)
        typed = self.expr(node)
        self.diag.items[errors:] = [error for error in self.diag.items[errors:] if error in self.fe.kept]
        del self.copy_reads[reads:]
        self.value_reads, self.reads_bump, self.uses_self_account, self.uses_self_state = kept
        return typed

    def constant_number(self, node: ast.expr) -> int | None:
        """The value of a number that is known when the program is compiled."""
        typed = self.quiet(node)
        return typed.value if isinstance(typed, (Literal, ir.IntConst)) else None

    def changes_list(self, change: Change, node: ast.expr) -> bool:
        """True if ``change`` adds or removes items of the list ``node``, or
        puts another one there."""
        items = self.quiet_value(node)
        path = path_of(items) if items is not None else None
        if path is None or not overlaps(a=change.place, b=path):
            return False
        return len(change.place) < len(path) or (len(change.place) == len(path))

    def called_function(self, call: ast.Call) -> FunctionInfo | None:
        info: FunctionInfo | None = None
        if isinstance(call.func, ast.Attribute):
            info = self.own_method(call.func)
        elif isinstance(call.func, ast.Name):
            variable = self.lookup(call.func.id)
            if variable is not None and variable.function is not None:
                is_lambda = isinstance(variable.function.node, ast.Lambda)
                info = self.closures.info_of(function=variable.function, call=call) if not is_lambda else None
            elif self.fe.visible(call.func.id):
                info = self.fe.functions.get(call.func.id)
        if info is None or not info.variadic:
            return info
        return self.fe.version(info=info, room=self.room_for(info=info, call=call))

    def room_for(self, info: FunctionInfo, call: ast.Call) -> int:
        """How many values a call can give to ``*args``."""
        rest = call.args[self.positional_count(info):]
        if len(rest) == 1 and isinstance(rest[0], ast.Starred):
            t = self.type_of(rest[0].value)
            return t.max if isinstance(t, ListType) else t.count if isinstance(t, ArrayType) else 1
        return len(rest)

    @staticmethod
    def positional_count(info: FunctionInfo) -> int:
        """How many parameters are before ``*args``, without ``self``."""
        args = info.node.args
        has_self = not info.is_static and info.source is not None and info.source[1] is not None
        return len(args.posonlyargs) + len(args.args) - has_self

    def is_builtin(self, name: str) -> bool:
        """True unless the program gives the name another meaning."""
        return not self.fe.visible(name)

    def is_unknown_call(self, call: ast.Call) -> bool:
        return self.called_function(call) is None

    def unknown_call(self, node: ast.Call) -> None:
        text = ast.unparse(node.func)
        if self.diag and isinstance(node.func, ast.Name) and self.lookup(node.func.id) is not None:
            return  # a nested function, whose error is reported
        if text in FUNCTIONS:
            self.diag.error(code="SC0201", message=f"`{text}` is not imported", node=node,
                            hint=f"add `from suncoil import {text}`")
        elif text in self.fe.instruction_names:
            self.diag.error(code="SC0102", message=f"`{text}` is an instruction and cannot be called from the program",
                            node=node,
                            hint="move the shared code into a function without a decorator")
        else:
            if text in self.gone:
                self.diag.error(code="SC0201", message=f"`{text}` {self.gone[text]}", node=node)
                return
            known = [*self.fe.functions, *self.fe.module.imports, *_BUILTINS]
            self.diag.error(code="SC0102", message=f"calling `{text}` is not supported", node=node,
                            hint=self.instead_of_call(node) or suggest(name=text, known=known)
                            or f"programs can call their own functions, what `suncoil` provides, and {', '.join(_BUILTINS)}")

    def instead_of_call(self, node: ast.Call) -> str | None:
        """What to write instead of a function or method of Python."""
        func = node.func
        if isinstance(func, ast.Name):
            return _INSTEAD_OF_CALL.get(func.id)
        if isinstance(func, ast.Name) and func.id == "super":
            return "`super().name(...)` calls a method that the base class has"
        if isinstance(func, ast.Attribute) and ast.unparse(func.value) == "super()":
            return f"the base class has no method `{func.attr}`"
        if isinstance(func, ast.Attribute) and any(name == func.attr for _, name in self.fe.struct_methods):
            return f"assign `{ast.unparse(func.value)}` to a variable first"
        return _INSTEAD_OF_CALL.get(f".{func.attr}") if isinstance(func, ast.Attribute) else None

    def property_value(self, node: ast.Attribute) -> ir.Call | None:
        """``vault.total``, where ``total`` is a method with ``@property``."""
        return self.user_call(call=placed(new=ast.Call(func=node, args=[], keywords=[]), like=node), is_property=True)

    def is_property(self, node: ast.Attribute) -> bool:
        found = self.own_method(node)
        return found is not None and found.is_property

    def user_call(self, call: ast.Call, is_property: bool = False) -> ir.Call | None:
        """A call to a function or method of the program. None if there is no
        such function, or after reporting an error."""
        info = self.called_function(call)
        if info is None:
            return None
        text = ast.unparse(call.func)
        if info.is_property and not is_property:
            self.diag.error(code="SC0409", message=f"`{text}` is a property, not a method", node=call,
                            hint=f"write `{text}`")
            return None
        if info.state == "checking":
            self.diag.error(code="SC0419", message=f"`{text}` calls itself", node=call,
                            hint="recursion is not supported, because Solana's call stack is small; use a loop")
            return None
        self.fe.check_function(info)
        function = info.function
        if self.fe.has_broken_return_type(info):
            return None
        receiver: ir.AccountParam | None = None
        if function.self_ is not None:
            assert isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name)
            receiver = self.accounts[call.func.value.id]
            if (not self.check_open(account=receiver, node=call)
                or not self.check_receiver(receiver=receiver, function=function, text=text, call=call)):
                return None
            if info.uses_state and receiver.init and receiver.account is not None and receiver.account.pda:
                self.diag.error(code="SC0418",
                                message=f"`{receiver.name}` is created when the instruction ends, and `{text}` "
                                        "needs its account before", node=call,
                                hint="call it in a later instruction")
                return None
            if function.uses_self_account:
                self.use_self(account=receiver, needs_state=info.uses_state)
        names = [p.name for p in function.params if p.name not in info.captured]
        given: dict[
            str, ast.expr] = {name: placed(new=ast.Name(id=name, ctx=ast.Load()), like=call) for name in info.captured}
        whole = call
        if info.variadic:
            count = self.positional_count(info)
            rest = call.args[count:]
            names.remove(info.variadic)
            is_list = len(rest) == 1 and isinstance(rest[0], ast.Starred)
            values = (rest[0].value if is_list and isinstance(rest[0], ast.Starred)
                      else ast.List(elts=rest, ctx=ast.Load()))
            if is_list and not isinstance(values, (ast.Call, ast.List)):
                values = ast.Subscript(value=values, slice=ast.Slice(), ctx=ast.Load())  # a tuple of its own
            given[info.variadic] = placed(new=values, like=call)
            call = placed(new=ast.Call(func=call.func, args=call.args[:count], keywords=call.keywords), like=call)
        if function.owner is not None and not info.is_static and isinstance(call.func, ast.Attribute):
            names.remove("self")
            given["self"] = call.func.value
        bound = self.bind(call=call, what=text, params=[n for n in names if (function.key, n) not in self.fe.defaults],
                          optional=[n for n in names if (function.key, n) in self.fe.defaults],
                          keyword_only=info.keyword_only)
        if bound is None:
            return None
        bound, call = {**given, **bound}, whole
        args: list[ir.Expr | ir.AccountParam] = []
        found_at: list[tuple[PlacePath, int, ast.expr]] = []  # places to change, and what had changed before each
        for p in function.params:
            if p.name not in bound:
                default = self.fe.default_value(owner=function.key, name=p.name)
                if default is None:
                    return None
                args.append(default)
                continue
            node = bound[p.name]
            arg = (self.account_argument(p=p, node=node, text=text) if isinstance(p, ir.AccountParam)
                   else self.expect(node=node, t=p.type))
            if arg is None:
                return None
            if isinstance(p, ir.DataParam) and p.is_changed and not isinstance(arg, ir.AccountParam) \
                    and not self.check_changed_argument(p=p, arg=arg, node=node, text=text):
                return None
            if isinstance(arg, ir.AccountParam) and arg.account is not None and (arg in args or arg is receiver):
                self.diag.error(code="SC0418", message=f"`{arg.name}` is passed to `{text}` twice", node=node)
                return None
            args.append(arg)
            path = path_of(arg) if not isinstance(arg, ir.AccountParam) else None
            if path is not None and isinstance(p, ir.DataParam) and p.is_changed:
                found_at.append((path, len(self.object_changes), node))
        if not all(self.check_still_there(*found, text) for found in found_at):
            return None
        if not self.check_overlap(info=info, receiver=receiver, args=args, nodes=bound, text=text):
            return None
        self.take_over_effects(info=info, receiver=receiver, args=args, call=call)
        if info.calls_programs:
            self.calls_program(call, *function.programs)
        if info.withdraws:
            self.withdraws = True
            self.flow = self.flow.merge(Flow(withdrawn=text))
        return ir.Call(function=function, receiver=receiver, args=args, span=Span.of(call))

    def check_changed_argument(self, p: ir.DataParam, arg: ir.Expr, node: ast.expr, text: str) -> bool:
        """A function changes this argument, so it must get the list or struct
        itself."""
        if isinstance(ir.root(arg), (ir.Local, ir.FieldRef, ir.Arg)):
            self.bases.add(node)
            return self.check_mutable(place=arg, node=node)
        is_place = isinstance(node, (ast.Name, ast.Attribute)) or (
            isinstance(node, ast.Subscript) and not isinstance(node.slice, ast.Slice))
        if not is_place and self.is_fresh(arg):
            return True  # nobody else sees the change
        found = self.type_of(node)
        if found is not None and found != p.type:
            self.diag.error(code="SC0305",
                            message=f"`{text}` changes `{p.name}`, so it needs exactly {p.type}, not {found}",
                            node=node,
                            hint="give both the same type")
        else:
            self.diag.error(code="SC0411",
                            message=f"`{ast.unparse(node)}` cannot be changed, but `{text}` changes `{p.name}`",
                            node=node,
                            hint="pass a variable")
        return False

    def check_still_there(self, path: PlacePath, change_count: int, node: ast.expr, text: str) -> bool:
        """Python finds the object before it evaluates the other arguments;
        the program finds it after them, so they must not move it."""
        for change, _ in self.object_changes[change_count:]:
            is_replaced = is_inside(inner=path, outer=change.place) and (path != change.place or not change.in_list)
            if is_replaced:
                self.diag.error(code="SC0420",
                                message=f"another argument of `{text}` changes `{describe_path(change.place)}`, "
                                        f"which has `{ast.unparse(node)}`", node=node,
                                hint="evaluate the other argument first, into a variable")
                return False
        return True

    def check_overlap(
        self, info: FunctionInfo, receiver: ir.AccountParam | None, args: list[ir.Expr | ir.AccountParam],
        nodes: dict[str, ast.expr], text: str,
    ) -> bool:
        """In Python, a function sees its changes of one argument also in
        another one that is, or contains, the same object."""
        accounts = {a.name for a in args if isinstance(a, ir.AccountParam)} | ({receiver.name} if receiver is not None else set())
        pairs = list(zip(info.function.params, args))
        for p, a in pairs:
            if isinstance(a, ir.AccountParam) or not isinstance(p, ir.DataParam) or not p.is_changed:
                continue
            path = path_of(a)
            if path is None:
                continue
            others = [(q.name, o.place) for q, b in pairs if q is not p and not isinstance(b, ir.AccountParam)
                      for o in self.origins(b)]
            same = [origin.place for origin in self.origins(a)]
            root = ir.root(a)
            named = self.lookup(root.name) if isinstance(root, ir.Local) else None
            if named is not None and not named.fresh:
                in_account = next((place[0] for place in same if place[0] in accounts), None)
                path = (in_account,) if in_account is not None else path
            found = next((name for name, other in others for place in [path, *same]
                          if overlaps(a=_any_item(place), b=_any_item(other))), None)
            if path[0] in accounts or found is not None:
                other = f"`{found}`" if found is not None else f"the account `{path[0]}`"
                node = nodes.get(p.name)
                self.diag.error(code="SC0418", message=f"`{text}` changes `{p.name}`, which is also in {other}",
                                node=node or info.node,
                                hint="pass only one of them, and what else it needs as numbers" if found is not None else
                                f"let it change `{path[0]}` directly")
                return False
        return True

    def take_over_effects(
        self, info: FunctionInfo, receiver: ir.AccountParam | None, args: list[ir.Expr | ir.AccountParam], call: ast.Call,
    ) -> None:
        """What a function does to the fields of its accounts happens here to
        the accounts it gets."""
        accounts = {p.name: a.name for p, a in zip(info.function.params, args) if isinstance(a, ir.AccountParam)}
        if receiver is not None:
            accounts["self"] = receiver.name
            if info.reads_bump:
                self.read_bump(account=receiver, node=call)
        places: dict[str, PlacePath] = {name: (account,) for name, account in accounts.items()}
        for p, a in zip(info.function.params, args):
            path = path_of(a) if not isinstance(a, ir.AccountParam) else None
            if isinstance(p, ir.DataParam) and p.is_changed and path is not None:
                places[f"@{p.name}"] = path
        for account, *rest in info.replaces:
            if account in places:
                self.check_replaced(path=(*places[account], *rest), node=call)
        changes = [replace(c, place=(*places[c.place[0]], *c.place[1:])) for c in info.changes if c.place[0] in places]
        for p, a in zip(info.function.params, args):
            is_itself = isinstance(p, ir.DataParam) and p.is_changed  # it sees the changes
            if not isinstance(a, ir.AccountParam) and not is_itself:
                self.check_argument_kept(name=p.name, origins=self.origins(a), changes=changes, info=info, call=call)
        for change in changes:
            self.apply_change(change)
        called = ir.Call(function=info.function, receiver=receiver, args=args, span=Span.of(call))
        for first, second in info.links:
            for one in self.at_caller(origin=Origin(part=(), place=first), call=called):
                for other in self.at_caller(origin=Origin(part=(), place=second), call=called):
                    # At most one of them is only a part of the object.
                    self.link(a=(*one.place, *other.part), b=(*other.place, *one.part))

    def check_argument_kept(
        self, name: str, origins: list[Origin], changes: list[Change], info: FunctionInfo, call: ast.Call,
    ) -> None:
        """A function must not change what it also gets as a copy and reads."""
        for origin in origins:
            for change in changes:
                part = origin.after_change(change)
                if part is not None and any(name == n and overlaps(a=part, b=read) for n, read in info.value_reads):
                    self.diag.error(code="SC0422",
                                    message=f"`{ast.unparse(call.func)}` changes `{describe_path(change.place)}`, "
                                            f"and also gets a copy of it as `{name}`", node=call,
                                    hint=f"pass what it needs of `{name}` as numbers, or the index of the item")
                    return

    def check_operand_kept(self, value: ir.Expr, before: int, node: ast.AST) -> bool:
        """Python looks at the content of the left side of an operator after it
        has run the right side, which must not change it."""
        origins = self.origins(value)
        changed = [change.place for change, _ in self.object_changes[before:]
                   if any(origin.after_change(change) is not None for origin in origins)]
        if changed:
            self.diag.error(code="SC0422", message=f"the right side changes `{describe_path(min(changed))}`, "
                                                   "which the left side also uses", node=node,
                            hint="assign the right side to a variable first")
        return not changed

    def use_self(self, account: ir.AccountParam, needs_state: bool = True) -> None:
        """Methods get the data of ``self``, and the account only if they use it."""
        if account.is_self:
            self.uses_self_account = True
            self.uses_self_state = self.uses_self_state or needs_state

    def read_bump(self, account: ir.AccountParam, node: ast.AST) -> None:
        if account.is_self:
            self.reads_bump = True
        elif account.init:
            self.diag.error(code="SC0418",
                            message=f"the bump of `{account.name}` is not known before the instruction ends", node=node,
                            hint="the account is created then; use the bump in a later instruction")

    def check_receiver(self, receiver: ir.AccountParam, function: ir.Function, text: str, call: ast.Call) -> bool:
        """A method that changes its account needs a writable one."""
        assert function.self_ is not None and receiver.account is not None
        if not function.self_.writable:
            return True
        if receiver.is_self:
            receiver.writable = True
        elif not receiver.writable:
            self.diag.error(code="SC0411", message=f"`{text}` changes `{receiver.name}`, which is read-only", node=call,
                            hint=f"declare the parameter as `{receiver.name}: Mut[{receiver.account.name}]`")
            return False
        return True

    def account_argument(self, p: ir.AccountParam, node: ast.expr, text: str) -> ir.AccountParam | None:
        """An account passed on to a function parameter."""
        account = self.accounts.get(node.id) if isinstance(node, ast.Name) else None
        wanted = f"Mut[{type_name(p)}]" if p.writable and not p.payer else type_name(p)
        if account is None:
            self.diag.error(code="SC0418", message=f"`{p.name}` of {text} must be an account ({wanted})", node=node)
            return None
        self.use_self(account)
        if not self.check_open(account=account, node=node):
            return None
        same = account.kind is p.kind and account.account is p.account
        wallet = p.kind is ir.AccountKind.WALLET and account.kind is ir.AccountKind.SIGNER
        if not (same or wallet or p.kind is ir.AccountKind.ANY):
            self.diag.error(code="SC0418", message=f"`{p.name}` of {text} must be a {wanted}, not {type_name(account)}",
                            node=node)
            return None
        if p.address is not None and p.address != account.address:
            self.diag.error(code="SC0418", message=f"`{p.name}` of {text} accepts only one address", node=node,
                            hint=f"declare `{account.name}` with the same `At(...)`")
            return None
        if account.init and account.account is not None and account.account.pda:
            self.diag.error(code="SC0418",
                            message=f"`{account.name}` is created when the instruction ends and cannot be passed on",
                            node=node, hint="set its fields here, or with a method of its class")
            return None
        if account.account is not None and (account.writable or account.is_self) and p.account is None:
            # The function would work on the account's data, and the caller on its own copy.
            self.diag.error(code="SC0418",
                            message=f"`{account.name}` cannot be passed as `{type_name(p)}`, because its data "
                                    "may have changed here", node=node,
                            hint=f"declare `{p.name}: Mut[{account.account.name}]`, or pass "
                                 f"`address_of({account.name})` if the address is enough")
            return None
        if p.writable and account.is_self:
            account.writable = True
        if p.writable and not account.writable:
            self.diag.error(code="SC0411", message=f"`{text}` changes `{account.name}`, which is read-only", node=node,
                            hint=f"declare the parameter as `{account.name}: {wanted}`")
            return None
        return account

    # ---- calls to other programs, lamports, closing ------------------------

    def calls_program(self, node: ast.AST, *programs: ir.AccountKind) -> None:
        """Record a call to another program. Solana compares balances at that
        point and rejects the call if lamports were moved directly before."""
        self.programs.update(programs)
        if ir.AccountKind.TOKEN_PROGRAM in programs:
            # One instruction can use tokens of both programs.
            self.programs.add(ir.AccountKind.TOKEN_2022_PROGRAM)
        self.program_calls.append(node)
        self.check_order(node)

    def check_order(self, node: ast.AST) -> None:
        if self.flow.withdrawn is not None:
            self.diag.error(code="SC0415",
                            message=f"this must come before lamports are taken out of `{self.flow.withdrawn}`",
                            node=node,
                            hint="Solana rejects calls to other programs after a direct withdrawal; "
                                 "move transfers from signers, token calls and `invoke` up")

    def check_open(self, account: ir.AccountParam, node: ast.AST) -> bool:
        if account.name in self.flow.closed:
            self.diag.error(code="SC0417", message=f"`{account.name}` is already closed here", node=node)
            return False
        return True

    def action(self, name: str, call: ast.Call) -> ir.Stmt | None:
        shape: Action = ACTIONS[name]
        bound = self.bind(call=call, what=name, params=shape.params, optional=shape.optional)
        if bound is None:
            return None
        errors_before = len(self.diag.items)
        handler: Callable[[str, dict[str, ast.expr], ast.Call], ir.Stmt | None] = {
            "transfer_lamports": self.transfer_lamports,
            "close_account": self.close_account,
            "create_token_account": self.create_token_account,
            "create_mint": self.create_mint,
            "set_mint_authority": self.set_authority,
            "set_freeze_authority": self.set_authority,
            "invoke": self.invoke,
            "write": self.write,
            "create_account": self.create_account,
            "resize": self.resize,
        }.get(name, self.token_call)
        result = handler(name, bound, call)
        # A part whose declaration has an error is not reported again.
        assert result is not None or len(self.diag.items) > errors_before or errors_before or self.broken
        return result

    def account_of(
        self, action: str, role: str, node: ast.expr, kinds: Sequence[ir.AccountKind], wanted: str,
        writable: bool = True,
    ) -> ir.AccountParam | None:
        """The account passed as ``role`` of ``action``, checked for its kind."""
        account = self.accounts.get(node.id) if isinstance(node, ast.Name) else None
        if isinstance(node, ast.Name) and self.is_broken(node.id):
            return None
        if account is None:
            hint: str | None = None
            if isinstance(node, ast.IfExp):
                hint = "use an `if` statement, with a call for each account"
            elif isinstance(node, ast.Subscript):
                hint = f"give it a name first: `account = {ast.unparse(node)}`"
            self.diag.error(code="SC0418", message=f"`{role}` of {action} must be an account parameter", node=node,
                            hint=hint)
            return None
        self.use_self(account)
        if not self.check_open(account=account, node=node):
            return None
        if account.kind not in kinds:
            hint = "use transfer_tokens for tokens" if (
                action == "transfer_lamports" and account.kind is ir.AccountKind.TOKEN_ACCOUNT) else None
            self.diag.error(code="SC0418", message=f"`{role}` of {action} must be {wanted}, not a {type_name(account)}",
                            node=node,
                            hint=hint)
            return None
        if writable and account.is_self:
            account.writable = True  # the method changes its account
        if writable and not account.writable:
            self.diag.error(code="SC0411", message=f"{action} changes `{account.name}`, which is read-only", node=node,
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
        account = self.account_of(action=action, role=role, node=node, kinds=any_kind, wanted="an account",
                                  writable=writable)
        if account is None:
            return None
        if "seeds" in bound:
            if account.account is not None or account.kind is ir.AccountKind.SIGNER:
                self.diag.error(code="SC0418", message=f"`{account.name}` does not need `seeds`", node=bound["seeds"],
                                hint="`seeds` is for PDAs without data, declared as `AnyAccount` or `Wallet`")
                return None
            seeds = self.seed_values(bound["seeds"])
            return ir.PdaAuthority(account=account, seeds=seeds) if seeds is not None else None
        if account.kind is ir.AccountKind.SIGNER:
            return account
        if account.account is not None and account.account.pda:
            return account
        self.diag.error(code="SC0418", message=f"`{account.name}` cannot authorize {action}", node=node,
                        hint="it must be a signer, an account of this program that has `seeds()`, "
                             "or a PDA with `seeds=(...)`")
        return None

    def seed_values(self, node: ast.expr) -> list[ir.Expr] | None:
        if not isinstance(node, ast.Tuple):
            self.diag.error(code="SC0413", message="seeds must be a tuple", node=node,
                            hint='for example: seeds=("vault", owner.key)')
            return None
        return self.seed_list(nodes=node.elts, node=node)

    def seed_list(self, nodes: list[ast.expr], node: ast.AST) -> list[ir.Expr] | None:
        if len(nodes) > ir.MAX_SEEDS:
            self.diag.error(code="SC0413", message=f"too many seeds: {len(nodes)} (at most {ir.MAX_SEEDS})", node=node)
            return None
        seeds: list[ir.Expr] = []
        for e in nodes:
            value = self.typed_value(node=e, what="an integer seed")
            if value is None:
                return None
            size = ir.seed_size(value.type)
            if size is None or size > ir.MAX_SEED_LEN:
                self.diag.error(code="SC0413",
                                message=f"a seed can be at most {ir.MAX_SEED_LEN} bytes; this is a {value.type}",
                                node=e)
                return None
            seeds.append(value)
        return seeds

    def typed_value(self, node: ast.expr, what: str) -> ir.Expr | None:
        """A value to encode as bytes; bare integers have no width."""
        value = self.expr(node)
        if isinstance(value, Literal):
            self.diag.error(code="SC0413", message=f"{what} needs a type", node=node,
                            hint=f"give its width, e.g. `u8({ast.unparse(node)})`; its little-endian bytes are used")
            return None
        return value

    def hashed_value(self, node: ast.expr) -> ir.Expr | None:
        """A part of a hash or of a signed message, whose bytes others must be
        able to compute."""
        value = self.typed_value(node=node, what="an integer here")
        if value is not None and isinstance(value.type, OptionType):
            self.diag.error(code="SC0413", message=f"`{ast.unparse(node)}` can be None, so its bytes are not clear",
                            node=node,
                            hint="store it in a variable whose type has no `| None`, for example `known: u64 = maybe`; "
                                 "None then aborts")
            return None
        return value

    def constant_seed(self, node: ast.expr) -> bytes | None:
        """The bytes of a constant in ``seeds()`` of an account class."""
        is_constant = isinstance(node, (ast.Constant, ast.Name, ast.Attribute)) or (
            isinstance(node, ast.Call) and (self.fe.resolve(node.func) or "") in {*INT_TYPES, "Address"})
        value = self.typed_value(node=node, what="an integer seed") if is_constant else None
        data: bytes | None = None
        match value:
            case ir.IntConst():
                data = value.value.to_bytes(length=value.type.size, byteorder="little", signed=value.type.signed)
            case ir.TextConst():
                data = value.value.encode()
            case ir.BytesConst() | ir.AddressConst():
                data = value.value
        if data is None:
            if not is_constant or value is not None:
                self.diag.error(code="SC0413", message=f"`{ast.unparse(node)}` cannot be a seed", node=node,
                                hint="a seed is text, bytes, a typed constant such as `u8(1)`, "
                                     "or a field of the account, e.g. `self.owner`")
            return None
        if len(data) > ir.MAX_SEED_LEN:
            self.diag.error(code="SC0413",
                            message=f"a seed can be at most {ir.MAX_SEED_LEN} bytes; this one is {len(data)}",
                            node=node)
            return None
        return data

    def transfer_lamports(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        kinds = ir.AccountKind
        amount = self.expect(node=bound["amount"], t=U64)
        source_node = bound["source"]
        named = self.accounts.get(source_node.id) if isinstance(source_node, ast.Name) else None
        source: ir.Authority | None
        if named is not None and named.account is not None and "seeds" not in bound:
            source = self.account_of(action=name, role="source", node=source_node, kinds=[kinds.PROGRAM_ACCOUNT],
                                     wanted="", writable=True)
            if named.init:
                self.diag.error(code="SC0418",
                                message=f"`{named.name}` is created by this instruction and cannot be the source",
                                node=source_node)
                return None
        else:
            source = self.authority(action=name, role="source", bound=bound, writable=True)
        holders = [kinds.SIGNER, kinds.WALLET, kinds.PROGRAM_ACCOUNT, kinds.ANY]
        target = self.account_of(action=name, role="target", node=bound["target"], kinds=holders,
                                 wanted="a signer, wallet or account")
        if amount is None or source is None or target is None:
            return None
        if isinstance(source, ir.AccountParam) and source.account is not None:
            if source is target:
                self.diag.error(code="SC0418", message=f"`{source.name}` cannot send lamports to itself", node=call,
                                hint="source and target must be different accounts")
                return None
            self.withdraws = True
            self.flow = self.flow.merge(Flow(withdrawn=source.name))
        else:
            self.calls_program(call, kinds.SYSTEM_PROGRAM)
        return ir.TransferLamports(source=source, target=target, amount=amount, span=Span.of(call))

    def close_account(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        kinds = ir.AccountKind
        if not self.is_instruction or self.loop_depth > 0:
            self.diag.error(code="SC0417",
                            message="close_account can only be used directly in an instruction, outside loops",
                            node=call,
                            hint="do the rest of the work here, and close the account at the end of the instruction")
            return None
        account = self.account_of(action=name, role="account", node=bound["account"], kinds=[kinds.PROGRAM_ACCOUNT],
                                  wanted="an account of this program")
        holders = [kinds.SIGNER, kinds.WALLET, kinds.PROGRAM_ACCOUNT, kinds.ANY]
        target = self.account_of(action=name, role="target", node=bound["target"], kinds=holders,
                                 wanted="a signer, wallet or account")
        if account is None or target is None:
            return None
        if account.init or account is target:
            self.diag.error(code="SC0418", message=f"`{account.name}` cannot be closed here", node=call,
                            hint="it is created by this instruction" if account.init else "send the rent elsewhere")
            return None
        self.withdraws = True
        self.flow = self.flow.merge(Flow(withdrawn=account.name, closed=frozenset({account.name})))
        return ir.CloseAccount(account=account, target=target, span=Span.of(call))

    def token_call(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        """The calls whose accounts are token accounts and mints."""
        kinds = ir.AccountKind
        amount: ir.Expr | None = None
        if "amount" in bound:
            amount = self.expect(node=bound["amount"], t=U64)
            if amount is None:
                return None
        accounts: list[ir.AccountParam] = []
        mint: ir.AccountParam | None = None
        for role in bound:
            node = bound[role]
            allowed, wanted, writable = [kinds.TOKEN_ACCOUNT], "a TokenAccount", True
            if role == "account" and name in ("freeze_tokens", "thaw_tokens"):
                allowed = [kinds.TOKEN_ACCOUNT, kinds.ANY]  # it can be new, too
            if role in ("authority", "amount", "seeds"):
                continue
            if role == "mint":
                # It can be created by create_mint in this instruction.
                allowed, wanted = [kinds.MINT, kinds.ANY, kinds.SIGNER], "a Mint"
                writable = name in ("mint_tokens", "burn_tokens")
            elif role == "delegate":
                allowed, wanted, writable = list(kinds), "an account", False
            elif role == "target" and name == "close_token_account":
                allowed = [kinds.SIGNER, kinds.WALLET, kinds.PROGRAM_ACCOUNT, kinds.ANY]
                wanted = "a signer, wallet or account"
            elif role == "target":
                # An account created by create_token_account in this instruction.
                allowed = [kinds.TOKEN_ACCOUNT, kinds.ANY]
            account = self.account_of(action=name, role=role, node=node, kinds=allowed, wanted=wanted,
                                      writable=writable)
            if account is None:
                return None
            if role == "mint" and name == "transfer_tokens":
                mint = account
            else:
                accounts.append(account)
        authority = self.authority(action=name, role="authority", bound=bound)
        if authority is None:
            return None
        self.calls_program(call, kinds.TOKEN_PROGRAM)
        short = name.split("_")[0]
        order = [p for p in ACTIONS[name].params if p in bound and p not in ("authority", "amount")]
        by_role = dict(zip([r for r in bound if r in order], accounts))
        return ir.TokenCall(name=short, accounts=tuple(by_role[role] for role in order), authority=authority,
                            amount=amount, mint=mint, span=Span.of(call))

    def create_token_account(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        kinds = ir.AccountKind
        payer = self.account_of(action=name, role="payer", node=bound["payer"], kinds=[kinds.SIGNER], wanted="a Payer")
        account = self.account_of(action=name, role="account", node=bound["account"],
                                  kinds=[kinds.ANY, kinds.TOKEN_ACCOUNT],
                                  wanted="a Mut[AnyAccount]")
        owner = self.account_of(action=name, role="owner", node=bound["owner"], kinds=list(kinds), wanted="an account",
                                writable=False)
        mint = self.account_of(action=name, role="mint", node=bound["mint"],
                               kinds=[kinds.MINT, kinds.ANY, kinds.SIGNER], wanted="a Mint",
                               writable=False)
        if payer is None or account is None or owner is None or mint is None:
            return None
        self.calls_program(call, kinds.SYSTEM_PROGRAM, kinds.TOKEN_PROGRAM, kinds.ASSOCIATED_TOKEN_PROGRAM)
        return ir.CreateTokenAccount(payer=payer, account=account, owner=owner, mint=mint, span=Span.of(call))

    def set_authority(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        """set_mint_authority and set_freeze_authority"""
        mint = self.account_of(action=name, role="mint", node=bound["mint"],
                               kinds=[ir.AccountKind.MINT, ir.AccountKind.ANY, ir.AccountKind.SIGNER],
                               wanted="a Mint")
        authority = self.authority(action=name, role="authority", bound=bound)
        new_authority = self.expect(node=bound["new_authority"], t=OptionType(ADDRESS))
        if mint is None or authority is None or new_authority is None:
            return None
        self.calls_program(call, ir.AccountKind.TOKEN_PROGRAM)
        kind = "MINT_TOKENS" if name == "set_mint_authority" else "FREEZE_ACCOUNT"
        return ir.SetAuthority(kind=kind, mint=mint, authority=authority, new_authority=new_authority,
                               span=Span.of(call))

    def metadata(self, bound: dict[str, ast.expr], call: ast.Call) -> list[ir.Expr] | None:
        """The name, symbol and link of a new token."""
        if "name" not in bound:
            self.diag.error(code="SC0409", message="a token with a symbol or uri also needs a name", node=call,
                            hint='for example: name="Sun Coin", symbol="SUN", uri="https://..."')
            return None
        values: list[ir.Expr] = []
        for key in ("name", "symbol", "uri"):
            value = (self.value(bound[key]) if key in bound
                     else ir.TextConst(value="", type=TextType(0), span=Span.of(call)))
            if value is None:
                return None
            if not isinstance(value.type, TextType):
                self.diag.error(code="SC0305", message=f"`{key}` must be text, not {value.type}", node=bound[key])
                return None
            values.append(value)
        return values if self.check_buffer(values=values, where=call) else None

    def create_mint(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        kinds = ir.AccountKind
        payer = self.account_of(action=name, role="payer", node=bound["payer"], kinds=[kinds.SIGNER], wanted="a Payer")
        mint = self.authority(action=name, role="mint", bound=bound, writable=True)
        authority = self.expect(node=bound["authority"], t=ADDRESS)
        decimals = self.expect(node=bound["decimals"], t=U8)
        freeze_authority = (self.expect(node=bound["freeze_authority"], t=OptionType(ADDRESS))
                            if "freeze_authority" in bound
                            else None)
        if payer is None or mint is None or authority is None or decimals is None \
                or (freeze_authority is None and "freeze_authority" in bound):
            return None
        metadata: list[ir.Expr] | None = None
        if any(key in bound for key in ("name", "symbol", "uri")):
            metadata = self.metadata(bound=bound, call=call)
            if metadata is None:
                return None
            self.needs_token_2022 = True
        self.calls_program(call, kinds.SYSTEM_PROGRAM, kinds.TOKEN_PROGRAM)
        return ir.CreateMint(payer=payer, mint=mint, authority=authority, decimals=decimals, span=Span.of(call),
                             freeze_authority=freeze_authority, metadata=metadata)

    def invoke(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        """``invoke(program, accounts=[...], data=(...), authority=..., seeds=(...))``"""
        program = self.account_of(action=name, role="program", node=bound["program"], kinds=[ir.AccountKind.PROGRAM],
                                  wanted="a Program",
                                  writable=False)
        authority = self.authority(action=name, role="authority", bound=bound) if "authority" in bound else None
        if "seeds" in bound and "authority" not in bound:
            self.diag.error(code="SC0409", message="`seeds` needs `authority`: the account that signs",
                            node=bound["seeds"])
        if program is None or (authority is None and ("authority" in bound or "seeds" in bound)):
            return None
        signer = authority.account if isinstance(authority, ir.PdaAuthority) else authority
        nodes = bound["accounts"]
        if not isinstance(nodes, (ast.List, ast.Tuple)):
            self.diag.error(code="SC0409", message="`accounts` must be a list of accounts", node=nodes,
                            hint="for example: accounts=[source, target, readonly(owner)]")
            return None
        accounts: list[tuple[ir.AccountParam, bool, bool]] = []
        rest: ir.RestParam | None = None
        for i, node in enumerate(nodes.elts):
            if isinstance(node, ast.Starred) and self.rest is not None and isinstance(node.value, ast.Name) \
                    and node.value.id == self.rest.name and i == len(nodes.elts) - 1:
                rest = self.rest
                if rest.account is not None:
                    self.diag.error(code="SC0418", message=f"`*{rest.name}` can only pass on a `list[AnyAccount]`",
                                    node=node)
                    return None
                continue
            passed = self.passed_account(node=node, signer=signer)
            if passed is None:
                return None
            accounts.append(passed)
        if signer is not None and rest is None and not any(account is signer for account, _, _ in accounts):
            self.diag.error(code="SC0418", message=f"`{signer.name}` signs the call but is not in `accounts`",
                            node=call)
            return None
        data_node = bound["data"]
        parts = data_node.elts if isinstance(data_node, ast.Tuple) else [data_node]
        data = self.encoded_values(nodes=parts, where=call)
        if data is None:
            return None
        self.calls_program(call)
        return ir.Invoke(program=program, accounts=accounts, rest=rest, data=data, authority=authority,
                         span=Span.of(call))

    def passed_account(
        self, node: ast.expr, signer: ir.AccountParam | None,
    ) -> tuple[ir.AccountParam, bool, bool] | None:
        """(account, writable, signer): the rights its type gives, or none
        with ``readonly(account)``."""
        inner = node
        if isinstance(node, ast.Call):
            node = self.without_names(call=node, name=self.fe.resolve(node.func), known=_NAMED_PARAMS)
        read_only = isinstance(node, ast.Call) and self.fe.resolve(node.func) == "readonly" and len(node.args) == 1
        if read_only and isinstance(node, ast.Call):
            inner = node.args[0]
        account = self.account_of(action="invoke", role="accounts", node=inner, kinds=list(ir.AccountKind),
                                  wanted="an account", writable=False)
        if account is None:
            return None
        if account.init and account.account is not None and account.account.pda:
            self.diag.error(code="SC0418",
                            message=f"`{account.name}` is created when the instruction ends and cannot be passed on",
                            node=node)
            return None
        if read_only:
            return account, False, account is signer
        if account.is_self:
            self.diag.error(code="SC0418", message="a method cannot say if the called program may change `self`",
                            node=node,
                            hint="write `readonly(self)`, or use a function that takes the account as a parameter")
            return None
        return account, account.writable, account.kind is ir.AccountKind.SIGNER or account is signer

    def encoded_values(self, nodes: list[ast.expr], where: ast.AST) -> list[tuple[ir.Expr, bool]] | None:
        """Values written one after another, for ``invoke`` and ``write``."""
        data: list[tuple[ir.Expr, bool]] = []
        for node in nodes:
            if isinstance(node, ast.Call):
                node = self.without_names(call=node, name=self.fe.resolve(node.func), known=_NAMED_PARAMS)
            is_raw = isinstance(node, ast.Call) and self.fe.resolve(node.func) == "raw" and len(node.args) == 1
            inner = node.args[0] if is_raw and isinstance(node, ast.Call) else node
            value = self.typed_value(node=inner, what="an integer here")
            if value is None:
                return None
            data.append((value, is_raw))
        return data if self.check_buffer(values=[value for value, _ in data], where=where) else None

    def check_buffer(self, values: list[ir.Expr], where: ast.AST) -> bool:
        size = sum(v.type.size for v in values)
        if size > MAX_BUFFER:
            self.diag.error(code="SC0404",
                            message=f"this data can need {size} bytes; at most {MAX_BUFFER} are supported", node=where)
            return False
        return True

    def write(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        account = self.account_of(action=name, role="account", node=bound["account"], kinds=[ir.AccountKind.ANY],
                                  wanted="a Mut[AnyAccount]")
        offset = self.expect(node=bound["offset"], t=U64)
        value = bound["value"]
        data = self.encoded_values(nodes=value.elts if isinstance(value, ast.Tuple) else [value], where=call)
        if account is None or offset is None or data is None:
            return None
        return ir.WriteData(account=account, offset=offset, data=data, span=Span.of(call))

    def create_account(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        payer = self.account_of(action=name, role="payer", node=bound["payer"], kinds=[ir.AccountKind.SIGNER],
                                wanted="a Payer")
        node = bound["account"]
        given = self.accounts.get(node.id) if isinstance(node, ast.Name) else None
        if given is not None and given.account is not None:
            self.diag.error(code="SC0418",
                            message=f"create_account is for accounts without a class, and `{given.name}` has one",
                            node=node,
                            hint=f"use `Init[{given.account.name}]`, which creates it")
            return None
        account = self.authority(action=name, role="account", bound=bound, writable=True)
        size = self.expect(node=bound["size"], t=U64)
        if payer is None or account is None or size is None:
            return None
        self.calls_program(call, ir.AccountKind.SYSTEM_PROGRAM)
        return ir.CreateRawAccount(payer=payer, account=account, size=size, span=Span.of(call))

    def resize(self, name: str, bound: dict[str, ast.expr], call: ast.Call) -> ir.Stmt | None:
        account = self.account_of(action=name, role="account", node=bound["account"], kinds=[ir.AccountKind.ANY],
                                  wanted="a Mut[AnyAccount]")
        size = self.expect(node=bound["size"], t=U64)
        return (ir.ResizeData(account=account, size=size, span=Span.of(call)) if account is not None
                and size is not None else None)

    # ---- expressions -------------------------------------------------------

    def deciding_condition(self, node: ast.expr) -> ir.Expr | None:
        """The condition of an ``if`` or ``while``. What ``:=`` assigns in
        ``a and (b := f())`` exists in the body: ``forget_conditional`` ends
        that."""
        self.on_true = []
        return self.condition(node=node, is_deciding=True)

    def forget_conditional(self) -> None:
        self.forget(self.on_true)
        self.on_true = []

    def forget(self, names: Iterable[str]) -> None:
        """Variables that may have no value from here on."""
        for name in names:
            self.scopes[-1].pop(name, None)
            self.gone[name] = "may not exist here, because `:=` does not always run"

    def in_order(self, nodes: list[ast.expr], check: Callable[[ast.expr], ir.Expr | None],
                 is_deciding: bool = False) -> list[ir.Expr] | None:
        """The parts of ``and`` and ``or``. Only the first one always runs."""
        first = check(nodes[0])
        before = set(self.scopes[-1]) if self.scopes else set()
        found = [first, *(check(node) for node in nodes[1:])]
        new = [name for name in (self.scopes[-1] if self.scopes else ()) if name not in before and not is_temporary(name)]
        if is_deciding:
            self.on_true += new
        elif new:
            self.forget(new)
        checked = [value for value in found if value is not None]
        return checked if len(checked) == len(found) else None

    def named(self, node: ast.NamedExpr) -> ir.Expr | None:
        """``(name := value)``: the variable is declared before the statement."""
        assert isinstance(node.target, ast.Name)
        step = self.first_or_new_value(target=node.target, value=node.value, ann=None, span=Span.of(node))
        if isinstance(step, ir.Let):
            self.declared.append(ir.Let(name=step.name, type=step.type, value=ir.Zero(type=step.type, span=step.span),
                                        span=step.span))
            step = ir.Assign(target=ir.Local(name=step.name, type=step.type, span=step.span), value=step.value,
                             span=step.span)
            variable = self.lookup(step.target.name) if isinstance(step.target, ir.Local) else None
            if variable is not None:
                variable.home = None  # the value may be read in the same statement
        if not isinstance(step, ir.Assign):
            if step is not None:
                self.diag.error(code="SC0102", message="`:=` works with values", node=node)
            return None
        return ir.Compute(stmts=[step], result=step.target, type=step.target.type, span=Span.of(node))

    def tuple_new(self, node: ast.Tuple) -> ir.Expr | None:
        """``(a, b)``: each value needs a type of its own."""
        if not node.elts:
            self.diag.error(code="SC0102", message="an empty tuple has no use here", node=node)
            return None
        values = [self.value(item) for item in node.elts]
        checked = [value for value in values if value is not None]
        if len(checked) != len(values):
            return None
        return ir.StructNew(type=self.fe.tuple_type(tuple(value.type for value in checked)), values=checked,
                            span=Span.of(node))

    def bool_expr(self, node: ast.expr) -> ir.Expr | None:
        return self.expect(node=node, t=BOOL)

    def condition(self, node: ast.expr, is_deciding: bool = False) -> ir.Expr | None:
        """What decides an ``if``, ``while`` or ``not``. Here a list, text or
        bytes means "is not empty", like in Python."""
        span = Span.of(node)
        if isinstance(node, ast.BoolOp):
            is_deciding = is_deciding and isinstance(node.op, ast.And)
            values = self.in_order(nodes=node.values, check=lambda v: self.condition(node=v, is_deciding=is_deciding),
                                   is_deciding=is_deciding)
            return (ir.BoolOp(op="and" if isinstance(node.op, ast.And) else "or", values=values, span=span)
                    if values is not None else None)
        typed = self.expr(node)
        if typed is None:
            return None
        if not isinstance(typed, Literal) and typed.type == OptionType(BOOL):
            return ir.Compare(op=ir.CompareKind.EQ, left=typed,
                              right=ir.Some(value=ir.BoolConst(value=True, span=span), type=typed.type, span=span),
                              span=span)
        if not isinstance(typed, Literal) and isinstance(typed.type, (ListType, ArrayType, TextType, DictType, SetType)):
            return ir.Compare(op=ir.CompareKind.GT, left=ir.Length(value=typed, span=span),
                              right=ir.IntConst(value=0, type=U64, span=span), span=span)
        return self.coerce(typed=typed, t=BOOL, node=node)

    def value(self, node: ast.expr) -> ir.Expr | None:
        """An expression that is not a bare integer literal."""
        typed = self.expr(node)
        if isinstance(typed, Literal):
            self.diag.error(code="SC0307", message=f"cannot infer the integer type of `{ast.unparse(node)}`", node=node,
                            hint=f"write e.g. `u64({ast.unparse(node)})`")
            return None
        return typed

    def known(self, node: ast.expr) -> ir.Expr | None:
        """The value of ``node`` for an operation that None does not have.
        None aborts."""
        value = self.value(node)
        plain = self.plain(value) if value is not None else None
        assert not isinstance(plain, Literal)
        return plain

    def expect(self, node: ast.expr, t: ValueType) -> ir.Expr | None:
        """Check ``node`` and give it type ``t`` (literals adapt)."""
        span = Span.of(node)
        plain = t.item if isinstance(t, OptionType) else t
        if isinstance(node, ast.IfExp):
            # The expected type flows into both branches: `x: u8 = 1 if c else 2`.
            cond = self.condition(node.test)
            then = self.maybe_skipped(lambda: self.expect(node=node.body, t=t))
            else_ = self.maybe_skipped(lambda: self.expect(node=node.orelse, t=t))
            if cond is None or then is None or else_ is None:
                return None
            return ir.IfExpr(cond=cond, then=then, else_=else_, type=t, span=span)
        if isinstance(node, ast.Constant) and node.value is None and isinstance(t, OptionType):
            return ir.NoneConst(type=t, span=span)
        new = self.new_value(node=node, t=plain)
        if new is not None:
            return self.coerce(typed=new, t=t, node=node) if not isinstance(new, bool) else None
        items = byte_items(node) if self.is_builtin("bytes") else None
        if isinstance(node, ast.List):
            items = node
        if items is not None and isinstance(plain, (ListType, ArrayType)):
            items_value = self.list_new(node=items, t=plain)
            return self.coerce(typed=items_value, t=t, node=node) if items_value is not None else None
        typed = self.expr(node)
        return self.coerce(typed=typed, t=t, node=node) if typed is not None else None

    def maybe_skipped(self, check: Callable[[], CheckedType]) -> CheckedType:
        """``check()``, for a part of an expression that may not run."""
        before = set(self.scopes[-1]) if self.scopes else set()
        checked = check()
        if self.scopes:
            self.forget([name for name in self.scopes[-1] if name not in before and not is_temporary(name)])
        return checked

    def new_value(self, node: ast.expr, t: ValueType) -> ir.Expr | bool | None:
        """Values whose form depends on the type that is needed. None if
        ``node`` is something else, False after an error."""
        if self.idioms.is_call(node=node, name="list") and isinstance(node, ast.Call):
            items_of = self.idioms.listed(node)
            return False if items_of is None else self.expect(node=items_of, t=t) or False
        if isinstance(node, ast.Call) and isinstance(t, ListType) and self.texts.method(node) == "split":
            found = self.texts.call(node=node, name="split", t=t)
            return self.coerce(typed=found, t=t, node=node) or False if found is not None else False
        if isinstance(t, (DictType, SetType)):
            return self.dicts.new(node=node, t=t)
        match node:
            case ast.Tuple() if isinstance(t, TupleType):
                if len(node.elts) != len(t.fields):
                    self.diag.error(code="SC0306", message=f"{len(node.elts)} values do not fit {t}", node=node)
                    return False
                values = [self.expect(node=item, t=field_type) for item, (_, field_type) in zip(node.elts, t.fields)]
                checked = [v for v in values if v is not None]
                return (ir.StructNew(type=t, values=checked, span=Span.of(node)) if len(checked) == len(values)
                        else False)
            case ast.BinOp() if isinstance(t, IntType) and self.is_untyped(node):
                return self.untyped(node=node, t=t) or False
            case ast.ListComp() if isinstance(t, ArrayType) and not t.is_bytes:
                return self.idioms.exact_comprehension(node=node, t=t) or False
            case ast.ListComp() if isinstance(t, ArrayType):
                self.diag.error(code="SC0305", message=f"a comprehension cannot give {t}", node=node,
                                hint="its number of items is only known when it runs; use `Max(...)` instead of `Exactly(...)`")
                return False
            case ast.ListComp() if isinstance(t, ListType) and not t.is_bytes:
                return self.idioms.comprehension(node=node, t=t) or False
            case ast.Call() if isinstance(t, ListType) and self.idioms.is_call(node=node, name="sorted"):
                return self.idioms.sorted(node=node, t=t) or False
            case ast.BinOp(op=ast.Mult()) if isinstance(t, (ListType, ArrayType)):
                items = self.idioms.repeated(node)
                return (self.list_new(node=items, t=t) or False) if items is not None else None
            case ast.BinOp(op=ast.Add()) if isinstance(t, ListType):
                return self.idioms.joined(node=node, t=t) or False
        return None

    def list_new(self, node: ast.List, t: ListType | ArrayType) -> ir.Expr | None:
        limit = t.max if isinstance(t, ListType) else t.count
        if len(node.elts) > limit or (isinstance(t, ArrayType) and len(node.elts) != limit):
            self.diag.error(code="SC0306", message=f"{len(node.elts)} items do not fit {t}", node=node)
            return None
        items = [self.expect(node=e, t=t.item) for e in node.elts]
        checked = [i for i in items if i is not None]
        return ir.ListNew(type=t, items=checked, span=Span.of(node)) if len(checked) == len(items) else None

    def coerce(self, typed: Typed, t: ValueType, node: ast.AST) -> ir.Expr | None:
        if isinstance(typed, Literal):
            if isinstance(t, OptionType):
                inner = self.coerce(typed=typed, t=t.item, node=node)
                return ir.Some(value=inner, type=t, span=typed.span) if inner is not None else None
            if not isinstance(t, IntType):
                self.diag.error(code="SC0305", message=f"expected {t}, found an integer", node=node)
                return None
            if not t.fits(typed.value):
                self.diag.error(code="SC0306", message=f"{typed.value} does not fit in {t} ({t.min}..={t.max})",
                                node=node)
                return None
            return ir.IntConst(value=typed.value, type=t, span=typed.span)
        if typed.type == t:
            return typed
        if isinstance(t, OptionType):
            inner = self.coerce(typed=typed, t=t.item, node=node)
            return ir.Some(value=inner, type=t, span=typed.span) if inner is not None else None
        if isinstance(typed.type, OptionType) and typed.type.item == t:
            return ir.Unwrap(value=typed, type=t, span=typed.span)
        if isinstance(typed, ir.TextConst) and isinstance(t, TextType):
            if typed.type.max > t.max:
                self.diag.error(code="SC0306", message=f"this text has {typed.type.max} bytes; {t} is expected",
                                node=node)
                return None
            return ir.TextConst(value=typed.value, type=t, span=typed.span)
        if isinstance(typed, ir.Format) and isinstance(t, TextType):
            return replace(typed, type=t)  # the length is checked when it is known
        if isinstance(typed, (ir.ViewCall, ir.Slice, ir.Join, ir.Padded)) and isinstance(t, TextType) \
                and isinstance(typed.type, TextType):
            return ir.Format(parts=[typed], type=t, span=typed.span)
        if isinstance(typed, ir.BytesConst) and isinstance(t, ListType) and t.item == U8 and len(typed.value) <= t.max:
            return ir.BytesConst(value=typed.value, type=t, span=typed.span)
        wider = self.with_more_room(value=typed, t=t)
        # A variable stays shared with what it is stored in, so a copy must be asked for.
        if wider is not None and (isinstance(typed, _FRESH) or not is_mutable(typed.type)):
            return wider
        hint = None
        if isinstance(typed.type, TextType) and isinstance(t, TextType):
            hint = f"it needs more room: write `Annotated[str, Max({typed.type.max})]` where the smaller one gets its type"
            if not isinstance(node, ast.Constant):
                hint += f"; or, if it is always short enough, `{ast.unparse(node)}[:]`"
        if wider is not None:
            is_list = isinstance(t, ListType)
            hint = f"this would be the same {'list' if is_list else 'object'} twice in Python; to copy it, write " \
                   f"`{ast.unparse(node)}{'[:]' if is_list else '.copy()'}`"
        elif isinstance(t, IntType) and isinstance(typed.type, IntType):
            hint = f"convert explicitly: {t}({ast.unparse(node)})"
        elif t == BOOL:
            hint = condition_hint(value_type=typed.type, text=ast.unparse(node))
        elif (isinstance(t, StructType) and isinstance(typed.type, StructType)
              and self.fe.inherits(name=typed.type.name, base=t.name)):
            hint = f"a `{typed.type}` is no `{t}` here, because each type has a fixed size; for `cls(...)` in a class " \
                   "method, return `Self` (from typing)"
        self.diag.error(code="SC0305", message=f"expected {t}, found {typed.type}", node=node, hint=hint)
        return None

    @staticmethod
    def with_more_room(value: ir.Expr, t: ValueType) -> ir.Expr | None:
        """Text or a list as a type with the same content and a larger
        ``Max``. None if it might not fit."""
        found = value.type
        if isinstance(found, TextType) and isinstance(t, TextType) and found.max <= t.max:
            return ir.Format(parts=[value], type=t, span=value.span)
        if isinstance(found, (DictType, SetType)) and isinstance(t, (DictType, SetType)):
            has_shared_values = isinstance(found, DictType) and is_mutable(found.value)
            is_wider = same_content(a=found, b=t) and found.max <= t.max and not has_shared_values
            return Dicts.with_room(value=value, t=t) if is_wider else None
        if not isinstance(found, (ListType, ArrayType)) or not isinstance(t, ListType):
            return None
        size = found.max if isinstance(found, ListType) else found.count
        if found.item != t.item or found.is_bytes != t.is_bytes or is_mutable(t.item) or size > t.max:
            return None
        return ir.Slice(value=value, start=ir.IntConst(value=0, type=U64, span=value.span), stop=None, type=t,
                        span=value.span)

    def plain(self, typed: Typed) -> Typed:
        """``T | None`` where a ``T`` is needed: None aborts."""
        if not isinstance(typed, Literal) and isinstance(typed.type, OptionType):
            return ir.Unwrap(value=typed, type=typed.type.item, span=typed.span)
        return typed

    def expr(self, node: ast.expr) -> Typed | None:
        span = Span.of(node)
        match node:
            case ast.Constant():
                return self.constant(node)
            case ast.Name() | ast.Attribute() | ast.Subscript():
                if not isinstance(node, ast.Name):
                    self.bases.add(node.value)
                value = self.name(node) if isinstance(node, ast.Name) else self.attribute(node) \
                    if isinstance(node, ast.Attribute) else self.subscript(node)
                if value is not None and not isinstance(value, Literal) and node not in self.bases:
                    self.check_read(value=value, node=node)
                return value
            case ast.BinOp():
                return self.binop(node)
            case ast.UnaryOp():
                return self.unary(node)
            case ast.Compare():
                return self.compare(node)
            case ast.BoolOp():
                values = self.in_order(nodes=node.values, check=self.bool_expr)
                return (ir.BoolOp(op="and" if isinstance(node.op, ast.And) else "or", values=values, span=span)
                        if values is not None else None)
            case ast.NamedExpr():
                return self.named(node)
            case ast.Tuple():
                return self.tuple_new(node)
            case ast.IfExp():
                return self.if_expr(node)
            case ast.Call():
                return self.call(node)
            case ast.JoinedStr():
                return self.format(node)
            case ast.List() if (t := self.common_type(node.elts)) is not None:
                return self.expect(node=node, t=ArrayType(item=t, count=len(node.elts)))
            case ast.List():
                self.diag.error(code="SC0307", message="cannot infer the type of this list", node=node,
                                hint="annotate the variable, e.g. `items: Annotated[list[u64], Max(10)] = [...]`")
                return None
            case ast.Dict() | ast.Set():
                self.dicts.cannot_infer(node)
                return None
            case ast.DictComp() | ast.SetComp():
                return self.dicts.comprehension(node=node, t=None)
            case ast.ListComp() if (limit := self.idioms.most_items(node)) is not None:
                return self.idioms.comprehension(node=node, t=None, limit=limit)
            case ast.ListComp() if len(node.generators) == 1 and self.idioms.is_computed(node.generators[0].iter):
                return self.idioms.comprehension_of_result(node)
        if any(isinstance(part, ast.Name) and self.is_broken(part.id) for part in ast.walk(node)):
            return None  # it has no type only because of an earlier error
        source = node.generators[0].iter if isinstance(node, ast.ListComp) else None
        if isinstance(source, ast.Name) and self.expr(source) is None:
            return None  # the name does not exist
        code = "SC0307" if isinstance(node, ast.ListComp) else "SC0102"
        self.diag.error(code=code, message=f"cannot infer the type of `{ast.unparse(node)}`" if code == "SC0307"
                        else f"`{ast.unparse(node)}` is not supported", node=node, hint=_NO_VALUE.get(type(node)))
        return None

    def format(self, node: ast.JoinedStr) -> ir.Expr | None:
        """``f"Cat #{number}"`` as a value. Its size is that of the longest
        text it can give."""
        parts = [self.print_part(piece) for piece in node.values]
        checked = [part for part in parts if part is not None]
        if len(checked) != len(parts):
            return None
        size = sum(len(part.encode()) if isinstance(part, str) else shown_size(part.type) for part in checked)
        if size > MAX_FORMATTED:
            self.diag.error(code="SC0404",
                            message=f"this text can need {size} bytes; at most {MAX_FORMATTED} are supported",
                            node=node)
            return None
        return ir.Format(parts=checked, type=TextType(size), span=Span.of(node))

    def constant(self, node: ast.Constant) -> Typed | None:
        span = Span.of(node)
        v = node.value
        match v:
            case bool():
                return ir.BoolConst(value=v, span=span)
            case int():
                return self.literal(value=v, node=node)
            case str():
                return ir.TextConst(value=v, type=TextType(len(v.encode())), span=span)
            case bytes():
                return ir.BytesConst(value=v, type=ArrayType(item=U8, count=len(v), is_bytes=True), span=span)
            case float():
                self.diag.error(code="SC0303", message="floating-point numbers are not supported", node=node,
                                hint="use integers, e.g. amounts in the smallest unit")
            case None:
                self.diag.error(code="SC0305", message="None is only possible where the type is `T | None`", node=node)
            case _:
                self.diag.error(code="SC0304", message=f"`{ast.unparse(node)}` is not supported here", node=node)
        return None

    def name(self, node: ast.Name) -> Typed | None:
        span = Span.of(node)
        variable = self.lookup(node.id)
        if variable is not None and variable.transaction is not None:
            self.diag.error(code="SC0412", message=f"`{node.id}` is an instruction, not a value", node=node,
                            hint=f"use `{node.id}.program`, `{node.id}.accounts` or `{node.id}.calls(...)`")
            return None
        if variable is not None and variable.function is not None:
            self.diag.error(code="SC0412", message=f"`{node.id}` is a function, not a value", node=node,
                            hint=f"call it: `{node.id}(...)`")
            return None
        if variable is not None:
            return ir.Local(name=node.id, type=variable.type, span=span)
        if node.id in self.args:
            return ir.Arg(param=self.args[node.id], span=span)
        if node.id in self.accounts:
            p = self.accounts[node.id]
            hint = f"use `{node.id}.key` for its address"
            if p.account is not None:
                hint = f"use one of its fields, or `address_of({node.id})` for its address"
            self.diag.error(code="SC0412", message=f"account `{node.id}` cannot be used as a value", node=node,
                            hint=hint)
            return None
        constant = self.fe.constant_value(name=node.id, span=span) if self.fe.visible(node.id) else None
        if constant is not None:
            return constant
        if self.fe.visible(node.id) and node.id in self.fe.broken_constants:
            return None  # already reported
        library_name = self.fe.resolve(node)
        if library_name in ADDRESSES:
            return ir.AddressConst(value=ADDRESSES[library_name], span=span)
        if self.fe.is_global(node.id) or (self.rest is not None and node.id == self.rest.name):
            self.diag.error(code="SC0412", message=f"`{node.id}` cannot be used as a value", node=node)
            return None
        self.undefined(node)
        return None

    def undefined(self, node: ast.Name) -> None:
        if self.is_broken(node.id):
            return
        if node.id in self.gone:
            self.diag.error(code="SC0201", message=f"`{node.id}` {self.gone[node.id]}", node=node,
                            hint=f"give it a type and a value before the `if` or the loop, e.g. `{node.id}: u64 = 0`")
            return
        known = [*self.accounts, *self.args, *(n for scope in self.scopes for n in scope), *self.fe.module.names]
        hint = (f"add `from suncoil import {node.id}`" if node.id in SUNCOIL_NAMES
                else suggest(name=node.id, known=known))
        self.diag.error(code="SC0201", message=f"`{node.id}` is not defined", node=node, hint=hint)

    def class_attribute(self, cls: str, node: ast.Attribute) -> Typed | None:
        """A constant of a class: ``Vault.LIMIT``, or ``vault.LIMIT``."""
        return self.fe.constant_value(name=f"{cls}.{node.attr}", span=Span.of(node))

    def attribute(self, node: ast.Attribute) -> Typed | None:
        span = Span.of(node)
        base = node.value
        if isinstance(base, ast.Name) and self.lookup(base.id) is None and self.fe.visible(base.id) \
                and self.fe.kinds.get(base.id) in ("account", "event", "struct"):
            constant = self.class_attribute(cls=base.id, node=node)
            if constant is None and f"{base.id}.{node.attr}" not in self.fe.broken_constants:
                names = [name.partition(".")[2] for name in (*self.fe.constants, *self.fe.constant_lists)
                         if name.startswith(f"{base.id}.")]
                self.diag.error(code="SC0303", message=f"the class `{base.id}` has no constant `{node.attr}`",
                                node=node,
                                hint=suggest(name=node.attr, known=names)
                                or (f"constants: {', '.join(names)}" if names else
                                    "fields belong to one account or value, not to the class"))
            return constant
        if self.is_property(node):
            return self.property_value(node)
        if isinstance(base, ast.Name) and base.id in self.fe.enums and self.fe.visible(base.id):
            enum = self.fe.enums[base.id]
            if node.attr not in enum.variants:
                self.diag.error(code="SC0303", message=f"`{enum}` has no variant `{node.attr}`", node=node,
                                hint=suggest(name=node.attr, known=enum.variants)
                                or f"variants: {', '.join(enum.variants)}")
                return None
            return ir.EnumConst(variant=node.attr, type=enum, span=span)
        if isinstance(base, ast.Name) and base.id in self.accounts:
            return self.account_attribute(p=self.accounts[base.id], node=node)
        if self.gives_instruction(base):
            return self.instruction_attribute(node)
        value = self.value(base)
        if value is None:
            return None
        unwrapped = self.plain(value)
        assert not isinstance(unwrapped, Literal)
        t = unwrapped.type
        if isinstance(t, EnumType) and node.attr == "value":
            if isinstance(unwrapped, ir.EnumConst):
                return ir.IntConst(value=t.values[t.variants.index(unwrapped.variant)], type=t.value_type, span=span)
            return ir.EnumNumber(value=unwrapped, span=span, type=t.value_type)
        field_type = t.field(node.attr) if isinstance(t, StructType) else None
        constant = (self.class_attribute(cls=t.name, node=node) if field_type is None and isinstance(t, StructType)
                    else None)
        if constant is not None:
            return constant
        if field_type is None:
            fields = [n for n, _ in t.fields] if isinstance(t, StructType) else []
            self.diag.error(code="SC0303", message=f"`{ast.unparse(base)}` ({t}) has no attribute `{node.attr}`",
                            node=node,
                            hint=suggest(name=node.attr, known=fields)
                            or (f"fields: {', '.join(fields)}" if fields else None))
            return None
        return ir.StructField(base=unwrapped, name=node.attr, type=field_type, span=span)

    def account_attribute(self, p: ir.AccountParam, node: ast.Attribute) -> Typed | None:
        span = Span.of(node)
        if p.account is None:
            if node.attr == "key":
                return ir.KeyRef(account=p, span=span)
            token_fields = _TOKEN_FIELDS.get(p.kind, {})
            if node.attr in token_fields:
                return ir.TokenField(account=p, name=node.attr, type=token_fields[node.attr], span=span)
            if p.kind is ir.AccountKind.TRANSACTION:
                return self.transaction_attribute(p=p, node=node)
            self.diag.error(code="SC0303", message=f"a {type_name(p)} has no attribute `{node.attr}`", node=node,
                            hint=f"attributes: {', '.join(['key', *token_fields])}")
            return None
        if not self.check_open(account=p, node=node):
            return None
        fld = p.account.field(node.attr)
        if fld is not None and fld.implicit and isinstance(node.ctx, ast.Load):
            self.read_bump(account=p, node=node)
        if fld is not None:
            return ir.FieldRef(account=p, field=fld, span=span)
        constant = self.class_attribute(cls=p.account.name, node=node)
        is_broken = (p.account.name, node.attr) in self.fe.broken_fields \
            or f"{p.account.name}.{node.attr}" in self.fe.broken_constants
        if constant is not None or is_broken:
            return constant  # if there is none, that is reported already
        names = [f.name for f in p.account.fields]
        hint = suggest(name=node.attr, known=names) or f"fields: {', '.join(names) or 'none'}"
        if node.attr == "key":
            hint = f"use `address_of({p.name})` for its address"
        if (p.account.name, node.attr) in self.fe.methods:
            hint = f"`{node.attr}` is a method; call it with `{ast.unparse(node)}(...)`"
        self.diag.error(code="SC0303", message=f"`{p.account.name}` has no field `{node.attr}`", node=node, hint=hint)
        return None

    def subscript(self, node: ast.Subscript) -> ir.Expr | None:
        if self.rest is not None and isinstance(node.value, ast.Name) and node.value.id == self.rest.name:
            self.diag.error(code="SC0412", message="an account cannot be used as a value", node=node,
                            hint=f"give it a name first: `account = {ast.unparse(node)}`")
            return None
        if self.instructions_of(node.value) is not None:
            self.diag.error(code="SC0412", message="an instruction cannot be used as a value", node=node,
                            hint=f"use `{ast.unparse(node)}.program`, `.accounts` or `.calls(...)`")
            return None
        if isinstance(node.value, ast.Attribute) and self.gives_instruction(node.value.value) \
                and node.value.attr == "accounts":
            return self.instruction_account(instruction=node.value.value, node=node)
        items = self.chosen_from(node.value) if isinstance(node.value, ast.List) else self.value(node.value)
        if items is None:
            return None
        unwrapped = self.plain(items)
        assert not isinstance(unwrapped, Literal)
        if isinstance(unwrapped.type, TupleType):
            number = self.constant_number(node.slice) if not isinstance(node.slice, ast.Slice) else None
            size = len(unwrapped.type.fields)
            number = number + size if number is not None and number < 0 else number
            if number is None or not 0 <= number < size:
                self.diag.error(code="SC0306", message=f"the index in {unwrapped.type} must be a number in it",
                                node=node.slice)
                return None
            name, item_type = unwrapped.type.fields[number]
            return ir.StructField(base=unwrapped, name=name, type=item_type, span=Span.of(node))
        if isinstance(unwrapped.type, TextType):
            return self.texts.subscript(text=unwrapped, node=node)
        if isinstance(unwrapped.type, DictType) and not isinstance(node.slice, ast.Slice):
            key = self.expect(node=node.slice, t=unwrapped.type.key)
            return (ir.Index(base=unwrapped, index=key, type=unwrapped.type.value, span=Span.of(node))
                    if key is not None else None)
        if not isinstance(unwrapped.type, (ListType, ArrayType)):
            self.diag.error(code="SC0303", message=f"{unwrapped.type} has no items", node=node)
            return None
        if isinstance(node.slice, ast.Slice):
            return self.slice(items=unwrapped, t=unwrapped.type, bounds=node.slice, node=node)
        index = self.index_value(node.slice)
        if index is None:
            return None
        if isinstance(index, ir.IntConst) and isinstance(unwrapped.type, ArrayType) \
                and not -unwrapped.type.count <= index.value < unwrapped.type.count:
            self.diag.error(code="SC0306", message=f"index {index.value} is out of range for {unwrapped.type}",
                            node=node.slice)
            return None
        return ir.Index(base=unwrapped, index=index, type=unwrapped.type.item, span=Span.of(node))

    def chosen_from(self, node: ast.List) -> ir.Expr | None:
        """The list in ``[Item.WOOD, Item.IRON][number]``. It has the type of
        its first item that has one."""
        known = (self.type_of(item) for item in node.elts)
        found = self.common_type(node.elts) or next((t for t in known if t is not None), None)
        return (self.expect(node=node, t=ArrayType(item=found, count=len(node.elts))) if found is not None
                else self.value(node))

    def common_type(self, items: list[ast.expr]) -> ValueType | None:
        """The type of the items of ``[first.key, second.key]``. Texts can
        have different lengths, numbers get the type of the others, and if
        one of them can be None, all can."""
        with_type = [item for item in items if not is_number(item) and not is_none(item)]
        types = [self.type_of(item) for item in with_type]
        known = [t for t in types if t is not None]
        if not known or len(known) != len(types):
            return None
        can_be_none = any(is_none(item) for item in items) or any(isinstance(t, OptionType) for t in known)
        plain = [t.item if isinstance(t, OptionType) else t for t in known]
        texts = [t for t in plain if isinstance(t, TextType)]
        common = max(texts, key=lambda t: t.max) if texts else plain[0]
        if any(t != common and not isinstance(t, TextType) for t in plain):
            return None
        if any(is_number(item) for item in items) and not isinstance(common, IntType):
            return None
        return OptionType(common) if can_be_none else common

    def slice(self, items: ir.Expr, t: ListType | ArrayType, bounds: ast.Slice, node: ast.Subscript) -> ir.Expr | None:
        """``items[start:stop:step]``: a copy, cut like in Python."""
        span = Span.of(node)
        step = self.constant_number(bounds.step) if bounds.step is not None else 1
        if step is None or step == 0 or abs(step) > MAX_STEP:
            self.diag.error(code="SC0102", message="the step of a slice must be a constant, and not 0", node=node,
                            hint="use a loop over `range(start, stop, step)`")
            return None
        if is_mutable(t.item) and node not in self.copied:
            self.diag.error(code="SC0102", message=f"this slice would share its items with `{ast.unparse(node.value)}`",
                            node=node,
                            hint=f"copy them: `deepcopy({ast.unparse(node)})`; or use a loop over the indexes")
            return None
        found = self.slice_bounds(bounds)
        if found is None:
            return None
        start, stop = found
        constants = [bound.value if isinstance(bound, ir.IntConst) else None for bound in found]
        cut = slice(constants[0], constants[1], step)
        is_constant = all(bound is None or isinstance(bound, ir.IntConst) for bound in found)
        if is_constant and isinstance(t, ArrayType):
            indexes = range(t.count)[cut]
            exact = ArrayType(item=t.item, count=len(indexes), is_bytes=t.is_bytes)
            if exact.count == 0:
                self.diag.error(code="SC0306", message=f"this slice of {t} is always empty", node=node)
                return None
            return ir.Slice(value=items, start=ir.IntConst(value=indexes[0], type=U64, span=span), stop=None,
                            type=exact, span=span, step=step)
        largest = t.max if isinstance(t, ListType) else t.count
        room = (largest + abs(step) - 1) // abs(step)
        is_from_start = all(constant is None or constant >= 0 for constant in constants)
        if is_constant and is_from_start and step > 0:
            room = max(len(range(largest)[cut]), 1)
        first = start if start is not None or step != 1 else ir.IntConst(value=0, type=U64, span=span)
        return ir.Slice(value=items, start=first, stop=stop, type=ListType(item=t.item, max=room, is_bytes=t.is_bytes),
                        span=span, step=step)

    def slice_bounds(self, bounds: ast.Slice) -> tuple[ir.Expr | None, ir.Expr | None] | None:
        """``start`` and ``stop``. Negative ones count from the end."""
        found: list[ir.Expr | None] = []
        for node in (bounds.lower, bounds.upper):
            typed = self.expr(node) if node is not None and not (isinstance(node, ast.Constant) and node.value is None) else None
            if isinstance(typed, Literal):
                typed = self.coerce(typed=typed, t=U64 if typed.value >= 0 else I64, node=bounds)
            if typed is not None and not isinstance(typed.type, IntType):
                self.diag.error(code="SC0305", message=f"a bound of a slice must be an integer, not {typed.type}",
                                node=node or bounds)
                return None
            if typed is None and node is not None and not isinstance(node, ast.Constant):
                return None
            found.append(typed)
        return found[0], found[1]

    def from_bytes(self, t: IntType, node: ast.Call) -> ir.Expr | None:
        """``u64.from_bytes(data, "little")``"""
        bound = self.bind(call=node, what=f"{t}.from_bytes", params=["bytes", "byteorder"])
        if bound is None:
            return None
        order = bound["byteorder"]
        if not isinstance(order, ast.Constant) or order.value not in ("little", "big"):
            self.diag.error(code="SC0409", message='the byte order must be "little" or "big"', node=order)
            return None
        if t.signed:
            self.diag.error(code="SC0409", message=f"from_bytes gives unsigned numbers, not {t}", node=node,
                            hint=f"for example: u{t.bits}.from_bytes(...)")
            return None
        data = self.value(bound["bytes"])
        if data is None:
            return None
        if not isinstance(data.type, (ListType, ArrayType)) or not data.type.is_bytes:
            self.diag.error(code="SC0305", message=f"from_bytes needs bytes, not {data.type}", node=bound["bytes"])
            return None
        return ir.FromBytes(data=data, is_big=order.value == "big", type=t, span=Span.of(node))

    def index_value(self, node: ast.expr, can_be_last: bool = True) -> ir.Expr | None:
        """An index. A constant one can be negative and count from the end."""
        if isinstance(node, ast.Slice):
            self.diag.error(code="SC0102", message="slices are not supported", node=node,
                            hint="use a loop over the indexes")
            return None
        found = self.expr(node)
        if found is None:
            return None
        index = self.plain(found)
        if isinstance(index, Literal) and index.value >= 0:
            return self.coerce(typed=index, t=U64, node=node)
        if isinstance(index, Literal) and can_be_last:
            return self.coerce(typed=index, t=I64, node=node)
        if isinstance(index, Literal) or not isinstance(index.type, IntType) or index.type.signed:
            self.diag.error(code="SC0305", message="an index must be an unsigned integer", node=node,
                            hint="`items[-1]` is the last item; convert a signed variable, e.g. `u64(i)`")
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
            fitted = self.coerce(typed=a, t=b.type, node=na)
            return (fitted, b) if fitted is not None else None
        if b_adapts and not isinstance(a, Literal) and not a_adapts:
            fitted = self.coerce(typed=b, t=a.type, node=nb)
            return (a, fitted) if fitted is not None else None
        if isinstance(a, Literal) or isinstance(b, Literal):
            self.diag.error(code="SC0305", message=f"cannot combine these values in `{what}`", node=node)
            return None
        if a.type == b.type:
            return a, b
        if isinstance(a, ir.IntConst) and isinstance(b.type, IntType) and self.fits_constant(value=a, t=b.type):
            return replace(a, type=b.type), b
        if isinstance(b, ir.IntConst) and isinstance(a.type, IntType) and self.fits_constant(value=b, t=a.type):
            return a, replace(b, type=a.type)
        wide_a, wide_b = self.with_more_room(value=a, t=b.type), self.with_more_room(value=b, t=a.type)
        if wide_a is not None or wide_b is not None:
            return (wide_a, b) if wide_a is not None else (a, wide_b or b)
        hint = None
        if isinstance(a.type, IntType) and isinstance(b.type, IntType):
            wide, narrow = (a.type, nb) if a.type.bits >= b.type.bits else (b.type, na)
            hint = f"convert explicitly, e.g. {wide}({ast.unparse(narrow)})"
        self.diag.error(code="SC0302", message=f"cannot combine {a.type} and {b.type} in `{what}`", node=node,
                        hint=hint)
        return None

    @staticmethod
    def fits_constant(value: ir.IntConst, t: IntType) -> bool:
        """``SIZE: u8 = 8`` can be used with a ``u64``."""
        return t.bits >= value.type.bits and t.fits(value.value)

    def comparable(self, a: ir.Expr, b: ir.Expr) -> tuple[ir.Expr, ir.Expr]:
        """Two integers of different types as one type that has room for
        both, so that a comparison is always right. The same for each part
        of ``(a, b) == (c, d)``."""
        if isinstance(a, ir.StructNew) and isinstance(b, ir.StructNew) and isinstance(a.type, TupleType) \
                and isinstance(b.type, TupleType) and len(a.values) == len(b.values):
            pairs = [self.comparable(a=x, b=y) for x, y in zip(a.values, b.values)]
            roomy = [(x, y) if x.type == y.type else
                     (self.with_more_room(value=x, t=y.type) or x, self.with_more_room(value=y, t=x.type) or y) for x,
                     y in pairs]
            return (self.same_tuple(old=a, values=[x for x, _ in roomy]),
                    self.same_tuple(old=b, values=[y for _, y in roomy]))
        if not isinstance(a.type, IntType) or not isinstance(b.type, IntType) or a.type == b.type:
            return a, b
        larger = a.type if a.type.bits >= b.type.bits else b.type
        if a.type.signed != b.type.signed:
            signed, unsigned = (a.type, b.type) if a.type.signed else (b.type, a.type)
            bits = max(signed.bits, unsigned.bits * 2)
            if bits > 128:
                return a, b
            larger = INT_TYPES[f"i{bits}"]
        first, second = (v if v.type == larger else ir.Convert(operand=v, type=larger, span=v.span) for v in (a, b))
        return first, second

    def same_tuple(self, old: ir.StructNew, values: list[ir.Expr]) -> ir.Expr:
        """The tuple with values of other types."""
        return ir.StructNew(type=self.fe.tuple_type(tuple(value.type for value in values)), values=values,
                            span=old.span)

    def is_untyped(self, node: ast.expr) -> bool:
        """True for ``1 << count``, which gets its type from where it is
        used."""
        if not isinstance(node, ast.BinOp) or type(node.op) not in _BINOPS:
            return False
        is_left, is_right = self.is_untyped(node.left), self.is_untyped(node.right)
        if _BINOPS[type(node.op)] in _COUNT_OPS:
            return is_left or (is_number(node.left) and not is_number(node.right))
        return (is_left or is_right) and all(found or is_number(side) for found, side in
                                             ((is_left, node.left), (is_right, node.right)))

    def untyped(self, node: ast.BinOp, t: IntType) -> ir.Expr | None:
        left = self.expect(node=node.left, t=t)
        return (self.arithmetic(op=_BINOPS[type(node.op)], left=left, right_node=node.right, node=node,
                                left_node=node.left) if left is not None else None)

    def binop(self, node: ast.BinOp) -> Typed | None:
        op = _BINOPS.get(type(node.op))
        if self.dicts.is_display(node.left):
            return self.dicts.combined(node=node, t=None)
        if op is None:
            hint = "use // for integer division" if isinstance(node.op, ast.Div) else None
            self.diag.error(code="SC0302", message=f"operator `{_symbol(node.op)}` is not supported", node=node,
                            hint=hint)
            return None
        if op is ir.BinOpKind.MUL and any(isinstance(self.type_of(part), TextType) for part in (node.left, node.right)):
            return self.texts.repeated(node)
        left = self.expr(node.left)
        if left is None:
            if not is_choice_of_numbers(node.right):  # which gets its type from the left side
                self.expr(node.right)  # still report errors on the right-hand side
            return None
        if not isinstance(left, Literal) and isinstance(without_none(left.type), (DictType, SetType)):
            return self.dicts.combined(node=node, t=None, left=left)
        return self.arithmetic(op=op, left=left, right_node=node.right, node=node, left_node=node.left)

    def right_side(self, left: Typed, node: ast.expr) -> Typed | None:
        """The right side of an operator. ``1 if a else 2`` has no type of its
        own, and takes the one of the left side."""
        if is_choice_of_numbers(node) and not isinstance(left, Literal):
            wanted = self.plain(left)
            if not isinstance(wanted, Literal) and isinstance(wanted.type, IntType):
                return self.expect(node=node, t=wanted.type)
        if self.is_untyped(node) and not isinstance(left, Literal):
            wanted = self.plain(left)
            if not isinstance(wanted, Literal) and isinstance(wanted.type, IntType):
                return self.expect(node=node, t=wanted.type)
        if isinstance(node, ast.List) and not isinstance(left, Literal) and isinstance(left.type, (ListType, ArrayType)):
            return self.expect(node=node, t=left.type)
        if not isinstance(left, Literal) and isinstance(left.type, (DictType, SetType)):
            return self.dicts.display(node=node, like=left.type)
        return self.expr(node)

    def arithmetic(
        self, op: ir.BinOpKind, left: Typed, right_node: ast.expr, node: ast.AST, left_node: ast.expr | None = None,
    ) -> ir.Expr | None:
        """``left op right``. The result is a ``Literal`` if both sides are;
        callers that pass a typed ``left`` get an ``ir.Expr``."""
        before = len(self.object_changes)
        right = self.expr(right_node) if op in _COUNT_OPS else self.right_side(left=left, node=right_node)
        if (right is None
            or (not isinstance(left, Literal) and not self.check_operand_kept(value=left, before=before, node=node))):
            return None
        left, right = self.plain(left), self.plain(right)
        if op in _COUNT_OPS:
            return self.power_or_shift(op=op, left=left, right=right, right_node=right_node, node=node)
        if op is ir.BinOpKind.ADD and not isinstance(left, Literal) and not isinstance(right, Literal):
            if isinstance(left.type, TextType) and isinstance(right.type, TextType):
                return self.joined_text(parts=[left, right], node=node)
            if isinstance(left.type, (ListType, ArrayType)) and isinstance(right.type, (ListType, ArrayType)):
                return self.idioms.concatenated(left=left, right=right, node=node)
        if isinstance(left, Literal) and isinstance(right, Literal):
            return self.fold(op=op, a=left.value, b=right.value, t=None, node=node)
        pair = self.unify(a=left, b=right, node=node, what=op.value, na=left_node or node, nb=right_node)
        if pair is None:
            return None
        l, r = pair
        if not isinstance(l.type, IntType):
            self.diag.error(code="SC0302", message=f"`{op.value}` needs integers, not {l.type}", node=node)
            return None
        if isinstance(l, ir.IntConst) and isinstance(r, ir.IntConst):
            return self.fold(op=op, a=l.value, b=r.value, t=l.type, node=node)
        return ir.BinOp(op=op, left=l, right=r, type=l.type, span=Span.of(node))

    def power_or_shift(
        self, op: ir.BinOpKind, left: Typed, right: Typed, right_node: ast.expr, node: ast.AST,
    ) -> ir.Expr | None:
        count = right.value if isinstance(right, (Literal, ir.IntConst)) else None
        if count is not None and not 0 <= count <= 256:
            self.diag.error(code="SC0306", message=f"the right side of `{op.value}` must be between 0 and 256",
                            node=right_node)
            return None
        if count is not None and isinstance(left, (Literal, ir.IntConst)):
            return self.fold(op=op, a=left.value, b=count, t=left.type if isinstance(left, ir.IntConst) else None,
                             node=node)
        if isinstance(left, Literal):
            self.diag.error(code="SC0307", message=f"cannot infer the integer type of `{op.value}`", node=node,
                            hint=f"give the left side a type, e.g. `u64({left.value})`")
            return None
        if isinstance(right, Literal):
            exponent: ir.Expr = ir.IntConst(value=right.value, type=INT_TYPES["u32"], span=right.span)
        else:
            if not isinstance(right.type, IntType) or right.type.signed:
                self.diag.error(code="SC0305", message=f"the right side of `{op.value}` must be an unsigned integer",
                                node=right_node)
                return None
            exponent = (right if right.type.name == "u32"
                        else ir.Convert(operand=right, type=INT_TYPES["u32"], span=right.span))
        if not isinstance(left.type, IntType):
            self.diag.error(code="SC0302", message=f"`{op.value}` needs integers, not {left.type}", node=node)
            return None
        return ir.BinOp(op=op, left=left, right=exponent, type=left.type, span=Span.of(node))

    def fold(self, op: ir.BinOpKind, a: int, b: int, t: IntType | None, node: ast.AST) -> ir.Expr | None:
        """Arithmetic on constants is done, and checked, at compile time."""
        if op in (ir.BinOpKind.FLOORDIV, ir.BinOpKind.MOD) and b == 0:
            self.diag.error(code="SC0308", message="division by zero", node=node)
            return None
        literal = self.literal(value=_FOLD[op](a, b), node=node)
        if literal is None or t is None:
            return literal  # type: ignore[return-value]  # see ``arithmetic``
        value = literal.value
        if not t.fits(value):
            self.diag.error(code="SC0306", message=f"{value} does not fit in {t} ({t.min}..={t.max})", node=node)
            return None
        return ir.IntConst(value=value, type=t, span=Span.of(node))

    def literal(self, value: int, node: ast.AST) -> Literal | None:
        if value.bit_length() > MAX_CONSTANT_BITS:
            self.diag.error(code="SC0306", message="this number is too large", node=node,
                            hint="the largest type is u128")
            return None
        return Literal(value=value, span=Span.of(node))

    def unary(self, node: ast.UnaryOp) -> Typed | None:
        span = Span.of(node)
        if isinstance(node.op, ast.Not):
            b = self.condition(node.operand)
            return ir.Not(operand=b, span=span) if b is not None else None
        operand = self.expr(node.operand)
        if operand is None:
            return None
        v = self.plain(operand)
        if isinstance(node.op, ast.UAdd):
            self.diag.error(code="SC0302", message="operator `+` is not supported here", node=node)
            return None
        negate = isinstance(node.op, ast.USub)
        if isinstance(v, Literal):
            return Literal(value=-v.value if negate else ~v.value, span=span)
        if not isinstance(v.type, IntType):
            self.diag.error(code="SC0302", message=f"cannot {'negate' if negate else 'invert'} {v.type}", node=node)
            return None
        if not v.type.signed:
            self.diag.error(code="SC0302", message=f"cannot {'negate' if negate else 'invert'} unsigned {v.type}",
                            node=node,
                            hint="use a signed type such as i64, or subtract" if negate
                            else f"to flip all bits, write `{v.type}({v.type.max}) ^ x`")
            return None
        if isinstance(v, ir.IntConst) and v.type.fits(-v.value):
            return ir.IntConst(value=-v.value if negate else ~v.value, type=v.type, span=span)
        return ir.Neg(operand=v, type=v.type, span=span) if negate else ir.Invert(operand=v, type=v.type, span=span)

    def compare(self, node: ast.Compare) -> Typed | None:
        if len(node.ops) != 1:
            return self.chained_compare(node)
        op_node, rnode = node.ops[0], node.comparators[0]
        span = Span.of(node)
        if isinstance(op_node, (ast.Is, ast.IsNot)):
            return self.compare_none(left=node.left, right=rnode, negated=isinstance(op_node, ast.IsNot), node=node)
        if isinstance(op_node, (ast.In, ast.NotIn)):
            return self.contains(left=node.left, right=rnode, negated=isinstance(op_node, ast.NotIn), node=node)
        op = _CMPOPS[type(op_node)]
        left = self.expr(node.left)
        before = len(self.object_changes)
        right = self.right_side(left=left, node=rnode) if left is not None else self.expr(rnode)
        if (left is None or right is None
            or (not isinstance(left, Literal) and not self.check_operand_kept(value=left, before=before, node=node))):
            return None
        if isinstance(left, Literal) and isinstance(right, Literal):
            return ir.BoolConst(value=_COMPARE[op](left.value, right.value), span=span)
        if op not in (ir.CompareKind.EQ, ir.CompareKind.NE):
            left, right = self.plain(left), self.plain(right)
        elif not isinstance(left, Literal) and isinstance(left.type, OptionType):
            fitted = self.coerce(typed=right, t=left.type, node=rnode)
            return ir.Compare(op=op, left=left, right=fitted, span=span) if fitted is not None else None
        elif not isinstance(right, Literal) and isinstance(right.type, OptionType):
            fitted = self.coerce(typed=left, t=right.type, node=node.left)
            return ir.Compare(op=op, left=fitted, right=right, span=span) if fitted is not None else None
        if not isinstance(left, Literal) and not isinstance(right, Literal) and same_content(a=left.type, b=right.type):
            return self.dicts.compared(op=op, left=left, right=right, node=node)
        if not isinstance(left, Literal) and not isinstance(right, Literal):
            left, right = self.comparable(a=left, b=right)
        pair = self.unify(a=left, b=right, node=node, what=op.value, na=node.left, nb=rnode)
        if pair is None:
            return None
        l, r = pair
        if not has_order(l.type) and op not in (ir.CompareKind.EQ, ir.CompareKind.NE):
            self.diag.error(code="SC0302", message=f"{l.type} values can only be compared with == and !=", node=node)
            return None
        return ir.Compare(op=op, left=l, right=r, span=span)

    def chained_compare(self, node: ast.Compare) -> Typed | None:
        """``a < b < c`` is ``a < b and b < c`` with ``b`` evaluated once."""
        operands = [node.left, *node.comparators]
        if len(operands) == 3 and not _is_pure(operands[1]):
            return self.idioms.compared_once(node)
        for middle in operands[1:-1]:
            if not _is_pure(middle):
                self.diag.error(code="SC0302",
                                message="a comparison of more than three values cannot contain a call in the middle",
                                node=middle, hint="assign it to a variable first")
                return None
        pairs: list[ast.expr] = [placed(new=ast.Compare(left=left, ops=[op], comparators=[right]), like=node)
                                 for left, op, right in zip(operands, node.ops, operands[1:])]
        checked = self.in_order(nodes=pairs, check=self.value)
        return ir.BoolOp(op="and", values=checked, span=Span.of(node)) if checked is not None else None

    def compare_none(self, left: ast.expr, right: ast.expr, negated: bool, node: ast.Compare) -> ir.Expr | None:
        if not (isinstance(right, ast.Constant) and right.value is None):
            # Each Enum variant is one object, so `is` and `==` are the same.
            same = ast.copy_location(new_node=ast.Compare(left=left, ops=[ast.NotEq() if negated else ast.Eq()],
                                                          comparators=[right]), old_node=node)
            same.suncoil_file = Span.of(node).file  # type: ignore[attr-defined]
            compared = self.compare(same)
            if compared is None:
                return None
            if isinstance(compared, ir.Compare) and isinstance(compared.left.type, EnumType):
                return compared
            self.diag.error(code="SC0302", message="`is` only compares with None and Enum variants", node=node,
                            hint="use == to compare values")
            return None
        account = self.accounts.get(left.id) if isinstance(left, ast.Name) else None
        if account is not None:
            return self.account_is_given(account=account, is_asked=negated, node=node)
        value = self.value(left)
        if value is None:
            return None
        if not isinstance(value.type, OptionType):
            self.diag.error(code="SC0305", message=f"this is a {value.type}, which is never None", node=left)
            return None
        is_none = ir.IsNone(value=value, span=Span.of(node))
        return ir.Not(operand=is_none, span=Span.of(node)) if negated else is_none

    def account_is_given(self, account: ir.AccountParam, is_asked: bool, node: ast.Compare) -> ir.Expr | None:
        """``account is not None``, or ``account is None``"""
        if not account.optional:
            self.diag.error(code="SC0305", message=f"the account `{account.name}` is always there, never None",
                            node=node,
                            hint=f"to let transactions leave it out, declare it as `{account.name}: ... | None`")
            return None
        given = ir.IsGiven(account=account, span=Span.of(node))
        return given if is_asked else ir.Not(operand=given, span=Span.of(node))

    def contains(self, left: ast.expr, right: ast.expr, negated: bool, node: ast.Compare) -> ir.Expr | None:
        span = Span.of(node)
        view = self.dicts.view(right)
        if view is not None:
            right = view[0] if view[1] == "keys" else self.dicts.as_list(right)
        if isinstance(right, ast.Set):
            right = placed(new=ast.Tuple(elts=right.elts, ctx=ast.Load()), like=right)
        if isinstance(right, (ast.Tuple, ast.List)) and right.elts and not all(_never_fails(choice) for choice in right.elts):
            # Python computes all choices, so one that fails must fail here, too.
            return self.contains_computed(left=left, right=right, negated=negated, node=node)
        if isinstance(right, (ast.Tuple, ast.List)):
            # `x in (A, B)` is `x == A or x == B`.
            if not _is_pure(left) or not right.elts:
                self.diag.error(code="SC0302", message="`in` needs a simple value on the left and choices on the right",
                                node=node)
                return None
            tests: list[ir.Expr] = []
            for choice in right.elts:
                test = ast.copy_location(new_node=ast.Compare(left=left, ops=[ast.Eq()], comparators=[choice]),
                                         old_node=node)
                test.suncoil_file = span.file  # type: ignore[attr-defined]
                checked = self.compare(test)
                if checked is None or isinstance(checked, Literal):
                    return None
                tests.append(checked)
            found: ir.Expr = ir.BoolOp(op="or", values=tests, span=span)
        else:
            items = self.known(right)
            if items is None:
                return None
            if isinstance(items.type, TupleType) and self.tuple_parts(items) is not None:
                parts = self.tuple_parts(items) or []
                items = ir.ListNew(type=ArrayType(item=parts[0].type, count=len(parts)), items=parts, span=items.span)
            if isinstance(items.type, (DictType, SetType)):
                key = self.expect(node=left, t=items.type.key if isinstance(items.type, DictType) else items.type.item)
                if key is None:
                    return None
                is_there = ir.Contains(item=key, items=items, span=span)
                return ir.Not(operand=is_there, span=span) if negated else is_there
            if not isinstance(items.type, (ListType, ArrayType, TextType)):
                self.diag.error(code="SC0305", message=f"`in` needs a list, not {items.type}", node=right)
                return None
            is_text = isinstance(items.type, TextType)
            if is_text or (isinstance(left, ast.Constant) and isinstance(left.value, bytes)):
                part = self.content(node=left, like=items.type)
                if part is None:
                    return None
                found = ir.ViewCall(name="contains", args=[items, part], type=BOOL, span=span)
                return ir.Not(operand=found, span=span) if negated else found
            assert isinstance(items.type, (ListType, ArrayType))
            item = self.expect(node=left, t=items.type.item)
            if item is None:
                return None
            found = ir.Contains(item=item, items=items, span=span)
        return ir.Not(operand=found, span=span) if negated else found

    def contains_computed(
        self, left: ast.expr, right: ast.Tuple | ast.List, negated: bool, node: ast.Compare,
    ) -> ir.Expr | None:
        """``x in (first(), second())``"""
        item = self.value(left)
        plain = self.plain(item) if item is not None else None
        if plain is None or isinstance(plain, Literal):
            return None
        choices = [self.expect(node=choice, t=plain.type) for choice in right.elts]
        checked = [choice for choice in choices if choice is not None]
        if len(checked) != len(choices):
            return None
        items = ir.ListNew(type=ArrayType(item=plain.type, count=len(checked)), items=checked, span=Span.of(right))
        found = ir.Contains(item=plain, items=items, span=Span.of(node))
        return ir.Not(operand=found, span=found.span) if negated else found

    def content(self, node: ast.expr, like: ValueType) -> ir.Expr | None:
        """Text to look for in text, or bytes in bytes."""
        value = self.value(node)
        if value is None:
            return None
        plain = self.plain(value)
        assert not isinstance(plain, Literal)
        is_text, wants_text = isinstance(plain.type, TextType), isinstance(like, TextType)
        is_bytes = isinstance(plain.type, (ListType, ArrayType)) and plain.type.is_bytes
        if is_text == wants_text and (is_text or is_bytes):
            return plain
        self.diag.error(code="SC0305", message=f"expected {'text' if wants_text else 'bytes'}, found {plain.type}",
                        node=node)
        return None

    def joined_text(self, parts: list[ir.Expr], node: ast.AST) -> ir.Expr | None:
        """``first + second`` and ``str(value)``"""
        pieces: list[str | ir.Expr] = []
        for part in parts:
            pieces += part.parts if isinstance(part, ir.Format) else [part.value if isinstance(part, ir.TextConst) else part]
        size = sum(shown_size(part.type) for part in parts)
        if size > MAX_FORMATTED:
            self.diag.error(code="SC0404",
                            message=f"this text can need {size} bytes; at most {MAX_FORMATTED} are supported",
                            node=node,
                            hint="`text += more` has no such limit")
            return None
        return ir.Format(parts=pieces, type=TextType(size), span=Span.of(node))

    def value_or_none(self, node: ast.IfExp) -> ir.Expr | None:
        """``value if condition else None``, and the other way round."""
        span = Span.of(node)
        is_none_last = is_none(node.orelse)
        given, wanted = (node.body, ast.IsNot) if is_none_last else (node.orelse, ast.Is)
        cond = self.condition(node.test)
        value = self.maybe_skipped(lambda: self.value(given))
        if cond is None or value is None:
            return None
        if tests_none(test=node.test, value=given, operator=wanted):
            plain = self.plain(value)
            assert not isinstance(plain, Literal)
            value = plain
        t = value.type if isinstance(value.type, OptionType) else OptionType(value.type)
        some: ir.Expr = value if isinstance(value.type, OptionType) else ir.Some(value=value, type=t, span=value.span)
        nothing = ir.NoneConst(type=t, span=span)
        return (ir.IfExpr(cond=cond, then=some, else_=nothing, type=t, span=span) if is_none_last
                else ir.IfExpr(cond=cond, then=nothing, else_=some, type=t, span=span))

    def if_expr(self, node: ast.IfExp) -> Typed | None:
        if is_none(node.body) != is_none(node.orelse):
            return self.value_or_none(node)
        cond = self.condition(node.test)
        a = self.maybe_skipped(lambda: self.expr(node.body))
        b = self.maybe_skipped(lambda: self.expr(node.orelse))
        if cond is None or a is None or b is None:
            return None
        if tests_none(test=node.test, value=node.body, operator=ast.IsNot):
            a = self.plain(a)
        if tests_none(test=node.test, value=node.orelse, operator=ast.Is):
            b = self.plain(b)
        if not isinstance(a, Literal) and not isinstance(b, Literal) and a.type != b.type:
            # One side may be None, so the result may be, too.
            if isinstance(a.type, OptionType) and a.type.item == b.type:
                b = ir.Some(value=b, type=a.type, span=b.span)
            elif isinstance(b.type, OptionType) and b.type.item == a.type:
                a = ir.Some(value=a, type=b.type, span=a.span)
        if isinstance(a, Literal) and isinstance(b, Literal):
            self.diag.error(code="SC0307", message="cannot infer the integer type of this expression", node=node,
                            hint="annotate the variable it is assigned to, e.g. `x: u64 = ...`")
            return None
        pair = self.unify(a=a, b=b, node=node, what="if/else", na=node.body, nb=node.orelse)
        if pair is None:
            return None
        return ir.IfExpr(cond=cond, then=pair[0], else_=pair[1], type=pair[0].type, span=Span.of(node))

    # ---- calls that give a value -------------------------------------------

    def call(self, node: ast.Call) -> Typed | None:
        name = self.fe.resolve(node.func)
        node = self.without_names(call=node, name=name, known=_NAMED_PARAMS)
        local = self.closures.lambda_of(node.func)
        if local is not None:
            return self.closures.call_lambda(function=local, call=node)
        if name is not None:
            return self.library_call(name=name, node=node)
        if isinstance(node.func, ast.Attribute) and node.func.attr == "from_bytes" \
                and isinstance(node.func.value, ast.Name):
            number = self.fe.resolve(node.func.value)
            if number in INT_TYPES:
                return self.from_bytes(t=INT_TYPES[number], node=node)
            if node.func.value.id == "int":
                self.diag.error(code="SC0102", message="`int.from_bytes` has no fixed size", node=node,
                                hint="use a sized type, for example `u64.from_bytes(data[:8], \"little\")`")
                return None
        builtin = node.func.id if isinstance(node.func, ast.Name) else ""
        if not self.fe.visible(builtin):
            if builtin in ("sum", "any", "all") or (builtin in ("min", "max") and len(node.args) == 1):
                return self.idioms.aggregate(name=builtin, node=node)
            if builtin in ("min", "max") and len(node.args) > 2 and not node.keywords:
                first = placed(new=ast.Call(func=node.func, args=node.args[:-1], keywords=[]), like=node)
                return self.int_call(
                    name=builtin,
                    node=placed(new=ast.Call(func=node.func, args=[first, node.args[-1]], keywords=[]), like=node))
            if builtin in ("min", "max", "abs"):
                return self.int_call(name=builtin, node=node)
            if builtin == "sorted":
                return self.idioms.sorted(node=node, t=None)
            if builtin == "next":
                return self.idioms.next(node)
            if builtin == "list":
                items_of = self.idioms.listed(node)
                return self.expr(items_of) if items_of is not None else None
            if builtin in ("dict", "set"):
                return self.dicts.converted(node=node, t=None)
            node = self.without_names(call=node, name=builtin, known=_BUILTIN_PARAMS)
            if (builtin in ("pow", "str", "bool")
                and self.bind(call=node, what=builtin, params=_BUILTIN_PARAMS[builtin]) is None):
                return None
            if builtin == "pow":
                return self.binop(placed(new=ast.BinOp(left=node.args[0], op=ast.Pow(), right=node.args[1]), like=node))
            if builtin == "str":
                return self.text_of(node=node.args[0], call=node)
            if builtin == "bool":
                return self.truth(node.args[0])
            if builtin == "len":
                return self.length(node)
            if builtin in ("ord", "chr"):
                return self.texts.character_call(node=node, name=builtin)
            if builtin == "bytes":
                size = node.args[0].value if len(node.args) == 1 and isinstance(node.args[0], ast.Constant) else None
                if type(size) is int and 0 < size <= MAX_ZEROS and not node.keywords:
                    return ir.BytesConst(value=bytes(size), type=ArrayType(item=U8, count=size, is_bytes=True),
                                         span=Span.of(node))
                items = byte_items(node)
                if items is None and len(node.args) == 1 and not node.keywords:
                    return self.bytes_of(source=node.args[0], node=node)
                if items is None:
                    self.diag.error(code="SC0409", message="bytes(...) takes a list of values", node=node,
                                    hint="for example: bytes([1, 2]), bytes([value]) or, for zeros, bytes(32)")
                    return None
                return self.list_new(node=items, t=ArrayType(item=U8, count=len(items.elts), is_bytes=True))
        elif builtin in self.fe.structs:
            struct = self.fe.structs[builtin]
            values = self.field_values(call=node, name=builtin, fields=struct.fields)
            return ir.StructNew(type=struct, values=values, span=Span.of(node)) if values is not None else None
        elif builtin in self.fe.enums:
            return self.enum_of_number(enum=self.fe.enums[builtin], node=node)
        elif builtin in self.fe.events:
            self.diag.error(code="SC0409", message="an event can only be used in emit(...)", node=node)
            return None
        if isinstance(node.func, ast.Attribute) and self.gives_instruction(node.func.value):
            return self.instruction_method(node=node, method=node.func)
        if isinstance(node.func, ast.Attribute) and self.own_method(node.func) is None:
            text_method = self.texts.method(node)
            if text_method is not None:
                return self.texts.call(node=node, name=text_method)
            dict_method = self.dicts.method(node)
            if dict_method is not None:
                return self.dicts.call(node=node, name=dict_method)
            if node.func.attr == "pop":
                return self.pop(node)
            if node.func.attr == "index":
                return self.position(call=node, func=node.func)
            if node.func.attr == "count":
                found = self.position(call=node, func=node.func)
                return ir.Count(item=found.item, items=found.items, span=found.span) if found is not None else None
            if node.func.attr == "copy" and not node.args and not node.keywords:
                return self.subscript(placed(new=ast.Subscript(value=node.func.value, slice=ast.Slice(),
                                                               ctx=ast.Load()), like=node))
            if node.func.attr == "join" and self.idioms.is_bytes_join(node):
                return self.idioms.joined_bytes(node)
            if node.func.attr in _CONTENT_METHODS:
                return self.content_method(node=node, func=node.func)
            if node.func.attr == "to_bytes":
                return self.to_bytes(node=node, func=node.func)
        if self.is_unknown_call(node):
            self.unknown_call(node)
            return None
        c = self.user_call(node)
        if c is not None and c.function.returns is None:
            self.diag.error(code="SC0409", message=f"`{ast.unparse(node.func)}` does not return a value", node=node)
            return None
        return c

    def bytes_of(self, source: ast.expr, node: ast.Call) -> ir.Expr | None:
        """``bytes(numbers)`` of a ``list[u8]``"""
        value = self.known(source)
        if value is None:
            return None
        if not isinstance(value.type, (ListType, ArrayType)) or value.type.item != U8:
            self.diag.error(code="SC0409", message=f"bytes(...) takes a list of u8, not {value.type}", node=node,
                            hint="for example: bytes([1, 2]), bytes([value]) or, for zeros, bytes(32)")
            return None
        size = value.type.max if isinstance(value.type, ListType) else value.type.count
        start = ir.IntConst(value=0, type=U64, span=value.span)
        return ir.Slice(value=value, start=start, stop=None, type=ListType(item=U8, max=size, is_bytes=True),
                        span=Span.of(node))

    def text_of(self, node: ast.expr, call: ast.Call) -> ir.Expr | None:
        """``str(value)``"""
        value = self.value(node)
        if value is None:
            return None
        if not isinstance(value.type, (IntType, BoolType, AddressType, EnumType, TextType)):
            self.diag.error(code="SC0305", message=f"str(...) does not work with {value.type}", node=node)
            return None
        return self.joined_text(parts=[value], node=call)

    def truth(self, node: ast.expr) -> ir.Expr | None:
        """``bool(value)``"""
        value = self.quiet_value(node)
        if value is not None and isinstance(value.type, IntType):
            return self.bool_expr(placed(new=ast.Compare(left=node, ops=[ast.NotEq()], comparators=[ast.Constant(0)]),
                                         like=node))
        return self.condition(node)

    def enum_of_number(self, enum: EnumType, node: ast.Call) -> ir.Expr | None:
        """``Color(number)``: fails if there is no such variant."""
        bound = self.bind(call=node, what=enum.name, params=["value"])
        typed = self.expr(bound["value"]) if bound is not None else None
        if typed is None or bound is None:
            return None
        number = self.plain(typed)
        if isinstance(number, (Literal, ir.IntConst)):
            if number.value not in enum.values:
                self.diag.error(code="SC0306", message=f"`{enum}` has no variant with the value {number.value}",
                                node=node)
                return None
            return ir.EnumConst(variant=enum.variants[enum.values.index(number.value)], type=enum, span=Span.of(node))
        if not isinstance(number.type, IntType):
            self.diag.error(code="SC0305", message=f"{enum}(...) takes an integer, not {number.type}",
                            node=bound["value"])
            return None
        return ir.EnumOfNumber(number=number, type=enum, span=Span.of(node))

    def content_method(self, node: ast.Call, func: ast.Attribute) -> ir.Expr | None:
        """``text.startswith(...)``, ``text.encode()``, ``data.hex()`` ..."""
        value = self.value(func.value)
        bound = self.bind(call=node, what=func.attr, params=_CONTENT_METHODS[func.attr])
        if value is None or bound is None:
            return None
        plain, span = self.plain(value), Span.of(node)
        assert not isinstance(plain, Literal)
        t = plain.type
        if isinstance(t, TextType) and func.attr == "encode":
            return ir.ViewCall(name="encode", args=[plain], type=ListType(item=U8, max=t.max, is_bytes=True), span=span,
                               generics=str(t.max))
        if isinstance(t, (ListType, ArrayType)) and t.is_bytes and func.attr in ("decode", "hex"):
            size = t.max if isinstance(t, ListType) else t.count
            size *= 2 if func.attr == "hex" else 1
            return ir.ViewCall(name=func.attr, args=[plain], type=TextType(size), span=span, generics=str(size),
                               can_fail=func.attr == "decode")
        is_content = isinstance(t, TextType) or (isinstance(t, (ListType, ArrayType)) and t.is_bytes)
        if not is_content or not bound:
            self.diag.error(code="SC0303", message=f"{t} has no `{func.attr}`", node=func)
            return None
        part = self.content(node=next(iter(bound.values())), like=t)
        return ir.ViewCall(name=func.attr, args=[plain, part], type=BOOL, span=span) if part is not None else None

    def to_bytes(self, node: ast.Call, func: ast.Attribute) -> ir.Expr | None:
        """``number.to_bytes(8, "little")``"""
        number = self.value(func.value)
        bound = self.bind(call=node, what="to_bytes", params=["length", "byteorder"])
        if number is None or bound is None:
            return None
        size, order = self.constant_number(bound["length"]), bound["byteorder"]
        if size is None or not 0 < size <= MAX_ZEROS or not isinstance(order, ast.Constant) \
                or order.value not in ("little", "big"):
            self.diag.error(code="SC0409", message='to_bytes takes a constant length, and "little" or "big"', node=node,
                            hint='for example: amount.to_bytes(8, "little")')
            return None
        plain = self.plain(number)
        assert not isinstance(plain, Literal)
        if not isinstance(plain.type, IntType) or plain.type.signed:
            self.diag.error(code="SC0305", message=f"to_bytes needs an unsigned integer, not {plain.type}",
                            node=func.value)
            return None
        return ir.NumberBytes(number=plain, is_big=order.value == "big",
                              type=ArrayType(item=U8, count=size, is_bytes=True), span=Span.of(node))

    def library_call(self, name: str, node: ast.Call) -> Typed | None:
        span = Span.of(node)
        if name in INT_TYPES:
            return self.convert(t=INT_TYPES[name], node=node)
        if name == "Address":
            return self.address(node)
        if name in WRAPPING:
            return self.int_call(name=name, node=node)
        if name == "deepcopy":
            bound = self.bind(call=node, what=name, params=["x"])
            self.copied |= {bound["x"]} if bound is not None else set()
            copied = self.value(bound["x"]) if bound is not None else None
            return ir.Copied(value=copied, type=copied.type, span=span) if copied is not None else None
        if name in FULL_WIDTH or name == "isqrt":
            return self.unsigned_call(name=name, node=node)
        if name in _RUNTIME_CALLS:
            params, result = _RUNTIME_CALLS[name]
            bound = self.bind(call=node, what=name, params=["size"] if params else [])
            if bound is None:
                return None
            args = [self.expect(node=value, t=t) for value, t in zip(bound.values(), params)]
            checked = [a for a in args if a is not None]
            return (ir.RuntimeCall(name=name, args=checked, type=result, span=span) if len(checked) == len(args)
                    else None)
        if name in HASHES:
            hashed = [self.hashed_value(a) for a in node.args]
            values = [v for v in hashed if v is not None]
            if len(values) != len(hashed) or not self.check_buffer(values=values, where=node):
                return None
            return ir.Hash(name=name, values=values, span=span)
        if name == "find_address":
            seeds = self.seed_list(nodes=node.args, node=node)
            other = [keyword for keyword in node.keywords if keyword.arg != "program"]
            if other:
                self.diag.error(code="SC0409", message=f"`find_address` has no parameter `{other[0].arg}`", node=node,
                                hint='usage: find_address("vault", owner.key), or with `program=...` for another program')
                return None
            owner = self.expect(node=node.keywords[0].value, t=ADDRESS) if node.keywords else None
            if seeds is None or (node.keywords and owner is None):
                return None
            return ir.FindAddress(seeds=seeds, program=owner, span=span)
        if name == "discriminator":
            text = node.args[0] if len(node.args) == 1 else None
            if not (isinstance(text, ast.Constant) and isinstance(text.value, str)):
                self.diag.error(code="SC0409", message="discriminator(...) takes a text literal", node=node,
                                hint='for example: discriminator("global:swap"), for an Anchor instruction `swap`')
                return None
            digest = hashlib.sha256(text.value.encode()).digest()[:ir.DISCRIMINATOR_SIZE]
            return ir.BytesConst(value=digest, type=ArrayType(item=U8, count=len(digest), is_bytes=True), span=span)
        if name == "address_of" or name in ACCOUNT_INFO:
            return self.account_info(name=name, node=node)
        if name in ("read", "returned_value"):
            return self.read(name=name, node=node)
        what = "is a statement, not a value" if name in ACTIONS or name in ("require", "emit") else "cannot be used here"
        self.diag.error(code="SC0409", message=f"{name}(...) {what}", node=node)
        return None

    def convert(self, t: IntType, node: ast.Call) -> ir.Expr | None:
        if len(node.args) != 1 or node.keywords:
            self.diag.error(code="SC0409", message=f"{t}(...) takes exactly one argument", node=node)
            return None
        typed = self.expr(node.args[0])
        if typed is None:
            return None
        v = self.plain(typed)
        if isinstance(v, Literal):
            return self.coerce(typed=v, t=t, node=node.args[0])
        if isinstance(v.type, TextType):
            return ir.ViewCall(name="parse", args=[v], type=t, span=Span.of(node), generics=t.name, can_fail=True,
                               is_text=True)
        if isinstance(v.type, BoolType):  # True is 1
            return ir.IfExpr(cond=v, then=ir.IntConst(value=1, type=t, span=v.span),
                             else_=ir.IntConst(value=0, type=t, span=v.span), type=t, span=Span.of(node))
        if not isinstance(v.type, IntType):
            self.diag.error(code="SC0305", message=f"cannot convert {v.type} to {t}", node=node)
            return None
        if isinstance(v, ir.IntConst):
            return self.coerce(typed=Literal(value=v.value, span=Span.of(node)), t=t, node=node.args[0])
        return v if v.type == t else ir.Convert(operand=v, type=t, span=Span.of(node))

    def address(self, node: ast.Call) -> ir.Expr | None:
        text = node.args[0] if len(node.args) == 1 and not node.keywords else None
        if not (isinstance(text, ast.Constant) and isinstance(text.value, str)):
            self.diag.error(code="SC0409", message="Address(...) takes the address as text", node=node,
                            hint='for example: Address("11111111111111111111111111111111")')
            return None
        try:
            return ir.AddressConst(value=base58.decode_address(text.value), span=Span.of(node))
        except ValueError as e:
            self.diag.error(code="SC0306", message=f"not a Solana address: {e}", node=text)
            return None

    def account_info(self, name: str, node: ast.Call) -> ir.Expr | None:
        arg = node.args[0] if len(node.args) == 1 and not node.keywords else None
        if arg is None:
            self.diag.error(code="SC0409", message=f"{name}(...) takes one account", node=node)
            return None
        if name == "data_size" and self.gives_instruction(arg):
            return self.instruction_info(name="data_size", instruction=arg, args=[], t=U64, node=node)
        account = self.accounts.get(arg.id) if isinstance(arg, ast.Name) else None
        if account is None:
            self.diag.error(code="SC0418", message=f"{name}(...) takes one account parameter", node=arg)
            return None
        self.use_self(account=account, needs_state=name != "address_of")
        if name == "address_of":
            return ir.KeyRef(account=account, span=Span.of(node))
        if not self.check_open(account=account, node=arg):
            return None
        info = ir.Info(name)
        if account.init and account.account is not None and account.account.pda:
            self.diag.error(code="SC0418",
                            message=f"`{account.name}` is created when the instruction ends and has no state yet",
                            node=node)
            return None
        return ir.AccountInfo(info=info, account=account, type=_INFO_TYPES[info], span=Span.of(node))

    def read(self, name: str, node: ast.Call) -> ir.Expr | None:
        """``read(account, offset, T)`` and ``returned_value(program, T)``"""
        is_read = name == "read"
        bound = self.bind(call=node, what=name,
                          params=["account", "offset", "type"] if is_read else ["program", "type"])
        if bound is None:
            return None
        t = self.fe.value_type(bound["type"])
        if is_read and self.gives_instruction(bound["account"]):
            position = self.expect(node=bound["offset"], t=U64)
            if t is None or position is None:
                return None
            return self.instruction_info(name="read", instruction=bound["account"], args=[position], t=t, node=node)
        if is_read:
            kinds = [k for k in ir.AccountKind if k is not ir.AccountKind.PROGRAM_ACCOUNT]
            account = self.account_of(action=name, role="account", node=bound["account"], kinds=kinds,
                                      wanted="an AnyAccount", writable=False)
            offset = self.expect(node=bound["offset"], t=U64)
            if t is None or account is None or offset is None:
                return None
            return ir.ReadData(account=account, offset=offset, type=t, span=Span.of(node))
        program = self.account_of(action=name, role="program", node=bound["program"], kinds=[ir.AccountKind.PROGRAM],
                                  wanted="a Program",
                                  writable=False)
        return (ir.ReturnedValue(program=program, type=t, span=Span.of(node)) if t is not None and program is not None
                else None)

    def length(self, node: ast.Call) -> ir.Expr | None:
        arg = node.args[0] if len(node.args) == 1 and not node.keywords else None
        if arg is None:
            self.diag.error(code="SC0409", message="len(...) takes one list, text or bytes", node=node)
            return None
        if self.rest is not None and isinstance(arg, ast.Name) and arg.id == self.rest.name:
            return ir.RuntimeCall(name="rest_length", args=[], type=U64, span=Span.of(node))
        transaction = self.instructions_of(arg)
        if transaction is not None:
            return ir.TransactionInfo(name="count", account=transaction, args=[], type=U64, span=Span.of(node))
        if isinstance(arg, ast.Attribute) and arg.attr == "accounts" and self.gives_instruction(arg.value):
            return self.instruction_info(name="account_count", instruction=arg.value, args=[], t=U64, node=node)
        view = self.dicts.view(arg)
        items = self.dicts.small_set(arg) if isinstance(arg, ast.Set) else self.known(view[0] if view is not None else arg)
        if items is None:
            return None
        if isinstance(items.type, TextType):
            return ir.ViewCall(name="characters", args=[items], type=U64, span=Span.of(node), is_text=True)
        if isinstance(items.type, TupleType):
            return ir.IntConst(value=len(items.type.fields), type=U64, span=Span.of(node))
        if not isinstance(items.type, (ListType, ArrayType, DictType, SetType)):
            self.diag.error(code="SC0305", message=f"{items.type} has no length", node=node)
            return None
        if isinstance(items, ir.ConstantList) and isinstance(items.type, ArrayType):
            return ir.IntConst(value=items.type.count, type=U64, span=Span.of(node))
        return ir.Length(value=items, span=Span.of(node))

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
            return variable.transaction, ir.Local(name=node.id, type=U64, span=span)
        assert isinstance(node, ast.Subscript)
        account = self.instructions_of(node.value)
        assert account is not None
        index = self.expr(node.slice) if not isinstance(node.slice, ast.Slice) else self.index_value(node.slice)
        if isinstance(index, Literal) and index.value < 0:
            back = ir.IntConst(value=-index.value, type=U64, span=span)
            return account, ir.TransactionInfo(name="from_end", account=account, args=[back], type=U64, span=span)
        checked = self.coerce(typed=index, t=U64, node=node.slice) if index is not None else None
        return ((account, ir.TransactionInfo(name="at", account=account, args=[checked], type=U64, span=span))
                if checked is not None else None)

    def instruction_info(
        self, name: str, instruction: ast.expr, args: list[ir.Expr], t: ValueType, node: ast.AST,
    ) -> ir.Expr | None:
        found = self.instruction(instruction)
        return (ir.TransactionInfo(name=name, account=found[0], args=[found[1], *args], type=t, span=Span.of(node))
                if found is not None else None)

    def transaction_attribute(self, p: ir.AccountParam, node: ast.Attribute) -> ir.Expr | None:
        if node.attr == "current_index":
            return ir.TransactionInfo(name="current_index", account=p, args=[], type=U64, span=Span.of(node))
        if node.attr == "instructions":
            self.diag.error(code="SC0412", message="the instructions cannot be used as a value", node=node,
                            hint=f"use `{ast.unparse(node)}[-1]`, `len(...)` or a `for` loop")
            return None
        self.diag.error(code="SC0303", message=f"a Transaction has no attribute `{node.attr}`", node=node,
                        hint="attributes: key, instructions, current_index")
        return None

    def instruction_attribute(self, node: ast.Attribute) -> ir.Expr | None:
        if node.attr == "program":
            return self.instruction_info(name="program", instruction=node.value, args=[], t=ADDRESS, node=node)
        hint = "attributes: program, accounts, calls(...); for its data, use `read(instruction, offset, type)`"
        if node.attr == "accounts":
            self.diag.error(code="SC0412", message="the accounts of an instruction cannot be used as a value",
                            node=node,
                            hint=f"use `{ast.unparse(node)}[i]` or `len({ast.unparse(node)})`")
        else:
            self.diag.error(code="SC0303", message=f"an instruction has no attribute `{node.attr}`", node=node,
                            hint=hint)
        return None

    def instruction_account(self, instruction: ast.expr, node: ast.Subscript) -> ir.Expr | None:
        index = self.index_value(node.slice)
        position = index if index is None or index.type == U64 else ir.Convert(operand=index, type=U64, span=index.span)
        return (self.instruction_info(name="account", instruction=instruction, args=[position], t=ADDRESS, node=node)
                if position is not None else None)

    def instruction_method(self, node: ast.Call, method: ast.Attribute) -> ir.Expr | None:
        if method.attr == "calls":
            return self.instruction_calls(node=node, instruction=method.value)
        if method.attr == "verifies":
            return self.instruction_verifies(node=node, instruction=method.value)
        self.diag.error(code="SC0303", message=f"an instruction has no method `{method.attr}`", node=node,
                        hint="methods: calls(...), verifies(...)")
        return None

    def instruction_verifies(self, node: ast.Call, instruction: ast.expr) -> ir.Expr | None:
        """``instruction.verifies(signer, amount, nonce)``"""
        if len(node.args) < 2 or node.keywords:
            self.diag.error(code="SC0409", message="verifies(...) takes the address of the signer, and the message",
                            node=node,
                            hint="for example: check.verifies(oracle.key, price, timestamp)")
            return None
        found = self.instruction(instruction)
        signer = self.expect(node=node.args[0], t=ADDRESS)
        values = [self.hashed_value(a) for a in node.args[1:]]
        message = [v for v in values if v is not None]
        if (found is None or signer is None or len(message) != len(values)
            or not self.check_buffer(values=message, where=node)):
            return None
        return ir.InstructionVerifies(account=found[0], index=found[1], signer=signer, message=message,
                                      span=Span.of(node))

    def instruction_calls(self, node: ast.Call, instruction: ast.expr) -> ir.Expr | None:
        """``instruction.calls(repay, pool=address_of(pool))``"""
        target = node.args[0] if len(node.args) == 1 else None
        if isinstance(target, ast.Name) and self.lookup(target.id) is not None:
            self.diag.error(code="SC0409", message=f"`{target.id}` is a variable here, not an instruction", node=target,
                            hint="give the variable another name")
            return None
        names = [k.arg for k in node.keywords if k.arg is not None]
        if not (isinstance(target, ast.Name) and target.id in self.fe.instruction_names and self.fe.visible(target.id)) \
                or len(names) != len(node.keywords):
            self.diag.error(code="SC0409",
                            message="calls(...) takes an instruction of this program, and addresses of its accounts",
                            node=node, hint="for example: last.calls(repay, pool=address_of(pool))")
            return None
        found = self.instruction(instruction)
        addresses = [self.expect(node=k.value, t=ADDRESS) for k in node.keywords]
        checked = [a for a in addresses if a is not None]
        if found is None or len(checked) != len(addresses):
            return None
        call = ir.InstructionCalls(account=found[0], index=found[1], function=target.id, names=names, addresses=checked,
                                   span=Span.of(node))
        self.fe.instruction_calls.append((call, node))
        return call

    def unsigned_call(self, name: str, node: ast.Call) -> ir.Expr | None:
        """``mul_div(a, b, divisor)``, ``mul_div_up(...)`` and ``isqrt(value)``"""
        params = ["value"] if name == "isqrt" else ["a", "b", "divisor"]
        bound = self.bind(call=node, what=name, params=params)
        if bound is None:
            return None
        typed = [self.expr(value) for value in bound.values()]
        values = [self.plain(v) for v in typed if v is not None]
        if len(values) != len(params):
            return None
        known = next((v for v in values if not isinstance(v, Literal)), None)
        if known is None:
            self.diag.error(code="SC0307", message=f"cannot infer the integer type of `{name}`", node=node,
                            hint=f"give one of its values a type, e.g. `u64({ast.unparse(bound[params[0]])})`")
            return None
        if not isinstance(known.type, IntType) or known.type.signed:
            self.diag.error(code="SC0302", message=f"`{name}` needs unsigned integers, not {known.type}", node=node)
            return None
        args = [self.coerce(typed=v, t=known.type, node=n) for v, n in zip(values, bound.values())]
        checked = [a for a in args if a is not None]
        return (ir.IntCall(name=name, args=checked, type=known.type, span=Span.of(node)) if len(checked) == len(args)
                else None)

    def int_call(self, name: str, node: ast.Call) -> Typed | None:
        """min, max, abs and wrapping_add/sub/mul"""
        count = 1 if name == "abs" else 2
        if len(node.args) != count or node.keywords:
            self.diag.error(code="SC0409",
                            message=f"{name}(...) takes {'one integer' if count == 1 else 'two integers'}", node=node)
            return None
        typed = [self.expr(a) for a in node.args]
        values = [self.plain(v) for v in typed if v is not None]
        if len(values) != count:
            return None
        literals = [v.value for v in values if isinstance(v, Literal)]
        if len(literals) == count:
            functions: dict[str, Callable[..., int]] = {"min": min, "max": max, "abs": abs}
            if name in functions:
                return Literal(value=functions[name](*literals), span=Span.of(node))
            self.diag.error(code="SC0307", message=f"cannot infer the integer type of `{name}`", node=node)
            return None
        if count == 2:
            pair = self.unify(a=values[0], b=values[1], node=node, what=name, na=node.args[0], nb=node.args[1])
            if pair is None:
                return None
            values = list(pair)
        args = [v for v in values if not isinstance(v, Literal)]
        t = args[0].type
        if name in ("min", "max") and not isinstance(t, IntType) and has_order(t):
            return self.idioms.smaller(name=name, first=args[0], second=args[1], span=Span.of(node))
        if not isinstance(t, IntType):
            self.diag.error(code="SC0302", message=f"`{name}` needs integers, not {t}", node=node)
            return None
        if name == "abs" and not t.signed:
            return args[0]
        return ir.IntCall(name=name, args=args, type=t, span=Span.of(node))


def _symbol(op: ast.AST) -> str:
    return _SYMBOLS.get(type(op), type(op).__name__)
