"""Front end, part 1: Python source → resolved, type-checked ``ir.Program``.

This part handles the module level: imports, constants, classes and function
signatures. Part 2 (``body``) checks the code inside functions.

The compiler never imports or runs the user's program; it reads the AST
produced by Python's own parser. Errors are collected (not raised one by
one) so a single run reports as many problems as possible.
"""

from __future__ import annotations

import ast
import builtins
import hashlib
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TypeGuard

from ..addresses import INSTRUCTIONS_SYSVAR
from ..project import ProjectError
from . import ir
from .body import BodyChecker, Change, PlacePath, describe, is_docstring, suggest
from .classes import (
    class_method, inherited, is_constant, is_inherited, makes_objects, member_name, with_full_names,
)
from .closures import LocalFunction, without_star
from .diagnostics import CompileError, Diagnostic, Diagnostics, Span
from .idioms import placed
from .names import DECORATORS, STANDARD_NAMES, SUNCOIL_NAMES
from .optional import Presence
from .typed import Literal, Typed, is_hashable, is_mutable
from .types import (
    ADDRESS, BOOL, INT_TYPES, U8, ArrayType, BoolType, DictType, EnumType, IntType, ListType, OptionType, SetType, StructType,
    TextType,
    TupleType, ValueType, memory_layout, parts_of,
)

RESERVED_FIELDS = frozenset({"key"})  # of accounts, where it is the address
_LISTED_ACCOUNTS = frozenset({"AnyAccount", "Mint", "Signer", "TokenAccount", "Wallet"})
"""Types that ``list[...]`` can have, besides the program's own accounts."""
FIRST_USER_ERROR = 6000
MAX_VALUE_SIZE = 2000
"""Structs, events and arguments live on the stack, whose frames have 4096 bytes."""
MAX_ACCOUNT_SIZE = 10240
"""The most bytes Solana lets a program create at once."""
MAX_HELD_SIZE = 32 * 1024 - 8
"""Accounts are held on the heap, which has 32 KB; see ``memory.rs``."""
MAX_RETURN_SIZE = 1024
"""Solana's limit for the value an instruction returns."""
MAX_DEPTH = 150
"""How deep statements and expressions can be nested."""

_IMPLICIT = {
    ir.AccountKind.SYSTEM_PROGRAM: "system_program",
    ir.AccountKind.TOKEN_PROGRAM: "token_program",
    ir.AccountKind.TOKEN_2022_PROGRAM: "token_2022_program",
    ir.AccountKind.ASSOCIATED_TOKEN_PROGRAM: "associated_token_program",
}
_LIBRARY_ACCOUNTS = {
    "Signer": ir.AccountKind.SIGNER,
    "Payer": ir.AccountKind.SIGNER,
    "Wallet": ir.AccountKind.WALLET,
    "TokenAccount": ir.AccountKind.TOKEN_ACCOUNT,
    "Mint": ir.AccountKind.MINT,
    "Program": ir.AccountKind.PROGRAM,
    "Transaction": ir.AccountKind.TRANSACTION,
    "AnyAccount": ir.AccountKind.ANY,
}


_TOO_DEEP = "this code is nested too deeply"
_TOO_DEEP_HINT = "split long expressions with variables, and long `if`/`elif` chains with functions"


def compile_source(source: str, path: str = "<program>") -> ir.Program:
    """Compile Suncoil source to IR. Raises ``CompileError`` on any error."""
    try:
        return Frontend(source=source, path=path).run()
    except RecursionError:
        name = Path(path).name
        too_deep = Diagnostic(code="SC0101", message=_TOO_DEEP,
                              span=Span(line=1, col=0, end_line=1, end_col=1, file=name), hint=_TOO_DEEP_HINT)
        raise CompileError(diagnostics=[too_deep], sources={name: source}) from None


def compile_file(path: str | Path) -> ir.Program:
    p = Path(path)
    return compile_source(source=read_source(p), path=str(p))


@dataclass
class Module:
    """One Python file of the program."""

    file: str
    imports: dict[str, str] = field(default_factory=dict)  # local name -> suncoil name
    names: set[str] = field(default_factory=set)  # the program's own names usable in this file
    constants: list[ast.AnnAssign | ast.Assign] = field(default_factory=list)
    classes: list[ast.ClassDef] = field(default_factory=list)
    functions: list[ast.FunctionDef] = field(default_factory=list)


@dataclass
class FunctionInfo:
    """A function while it is being checked, and its effects on callers."""

    function: ir.Function
    node: ast.FunctionDef
    module: Module
    state: str = "new"  # "new" | "checking" | "done"
    calls_programs: bool = False
    withdraws: bool = False
    changes: set[Change] = field(default_factory=set)  # to its accounts
    value_reads: set[tuple[str, PlacePath]] = field(default_factory=set)  # the parts of its values that it reads
    links: set[tuple[PlacePath, PlacePath]] = field(default_factory=set)  # places that get the same object
    replaces: set[PlacePath] = field(default_factory=set)  # fields of its accounts that get a new value
    reads_bump: bool = False  # of its own account
    uses_state: bool = False  # its account must exist on the chain already
    is_property: bool = False
    is_static: bool = False  # a method without `self`
    keyword_only: frozenset[str] = frozenset()
    source: tuple[ast.FunctionDef, ir.AccountDef | StructType | EnumType | None] | None = None  # what ``signature`` got
    variadic: str = ""  # the name of `*args`; then only its versions are functions of the program
    versions: dict[int, FunctionInfo] = field(default_factory=dict)  # by the room of `*args`
    captured: tuple[str, ...] = ()  # what a nested function uses from around it
    functions: dict[str, LocalFunction] = field(default_factory=dict)  # nested functions that it can call


@dataclass
class Default:
    """``fee: u64 = FEE`` of a parameter or a @struct field."""

    node: ast.expr
    type: ValueType
    module: Module
    value: ir.Expr | None = None
    is_checked: bool = False


class Frontend:
    def __init__(self, source: str, path: str) -> None:
        self.source = source
        self.path = Path(path)
        self.diag = Diagnostics()
        self.sources: dict[str, str] = {}
        self.modules: dict[str, Module] = {}
        self.module = Module("")
        self.enums: dict[str, EnumType] = {}
        self.structs: dict[str, StructType] = {}
        self.broken_types: set[str] = set()  # classes without a decorator
        self.broken_fields: set[tuple[str, str]] = set()  # class and name of those without a valid type
        self.pending_structs: dict[str, tuple[ast.ClassDef, Module]] = {}
        self.constants: dict[str, Typed] = {}  # those of classes as `Class.NAME`
        self.class_nodes: dict[str, tuple[ast.ClassDef, Module]] = {}
        self.kinds: dict[str, str | None] = {}  # of classes
        self.flat_classes: dict[str, ast.ClassDef | None] = {}  # None while bases are looked up
        self.exceptions: dict[str, str] = {}  # classes, and the message of an error without one
        self.kept: list[Diagnostic] = []  # errors in functions, which are found only once
        self.constant_lists: dict[str, ir.Expr] = {}
        self.aliases: dict[str, tuple[ast.expr, Module]] = {}  # with the file whose names it uses
        self.broken_constants: set[str] = set()
        self.accounts: dict[str, ir.AccountDef] = {}
        self.events: dict[str, ir.EventDef] = {}
        self.functions: dict[str, FunctionInfo] = {}
        self.methods: dict[tuple[str, str], FunctionInfo] = {}
        self.struct_methods: dict[tuple[str, str], FunctionInfo] = {}
        self.pending_methods: list[tuple[str, ast.FunctionDef, Module]] = []  # of @struct classes
        self.defaults: dict[tuple[str, str], Default] = {}  # by function or @struct class, and name
        self.tuples: dict[tuple[ValueType, ...], TupleType] = {}
        self.instruction_names: set[str] = set()
        self.instruction_calls: list[tuple[ir.InstructionCalls, ast.Call]] = []
        self.errors: dict[str, ir.ErrorDef] = {}
        self.native: dict[str, str] = {}
        self.context_managers: dict[str, ast.FunctionDef] = {}
        self.local_functions: list[FunctionInfo] = []  # those inside of others
        self.nested_count = 0
        self.own_class = ""  # what `Self` means in a signature

    # ---- the whole program ----

    def run(self) -> ir.Program:
        self.load(source=self.source, file=self.path.name)
        if self.diag:
            raise CompileError(diagnostics=self.diag.items, sources=self.sources)

        accounts: list[tuple[ast.ClassDef, Module]] = []
        methods: list[tuple[ir.AccountDef, ast.FunctionDef, Module]] = []
        events: list[tuple[ast.ClassDef, Module]] = []
        for module in self.modules.values():
            self.class_nodes |= {cls.name: (cls, module) for cls in module.classes}
        for name, (cls, module) in self.class_nodes.items():
            with self.inside(module):
                self.kinds[name] = self.class_kind(cls)
        for name, (cls, module) in self.class_nodes.items():
            kind = self.kinds[name]
            cls = self.flat_class(name)
            if kind == "enum":
                with self.inside(module):
                    self.enum_class(cls)
            elif kind == "struct":
                self.pending_structs[name] = (cls, module)
            elif kind == "account":
                accounts.append((cls, module))
            elif kind == "event":
                events.append((cls, module))
        for module in self.modules.values():
            self.module_constants(module)
        for name in list(self.pending_structs):
            self.struct_type(name)
        for cls, module in accounts:
            with self.inside(module):
                acct, nodes = self.account_class(cls)
            self.accounts[acct.name] = acct
            methods += [(acct, node, self.module_of(node)) for node in nodes if not self.is_only_for_values(node)]
        for cls, module in events:
            with self.inside(module):
                fields = [ir.DataParam(name=n, type=t, span=Span.of(node)) for n, t, node in self.plain_fields(cls)]
                self.events[cls.name] = ir.EventDef(name=cls.name, fields=fields, span=Span.of(cls))

        instructions: list[tuple[ast.FunctionDef, Module]] = []
        for module in self.modules.values():
            for fn in module.functions:
                with self.inside(module):
                    kind = self.function_kind(fn)
                    if kind == "instruction":
                        self.instruction_names.add(fn.name)
                        instructions.append((fn, module))
                    elif kind == "context manager":
                        self.context_managers[fn.name] = fn
                    else:
                        self.functions[fn.name] = self.signature(fn=fn, owner=None)
        for acct, method, module in methods:
            with self.inside(module):
                info = self.signature(fn=method, owner=acct)
            if info.is_static:
                self.struct_methods[acct.name, method.name] = info
            else:
                self.methods[acct.name, method.name] = info
                if not info.variadic:
                    acct.methods.append(info.function)
        for owner, method, module in self.pending_methods:
            with self.inside(module):
                self.struct_methods[owner, method.name] = self.signature(
                    fn=method, owner=self.structs.get(owner) or self.enums[owner])
        for owner, name in self.defaults:
            self.default_value(owner=owner, name=name)
        for info in [*self.functions.values(), *self.methods.values(), *self.struct_methods.values()]:
            self.check_all(info)

        checked: list[ir.Instruction] = []
        for fn, module in instructions:
            with self.inside(module):
                checked.append(self.instruction(fn))
        self.check_discriminators(checked)
        self.complete_instruction_calls(checked)
        if not checked and not self.diag:
            self.diag.error(code="SC0401", message="the program has no instructions",
                            node=Span(line=1, col=0, end_line=1, end_col=1, file=self.path.name),
                            hint="add a function decorated with @instruction")
        if self.diag:
            raise CompileError(diagnostics=self.diag.items, sources=self.sources)
        return ir.Program(
            name=self.path.stem,
            accounts=list(self.accounts.values()),
            instructions=checked,
            errors=list(self.errors.values()),
            enums=list(self.enums.values()),
            structs=list(self.structs.values()),
            events=list(self.events.values()),
            functions=[version.function for info in
                       [*self.functions.values(), *self.struct_methods.values(), *self.local_functions]
                       for version in (info.versions.values() if info.variadic else [info])],
            tuples=list(self.tuples.values()),
            sources=self.sources,
            native=self.native,
            constant_lists=self.constant_lists,
        )

    def check_discriminators(self, instructions: list[ir.Instruction]) -> None:
        """No instruction may be hidden by an earlier one with a shorter or
        equal discriminator."""
        for i, a in enumerate(instructions):
            for b in instructions[i + 1:]:
                if a.discriminator.startswith(b.discriminator) or b.discriminator.startswith(a.discriminator):
                    self.diag.error(code="SC0421", message=f"`{b.name}` and `{a.name}` have overlapping discriminators",
                                    node=b.span)

    def complete_instruction_calls(self, instructions: list[ir.Instruction]) -> None:
        """Find what ``instruction.calls(function, name=address)`` looks for."""
        by_name = {i.name: i for i in instructions}
        for call, node in self.instruction_calls:
            called = by_name[call.function]
            call.discriminator = called.discriminator
            names = [a.name for a in called.accounts if not a.implicit]
            for name, keyword in zip(call.names, node.keywords):
                if name in names:
                    call.positions.append(names.index(name))
                    continue
                self.diag.error(code="SC0409", message=f"`{call.function}` has no account `{name}`", node=keyword.value,
                                hint=suggest(name=name, known=names) or f"accounts: {', '.join(names) or 'none'}")

    @contextmanager
    def inside(self, module: Module) -> Iterator[None]:
        """Resolve names as seen in ``module``."""
        previous, self.module = self.module, module
        yield
        self.module = previous

    # ---- files and imports ----

    def load(self, source: str, file: str) -> None:
        """Parse one file, and the program's files it imports."""
        self.sources[file] = source
        try:
            tree = ast.parse(source=source, filename=file)
        except SyntaxError as e:
            line = e.lineno or 1
            col = (e.offset or 1) - 1
            self.diag.error(code="SC0100", message=f"invalid Python syntax: {e.msg}",
                            node=Span(line=line, col=col, end_line=line, end_col=col + 1, file=file))
            return
        _QuotedTypes().visit(tree)
        tree = with_plain_names(tree=tree, modules=self.module_names(tree))
        for node in ast.walk(tree):
            node.suncoil_file = file  # type: ignore[attr-defined]  # read by Span.of
        if not self.check_tree(tree):
            return
        module = Module(file)
        qualified = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and "." in node.id}
        module.imports = {name: name.rpartition(".")[2] for name in qualified}
        with self.inside(module):
            for i, stmt in enumerate(tree.body):
                if not (i == 0 and is_docstring(stmt)):
                    self.top_level(stmt=stmt, module=module)
            self.definitions(module)
        self.modules[file] = module

    def module_names(self, tree: ast.Module) -> dict[str, str]:
        """What ``import math`` and ``import suncoil as sc`` define."""
        aliases = [alias for stmt in tree.body if isinstance(stmt, ast.Import) for alias in stmt.names]
        return {alias.asname or alias.name: alias.name for alias in aliases if alias.name in STANDARD_NAMES}

    def check_tree(self, tree: ast.Module) -> bool:
        """Rejects code that no later step can work with."""
        nodes: list[tuple[ast.AST, int]] = [(tree, 0)]
        while nodes:
            node, depth = nodes.pop()
            if depth > MAX_DEPTH:
                self.diag.error(code="SC0101", message=_TOO_DEEP, node=node, hint=_TOO_DEEP_HINT)
                return False
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and not _is_unicode(node.value):
                self.diag.error(code="SC0306",
                                message="this text contains half of a character, which UTF-8 cannot store", node=node,
                                hint="for bytes, write b\"...\"")
                return False
            nodes += [(child, depth + 1) for child in ast.iter_child_nodes(node)]
        return True

    def top_level(self, stmt: ast.stmt, module: Module) -> None:
        if isinstance(stmt, ast.ImportFrom):
            self.import_from(stmt)
        elif isinstance(stmt, ast.Import):
            for alias in stmt.names:
                if alias.name not in STANDARD_NAMES:
                    self.diag.error(code="SC0202", message=f"cannot import `{alias.name}`", node=alias,
                                    hint=f"programs can import {', '.join(sorted(STANDARD_NAMES))}, and with "
                                         "`from file import name` their own files")
        elif isinstance(stmt, ast.ClassDef):
            module.classes.append(stmt)
        elif isinstance(stmt, ast.FunctionDef):
            module.functions.append(stmt)
        elif isinstance(stmt, ast.AsyncFunctionDef):
            self.diag.error(code="SC0101", message="async functions are not supported", node=stmt)
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
            module.constants.append(stmt)
        elif isinstance(stmt, ast.Assign) and member_name(stmt) is not None:
            module.constants.append(stmt)
        elif isinstance(stmt, ast.Assign):
            self.diag.error(code="SC0101", message="a constant is one name and its value", node=stmt,
                            hint="for example: FEE: u64 = 5")
        else:
            self.diag.error(code="SC0101", message=f"{describe(stmt)} is not allowed at module level", node=stmt,
                            hint="a program contains imports, constants, classes and functions")

    def is_alias(self, stmt: ast.stmt) -> TypeGuard[ast.Assign]:
        """``Hash = Annotated[bytes, Exactly(32)]``, ``Amount = u64``, ``Limit = u64 | None``"""
        return isinstance(stmt, ast.Assign) and self.is_type(stmt.value)

    def is_type(self, node: ast.expr) -> bool:
        """True for an expression that names a type of values."""
        if isinstance(node, ast.Subscript):
            return self.is_tuple(node) or self.resolve(node.value) in ("Annotated", "Mut", "Init", "InitIfNeeded")
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return self.is_type(node.left)
        if not isinstance(node, ast.Name):
            return False
        is_library_type = self.resolve(node) in {*INT_TYPES, "Address", *_LIBRARY_ACCOUNTS}
        is_own_type = self.visible(node.id) and (node.id in self.class_nodes or node.id in self.aliases)
        return is_library_type or is_own_type or (node.id == "bool" and not self.is_global("bool"))

    def alias(self, stmt: ast.Assign) -> None:
        """Remember a name for a type. It is checked first, so it cannot
        contain itself."""
        name = defined_name(stmt)
        value = stmt.value
        is_fixed = isinstance(value, ast.Subscript) and self.fixed_address(value) is not None
        if is_fixed or self.value_type(value) is not None:
            self.aliases[name] = (value, self.module)
        else:
            self.broken_types.add(name)

    def alias_of(self, node: ast.expr) -> tuple[ast.expr, Module] | None:
        """The type that a name stands for, and the file that defines it."""
        if isinstance(node, ast.Name) and self.visible(node.id):
            return self.aliases.get(node.id)
        return None

    def definitions(self, module: Module) -> None:
        """Collect the names a file defines; the program shares one set of names."""
        nodes: list[tuple[str, ast.AST]] = [(defined_name(c), c) for c in module.constants]
        nodes += [(cls.name, cls) for cls in module.classes]
        nodes += [(fn.name, fn) for fn in module.functions]
        for name, node in nodes:
            other = next((m.file for m in self.modules.values() if name in self.own_names(m)), None)
            if name in module.names and other is None:
                self.diag.error(code="SC0203", message=f"`{name}` is defined more than once", node=node)
            elif other is not None:
                self.diag.error(code="SC0203", message=f"`{name}` is already defined in {other}", node=node,
                                hint="names must be unique in the whole program")
            elif name in module.imports:
                self.diag.error(code="SC0203", message=f"`{name}` shadows an imported name", node=node)
            module.names.add(name)

    @staticmethod
    def own_names(module: Module) -> set[str]:
        names = {cls.name for cls in module.classes} | {fn.name for fn in module.functions}
        return names | {defined_name(c) for c in module.constants}

    def import_from(self, stmt: ast.ImportFrom) -> None:
        module_name = stmt.module or ""
        if module_name in STANDARD_NAMES and stmt.level == 0:
            known = STANDARD_NAMES[module_name]
            for alias in stmt.names:
                if alias.name in known:
                    self.module.imports[alias.asname or alias.name] = alias.name
                elif module_name == "suncoil" and alias.name == "*":
                    self.diag.error(code="SC0202", message="`from suncoil import *` is not allowed", node=stmt,
                                    hint="import the names you use explicitly")
                else:
                    self.diag.error(code="SC0201",
                                    message=f"`{module_name}` has no `{alias.name}`" if module_name == "suncoil"
                                    else f"`{alias.name}` from `{module_name}` is not supported", node=alias,
                                    hint=suggest(name=alias.name, known=known))
            return
        file = self.path.parent / f"{module_name}.py"
        if stmt.level > 1 or "." in module_name or module_name == "__future__" or not file.is_file():
            if module_name == "__future__":
                return
            self.diag.error(code="SC0202", message=f"cannot import from `{'.' * stmt.level}{module_name}`", node=stmt,
                            hint="programs can import from `suncoil`, and from other files in the same folder")
            return
        if file.name not in self.modules and file.name not in self.sources:
            self.load(source=read_source(file), file=file.name)
        source_module = self.modules.get(file.name)
        for alias in stmt.names:
            if alias.asname is not None and alias.asname != alias.name:
                self.diag.error(code="SC0202", message=f"`{alias.name}` cannot be renamed", node=alias,
                                hint="only names from `suncoil` can be imported with `as`")
            elif source_module is not None and alias.name not in source_module.names:
                self.diag.error(code="SC0201", message=f"`{module_name}` has no `{alias.name}`", node=alias,
                                hint=suggest(name=alias.name, known=source_module.names))
            else:
                self.module.names.add(alias.name)

    def resolve(self, node: ast.expr) -> str | None:
        """The library name a Name node refers to, if any."""
        if isinstance(node, ast.Name):
            return self.module.imports.get(node.id)
        return None

    def visible(self, name: str) -> bool:
        """True if the program defines ``name`` and this file can use it."""
        return name in self.module.names

    def is_global(self, name: str) -> bool:
        return name in self.module.names or name in self.module.imports

    # ---- decorators ----

    def module_of(self, node: ast.AST) -> Module:
        """The file of ``node``. Classes can inherit code from other files."""
        return self.modules[Span.of(node).file]

    def is_exception(self, name: str, seen: frozenset[str] = frozenset()) -> bool:
        """True for an exception of Python, or a class based on one."""
        if name in seen:
            return False
        if name in self.class_nodes and self.visible(name):
            bases = self.class_nodes[name][0].bases
            return any(isinstance(b, ast.Name) and self.is_exception(name=b.id, seen=seen | {name}) for b in bases)
        found = getattr(builtins, name, None)
        return isinstance(found, type) and issubclass(found, Exception) and not self.is_global(name)

    def exception_class(self, cls: ast.ClassDef) -> None:
        """``class TooPoor(Exception)``, with a docstring as its message."""
        for i, stmt in enumerate(cls.body):
            is_ellipsis = isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis
            if not (i == 0 and is_docstring(stmt)) and not isinstance(stmt, ast.Pass) and not is_ellipsis:
                self.diag.error(code="SC0404", message=f"{describe(stmt)} is not allowed in an exception class",
                                node=stmt,
                                hint="it can have a docstring, which is the message of `raise` without one")
        self.exceptions[cls.name] = " ".join((ast.get_docstring(cls) or cls.name).split())

    def flat_class(self, name: str) -> ast.ClassDef:
        """The class with everything it inherits; see ``classes.py``."""
        cls, module = self.class_nodes[name]
        found = self.flat_classes.get(name)
        if found is not None:
            return found
        self.flat_classes[name] = None
        flat = cls
        kind = self.kinds[name]
        if kind in ("account", "event", "struct"):
            flat = with_full_names(cls)
            with self.inside(module):
                base = self.base_of(cls=cls, kind=kind) if cls.bases or cls.keywords else None
            if base is not None:
                flat = inherited(cls=flat, base=self.flat_class(base))
        self.flat_classes[name] = flat
        return flat

    def inherits(self, name: str, base: str) -> bool:
        """True if ``base`` is a base class of ``name``, directly or not."""
        bases = self.class_nodes[name][0].bases if name in self.class_nodes else []
        return any(isinstance(b, ast.Name) and (b.id == base or self.inherits(name=b.id, base=base)) for b in bases)

    def base_of(self, cls: ast.ClassDef, kind: str) -> str | None:
        """The class that ``cls`` inherits from. None after an error."""
        base = cls.bases[0] if len(cls.bases) == 1 and not cls.keywords else None
        if base is None:
            self.diag.error(code="SC0101", message=f"`{cls.name}` can inherit from one class",
                            node=cls.bases[0] if cls.bases else cls,
                            hint="put the values of the others into fields")
            return None
        name = base.id if isinstance(base, ast.Name) and self.visible(base.id) else ""
        if name not in self.kinds:
            self.diag.error(code="SC0101", message=f"{kind} classes can only inherit from classes of the program",
                            node=base)
            return None
        if self.kinds[name] is None:
            return None  # reported already
        if self.kinds[name] not in (kind, "struct"):
            self.diag.error(code="SC0101",
                            message=f"{'an' if kind[0] in 'ae' else 'a'} @{kind} class cannot inherit from `{name}`",
                            node=base,
                            hint=f"the base must be a @struct{f' or @{kind}' if kind != 'struct' else ''} class")
            return None
        other = self.class_nodes[name][0]
        is_later = Span.of(other).file == Span.of(cls).file and other.lineno >= cls.lineno
        if is_later or (name in self.flat_classes and self.flat_classes[name] is None):
            self.diag.error(code="SC0201", message=f"`{name}` is defined after `{cls.name}`", node=base,
                            hint="put the base class first")
            return None
        return name

    def class_kind(self, cls: ast.ClassDef) -> str | None:
        if any(self.resolve(b) == "Enum" for b in cls.bases):
            if cls.decorator_list:
                self.diag.error(code="SC0402", message="an Enum class takes no decorator", node=cls.decorator_list[0])
            return "enum"
        names = [self.resolve(d) for d in cls.decorator_list]
        if len(names) == 1 and names[0] in ("account", "event", "struct"):
            return names[0]
        if not names and self.is_exception(cls.name):
            self.exception_class(cls)
            return "exception"
        if not names:
            self.broken_types.add(cls.name)
            hint = "use @account for data stored in an account, @struct for a group of values, " \
                   "or @event for something the program logs"
            self.diag.error(code="SC0402", message=f"class `{cls.name}` has no Suncoil decorator", node=cls, hint=hint)
        else:
            self.decorator_error(cls)
        return None

    def function_kind(self, fn: ast.FunctionDef) -> str:
        if not fn.decorator_list:
            return "function"
        decorator = fn.decorator_list[0]
        name = self.resolve(decorator.func if isinstance(decorator, ast.Call) else decorator)
        if len(fn.decorator_list) == 1 and name == "instruction":
            return "instruction"
        if len(fn.decorator_list) == 1 and name == "contextmanager":
            return "context manager"
        if len(fn.decorator_list) == 1 and name == "rust" and isinstance(decorator, ast.Call):
            return "function"
        self.decorator_error(fn)
        return "function"

    def decorator_error(self, node: ast.ClassDef | ast.FunctionDef) -> None:
        decorator = node.decorator_list[0]
        name = decorator.id if isinstance(decorator, ast.Name) else ""
        hint = f"add `from suncoil import {name}`" if name in DECORATORS else (
            "supported: @account, @struct, @event for classes; @instruction, @rust(\"file.rs\") for functions")
        self.diag.error(code="SC0402", message=f"`{node.name}` must have exactly one Suncoil decorator", node=decorator,
                        hint=hint)

    # ---- classes ----

    def enum_class(self, cls: ast.ClassDef) -> None:
        variants: list[str] = []
        numbers: list[int] = []
        for i, stmt in enumerate(cls.body):
            if (i == 0 and is_docstring(stmt)) or isinstance(stmt, ast.Pass):
                continue
            if isinstance(stmt, ast.FunctionDef):
                self.pending_methods.append((cls.name, stmt, self.module))
                continue
            is_variant = (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                          and isinstance(stmt.targets[0], ast.Name))
            if not is_variant or not isinstance(stmt, ast.Assign) or not isinstance(stmt.targets[0], ast.Name):
                self.diag.error(code="SC0404", message=f"{describe(stmt)} is not allowed in an Enum class", node=stmt,
                                hint="an Enum lists its variants, e.g. `OPEN = 0`")
                continue
            name = stmt.targets[0].id
            number = self.enum_number(node=stmt.value, before=numbers)
            if number is None and isinstance(stmt.value, ast.Call) and self.resolve(stmt.value.func) == "auto":
                self.diag.error(code="SC0404",
                                message="`auto()` after a smaller number depends on the version of Python",
                                node=stmt.value,
                                hint=f"write the number, e.g. `{name} = {max(numbers) + 1}`")
                number = max(numbers) + 1
            elif number is None:
                self.diag.error(code="SC0404", message="the value of an Enum variant must be an integer",
                                node=stmt.value,
                                hint=f"write e.g. `{name} = {len(variants)}`, or `{name} = auto()`")
                number = max(numbers, default=-1) + 1
            elif number in numbers:
                self.diag.error(code="SC0404",
                                message=f"`{variants[numbers.index(number)]}` has the value {number} already",
                                node=stmt.value,
                                hint="in Python they would be two names of one variant")
            if name in variants:
                self.diag.error(code="SC0203", message=f"`{name}` is defined more than once", node=stmt)
            variants.append(name)
            numbers.append(number)
        is_counting = numbers == list(range(len(numbers)))
        enum = EnumType(name=cls.name, variants=tuple(variants), numbers=() if is_counting else tuple(numbers))
        if not 1 <= len(variants) <= (256 if is_counting else 255):
            self.diag.error(code="SC0404",
                            message=f"`{cls.name}` needs between 1 and {256 if is_counting else 255} variants",
                            node=cls)
        if not all(enum.value_type.fits(number) for number in numbers):
            self.diag.error(code="SC0306", message=f"the values of `{cls.name}` do not fit in u64 or i64", node=cls)
        methods = [method for owner, method, _ in self.pending_methods if owner == cls.name]
        self.check_method_names(methods=methods, taken={*variants, "value", "name"})
        self.enums[cls.name] = enum

    def enum_number(self, node: ast.expr, before: list[int]) -> int | None:
        """The value of a variant: a number, or ``auto()``."""
        if isinstance(node, ast.Call) and self.resolve(node.func) == "auto" and not node.args and not node.keywords:
            is_clear = not before or before[-1] == max(before)  # else versions of Python differ
            return (before[-1] if before else 0) + 1 if is_clear else None
        is_negative = isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub)
        value = node.operand if is_negative and isinstance(node, ast.UnaryOp) else node
        if not isinstance(value, ast.Constant) or type(value.value) is not int:
            return None
        return -value.value if is_negative else value.value

    def check_method_names(self, methods: Sequence[ast.FunctionDef], taken: set[str]) -> None:
        """No method may have the name of another one, or of a field."""
        for method in methods:
            if method.name in taken:
                self.diag.error(code="SC0203", message=f"`{method.name}` is defined more than once", node=method)
            taken = taken | {method.name}

    def struct_type(self, name: str) -> StructType | None:
        """The type of a @struct class, defined on first use."""
        if name in self.structs:
            return self.structs[name]
        cls, module = self.pending_structs[name]
        placeholder = StructType(name=name, fields=())
        self.structs[name] = placeholder
        with self.inside(module):
            fields = tuple((n, t) for n, t, _ in self.struct_fields(cls))
        if any(_contains(t=t, wanted=placeholder) for _, t in fields):
            self.diag.error(code="SC0404", message=f"`{name}` cannot contain itself", node=cls)
        del self.structs[name]  # keep definition order: inner structs first
        self.structs[name] = StructType(name=name, fields=fields)
        return self.structs[name]

    def plain_fields(self, cls: ast.ClassDef) -> list[tuple[str, ValueType, ast.AST]]:
        """The fields of a class that only declares fields."""
        fields, methods = self.class_fields(cls=cls, limit=MAX_VALUE_SIZE)
        for node in methods:
            self.diag.error(code="SC0101", message="an event cannot have methods", node=node,
                            hint="write a function instead")
        return fields

    def struct_fields(self, cls: ast.ClassDef) -> list[tuple[str, ValueType, ast.AST]]:
        """The fields of a @struct class. Its methods are checked later."""
        fields, methods = self.class_fields(cls=cls, limit=MAX_VALUE_SIZE, has_defaults=True)
        self.check_method_names(methods=methods, taken={name for name, _, _ in fields})
        self.pending_methods += [(cls.name, method, self.module_of(method)) for method in methods]
        return fields

    def class_fields(
        self, cls: ast.ClassDef, limit: int, has_defaults: bool = False,
    ) -> tuple[list[tuple[str, ValueType, ast.AST]], list[ast.FunctionDef]]:
        fields: list[tuple[str, ValueType, ast.AST]] = []
        seen: set[str] = set()
        methods: list[ast.FunctionDef] = []
        for i, stmt in enumerate(cls.body):
            if (i == 0 and is_docstring(stmt)) or isinstance(stmt, ast.Pass):
                continue
            if isinstance(stmt, ast.FunctionDef):
                methods.append(stmt)
                continue
            if is_constant(stmt):
                continue  # see ``class_constants``
            if not (isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)):
                self.diag.error(code="SC0404", message=f"{describe(stmt)} is not allowed in this class", node=stmt,
                                hint="declare fields with their type, e.g. `count: u64`")
                continue
            name = stmt.target.id
            if stmt.value is not None and not has_defaults:
                self.diag.error(code="SC0404", message=f"field `{name}` cannot have a default value", node=stmt.value,
                                hint="account fields start as zero and are set by instructions; for a constant, "
                                     f"write `{name}: ClassVar[{ast.unparse(stmt.annotation)}] = ...`")
            elif stmt.value is None and any((cls.name, other) in self.defaults for other in seen):
                self.diag.error(code="SC0404",
                                message=f"field `{name}` needs a default value, because one before it has one",
                                node=stmt)
            if name in RESERVED_FIELDS and not has_defaults:
                self.diag.error(code="SC0404", message=f"`{name}` is reserved and cannot be a field name",
                                node=stmt.target)
            elif name in seen:
                self.diag.error(code="SC0203", message=f"field `{name}` is defined more than once", node=stmt.target)
            else:
                seen.add(name)
                module = self.module_of(stmt)
                with self.inside(module):
                    t = self.stored_type(t=self.value_type(stmt.annotation), node=stmt.annotation)
                if t is not None:
                    fields.append((name, t, stmt))
                    if stmt.value is not None:
                        self.defaults[cls.name, name] = Default(node=stmt.value, type=t, module=module)
                else:
                    self.broken_fields.add((cls.name, name))
        size = sum(t.size for _, t, _ in fields)
        if size > limit:
            self.diag.error(code="SC0404", message=f"`{cls.name}` needs {size} bytes; at most {limit} are supported",
                            node=cls,
                            hint="split it into several accounts, or keep large data in an `AnyAccount` "
                                 "and use read(...) and write(...)")
        return fields, methods

    def account_class(self, cls: ast.ClassDef) -> tuple[ir.AccountDef, list[ast.FunctionDef]]:
        """The account type, and its methods except ``seeds``."""
        has_bump = any(isinstance(s, ast.FunctionDef) and s.name == "seeds" for s in cls.body)
        plain, methods = self.class_fields(cls=cls, limit=MAX_ACCOUNT_SIZE - ir.DISCRIMINATOR_SIZE - has_bump)
        fields = [ir.Field(name=name, type=t, span=Span.of(node)) for name, t, node in plain]
        acct = ir.AccountDef(name=cls.name, fields=fields, span=Span.of(cls))
        for i, method in enumerate(methods):
            if any(m.name == method.name for m in methods[:i]) or acct.field(method.name) is not None:
                self.diag.error(code="SC0203", message=f"`{method.name}` is defined more than once", node=method)
        seeds_fn = next((m for m in methods if m.name == "seeds"), None)
        if seeds_fn is None:
            return acct, methods
        with self.inside(self.module_of(seeds_fn)):
            acct.seeds = self.seeds(cls=cls.name, fn=seeds_fn, fields=fields)
        bump = acct.field(ir.AccountDef.BUMP)
        if bump is not None:
            self.diag.error(code="SC0404", message=f"`{ir.AccountDef.BUMP}` is reserved in a PDA account class",
                            node=bump.span,
                            hint="the bump of a PDA is stored automatically in a field named `bump`")
        else:
            fields.append(ir.Field(name=ir.AccountDef.BUMP, type=U8, span=Span.of(seeds_fn), implicit=True))
        return acct, [m for m in methods if m.name != "seeds"]

    def seeds(self, cls: str, fn: ast.FunctionDef, fields: list[ir.Field]) -> list[ir.Seed]:
        """``def seeds(self) -> tuple[Seed, ...]: return (...)`` (ADR 0003)."""
        a = fn.args
        if (fn.decorator_list or [x.arg for x in a.args] != ["self"] or a.posonlyargs or a.kwonlyargs
                or a.vararg or a.kwarg):
            self.diag.error(code="SC0413",
                            message="`seeds` must be a plain method `def seeds(self) -> tuple[Seed, ...]`", node=fn)
        ret = fn.returns
        if not (isinstance(ret, ast.Subscript) and isinstance(ret.value, ast.Name) and ret.value.id == "tuple"
                and isinstance(ret.slice, ast.Tuple) and len(ret.slice.elts) == 2
                and self.resolve(ret.slice.elts[0]) == "Seed"
                and isinstance(ret.slice.elts[1], ast.Constant) and ret.slice.elts[1].value is Ellipsis):
            self.diag.error(code="SC0413", message="`seeds` must be annotated `-> tuple[Seed, ...]`", node=ret or fn,
                            hint="import `Seed` from suncoil")
        body = fn.body[1:] if fn.body and is_docstring(fn.body[0]) else fn.body
        if len(body) != 1 or not isinstance(body[0], ast.Return) or not isinstance(body[0].value, ast.Tuple):
            self.diag.error(code="SC0413", message="`seeds` must contain a single `return (...)` of a tuple",
                            node=body[0] if body else fn, hint='for example: return ("vault", self.owner)')
            return []
        elements = body[0].value.elts
        if len(elements) > ir.MAX_SEEDS:
            self.diag.error(code="SC0413", message=f"too many seeds: {len(elements)} (at most {ir.MAX_SEEDS})",
                            node=body[0].value,
                            hint="Solana allows 16 seeds per address, and the bump is one of them")
        by_name = {f.name: f for f in fields}
        seeds = [self.seed(cls=cls, e=e, fields=by_name) for e in elements]
        return [s for s in seeds if s is not None]

    def seed(self, cls: str, e: ast.expr, fields: dict[str, ir.Field]) -> ir.Seed | None:
        span = Span.of(e)
        if isinstance(e, ast.Attribute) and isinstance(e.value, ast.Name) and e.value.id == "self":
            f = fields.get(e.attr)
            constant = placed(new=ast.Attribute(value=ast.Name(id=cls, ctx=ast.Load()), attr=e.attr, ctx=ast.Load()),
                              like=e)
            if f is None and self.class_constant(constant) is not None:
                return self.seed(cls=cls, e=constant, fields=fields)
            if f is None and (cls, e.attr) in self.broken_fields:
                return None
            if f is None:
                names = ", ".join(fields) or "none"
                self.diag.error(code="SC0303", message=f"`{cls}` has no field `{e.attr}`", node=e,
                                hint=f"fields: {names}")
                return None
            size = ir.seed_size(f.type)
            if size is None:
                self.diag.error(code="SC0413", message=f"a {f.type} cannot be a seed", node=e)
                return None
            if size > ir.MAX_SEED_LEN:
                self.diag.error(code="SC0413",
                                message=f"a seed can be at most {ir.MAX_SEED_LEN} bytes; this one is up to {size}",
                                node=e)
                return None
            return ir.SeedField(field=f, span=span)
        checker = BodyChecker(fe=self, accounts=[], args=[])
        value = checker.constant_seed(e)
        return ir.SeedBytes(value=value, span=span) if value is not None else None

    # ---- constants and types ----

    def module_constants(self, module: Module) -> None:
        """Every constant and alias of a file, in the order of the source."""
        nodes: list[tuple[int, str, ast.stmt]] = [(node.lineno, "", node) for node in module.constants]
        for cls in module.classes:
            if self.kinds[cls.name] in ("account", "event", "struct"):
                members = self.flat_class(cls.name).body
                nodes += [(cls.lineno, f"{cls.name}.", stmt) for stmt in members if is_constant(stmt)]
        for _, owner, node in sorted(nodes, key=lambda entry: entry[0]):
            with self.inside(self.module_of(node)):
                if not owner and self.is_alias(node):
                    self.alias(node)
                else:
                    self.constant(owner=owner, node=node)

    def constant(self, owner: str, node: ast.stmt) -> None:
        """``FEE: u64 = 5``, or ``FEE = 5``, which fits any type of integer.
        ``owner`` is ``Class.`` for one in a class."""
        assert isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None
        name = f"{owner}{member_name(node)}"
        checker = BodyChecker(fe=self, accounts=[], args=[])
        value: Typed | None = None
        if isinstance(node, ast.Assign):
            value = checker.expr(node.value)
        else:
            annotation = node.annotation
            if owner and isinstance(annotation, ast.Subscript):
                if self.resolve(annotation.value) != "ClassVar":
                    self.diag.error(code="SC0201", message="`ClassVar` is not imported", node=annotation,
                                    hint="add `from typing import ClassVar`")
                annotation = annotation.slice
            t = self.value_type(annotation)
            value = checker.expect(node=node.value, t=t) if t is not None else None
        if value is None or not self.store_constant(name=name, value=value, node=node.value):
            self.broken_constants.add(name)

    def class_constant(self, node: ast.Attribute) -> Typed | None:
        """``Vault.LIMIT``, if there is such a constant."""
        name = f"{node.value.id}.{node.attr}" if isinstance(node.value, ast.Name) else ""
        return self.constant_value(name=name, span=Span.of(node))

    def constant_value(self, name: str, span: Span) -> Typed | None:
        """The constant ``NAME`` or ``Class.NAME``, used at ``span``."""
        if name in self.constant_lists:
            return ir.ConstantList(name=name, type=self.constant_lists[name].type, span=span)
        return replace(self.constants[name], span=span) if name in self.constants else None

    def store_constant(self, name: str, value: Typed, node: ast.expr) -> bool:
        """False, with an error, if the value is not constant."""
        if isinstance(value, Literal):
            self.constants[name] = value
            return True
        constant_kinds = (ir.IntConst, ir.BoolConst, ir.AddressConst, ir.EnumConst, ir.TextConst, ir.BytesConst)
        if isinstance(value, (ir.ListNew, ir.CollectionNew, ir.StructNew, ir.ConstantList)):
            return self.constant_list(name=name, value=value, node=node)
        is_optional = isinstance(value, ir.NoneConst) or (isinstance(value, ir.Some) and isinstance(value.value, constant_kinds))
        if not isinstance(value, constant_kinds) and not is_optional:
            self.diag.error(code="SC0404", message=f"`{name}` must be a constant value", node=node,
                            hint="numbers, True/False, text, bytes, Address(\"...\"), Enum variants, None, lists, "
                                 "structs, and arithmetic on them")
            return False
        self.constants[name] = value
        return True

    def constant_list(self, name: str, value: ir.Expr, node: ast.expr) -> bool:
        if isinstance(value.type, ListType):
            self.diag.error(code="SC0404", message=f"`{name}` needs `Exactly(...)` instead of `Max(...)`", node=node,
                            hint="the size of a constant list never changes")
            return False
        errors = len(self.diag.items)
        plain = self.without_names(value)
        if plain is None and len(self.diag.items) > errors:
            return False
        if plain is None:
            self.diag.error(code="SC0404", message=f"`{name}` must be a constant value", node=node,
                            hint="a constant list can have numbers, True/False, text, bytes, addresses, Enum variants, "
                                 "None, and structs and lists of them")
            return False
        self.constant_lists[name] = plain
        return True

    def without_names(self, value: ir.Expr) -> ir.Expr | None:
        """The value with the content of other constant lists instead of their
        names. None if it is not constant."""
        if isinstance(value, ir.ConstantList):
            return self.constant_lists[value.name]
        parts = value.items if isinstance(value, ir.ListNew) else value.values if isinstance(value, ir.StructNew) else \
            [*value.keys, *value.values] if isinstance(value, ir.CollectionNew) else []
        checked = [self.without_names(part) for part in parts]
        found = [part for part in checked if part is not None]
        if len(found) < len(checked):
            return None
        if isinstance(value, ir.ListNew) and isinstance(value.type, ArrayType):
            return replace(value, items=found)
        if isinstance(value, ir.CollectionNew):
            keys, values = found[:len(value.keys)], found[len(value.keys):]
            return replace(value, keys=keys, values=values) if self.are_different(keys) else None
        if isinstance(value, ir.StructNew):
            return replace(value, values=found)
        if isinstance(value, ir.Some):
            inner = self.without_names(value.value)
            return replace(value, value=inner) if inner is not None else None
        simple = (ir.IntConst, ir.BoolConst, ir.AddressConst, ir.EnumConst, ir.TextConst, ir.BytesConst, ir.NoneConst)
        return value if isinstance(value, simple) else None

    def are_different(self, keys: list[ir.Expr]) -> bool:
        """False, with an error, if a constant dict or set has a key twice."""
        shown = [replace(key, span=Span(line=1, col=0, end_line=1, end_col=1)) for key in keys]
        twice = next((key for i, key in enumerate(keys) if shown[i] in shown[:i]), None)
        if twice is not None:
            self.diag.error(code="SC0404", message="this key is there twice", node=twice.span,
                            hint="remove one of them")
        return twice is None

    def value_type(self, node: ast.expr) -> ValueType | None:
        """A type usable for fields, arguments and locals."""
        alias = self.alias_of(node)
        if alias is not None:
            with self.inside(alias[1]):
                return self.value_type(alias[0])
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            if isinstance(node.right, ast.Constant) and node.right.value is None:
                if self.names_account(node.left):
                    self.diag.error(code="SC0301", message=f"`{ast.unparse(node)}` is an optional account, not a value",
                                    node=node,
                                    hint="write it as the type of a parameter of an instruction, or store an `Address | None`")
                    return None
                item = self.value_type(node.left)
                return OptionType(item) if item is not None else None
        if isinstance(node, ast.Subscript) and self.resolve(node.value) == "Annotated":
            return self.annotated_type(node)
        if isinstance(node, ast.Subscript) and self.is_tuple(node):
            return self.tuple_of(node)
        if self.resolve(node) == "Self" and self.own_class:
            return self.value_type(placed(new=ast.Name(id=self.own_class, ctx=ast.Load()), like=node))
        if isinstance(node, ast.Name):
            name = self.resolve(node)
            if node.id == "bool":
                return BOOL
            if name in INT_TYPES:
                return INT_TYPES[name]
            if name == "Address":
                return ADDRESS
            if self.visible(node.id):
                if node.id in self.enums:
                    return self.enums[node.id]
                if node.id in self.pending_structs:
                    return self.struct_type(node.id)
            if node.id == "int":
                self.diag.error(code="SC0301", message="`int` has no fixed size", node=node,
                                hint="use a sized integer type such as u64 (unsigned) or i64 (signed)")
                return None
            if node.id in ("float", "complex"):
                self.diag.error(code="SC0303", message="floating-point numbers are not supported", node=node,
                                hint="use integers, e.g. amounts in the smallest unit")
                return None
            if node.id in self.broken_types:
                return None
            if node.id in ("str", "bytes", "list", "dict", "set"):
                example = {"str": "Annotated[str, Max(32)]", "bytes": "Annotated[bytes, Max(64)]",
                           "list": "Annotated[list[u64], Max(10)]", "dict": "Annotated[dict[Address, u64], Max(10)]",
                           "set": "Annotated[set[Address], Max(10)]"}[node.id]
                self.diag.error(code="SC0301", message=f"`{node.id}` needs a maximum size", node=node,
                                hint=f"accounts have a fixed space; write e.g. `{example}`")
                return None
            if node.id in SUNCOIL_NAMES and name is None:
                self.diag.error(code="SC0201", message=f"`{node.id}` is not imported", node=node,
                                hint=f"add `from suncoil import {node.id}`")
                return None
        self.diag.error(code="SC0301", message=f"`{ast.unparse(node)}` is not a supported value type", node=node,
                        hint="supported: u8…u128, i8…i128, bool, Address, Enum and @struct classes, `T | None`, "
                             "and str, bytes, list, dict and set with a size, e.g. `Annotated[str, Max(32)]`")
        return None

    def stored_type(self, t: ValueType | None, node: ast.expr | ast.arg) -> ValueType | None:
        """``t``, or None with an error if clients could not name its parts."""
        if t is None or not _has_tuple(t):
            return t
        self.diag.error(code="SC0301", message="a tuple cannot be stored, or passed to an instruction", node=node,
                        hint="define a @struct class, so that clients see the names of the values")
        return None

    def annotated_type(self, node: ast.Subscript) -> ValueType | None:
        """``Annotated[str | bytes | list[T] | dict[K, V] | set[T], Max(n)]``,
        or ``Exactly(n)`` for bytes and lists."""
        parts = node.slice.elts if isinstance(node.slice, ast.Tuple) else []
        limit = parts[1] if len(parts) == 2 else None
        kind = self.resolve(limit.func) if isinstance(limit, ast.Call) else None
        written = limit.func.id if isinstance(limit, ast.Call) and isinstance(limit.func, ast.Name) else ""
        if limit is not None and kind is None and written in ("Max", "Exactly"):
            self.diag.error(code="SC0201", message=f"`{written}` is not imported", node=limit,
                            hint=f"add `from suncoil import {written}`")
            return None
        if not isinstance(limit, ast.Call) or kind not in ("Max", "Exactly") or len(limit.args) != 1:
            self.diag.error(code="SC0301", message="expected a type and its size", node=node,
                            hint="for example: Annotated[str, Max(32)] or Annotated[list[u64], Exactly(4)]")
            return None
        count = self.constant_int(limit.args[0])
        if count is None:
            return None
        base = parts[0]
        if isinstance(base, ast.Name) and base.id == "str":
            if kind == "Exactly":
                self.diag.error(code="SC0301", message="text has a maximum size, not an exact one", node=limit,
                                hint="use Max(...)")
                return None
            return TextType(count)
        name = base.value.id if isinstance(base, ast.Subscript) and isinstance(base.value, ast.Name) else ""
        if name in ("dict", "set") and isinstance(base, ast.Subscript):
            if kind == "Exactly":
                self.diag.error(code="SC0301", message=f"a {name} has a maximum size, not an exact one", node=limit,
                                hint="use Max(...)")
                return None
            return self.collection_type(node=base, name=name, count=count)
        item: ValueType | None = None
        if isinstance(base, ast.Name) and base.id == "bytes":
            item = U8
        elif isinstance(base, ast.Subscript) and isinstance(base.value, ast.Name) and base.value.id == "list":
            item = self.value_type(base.slice)
            if item is None:
                return None
        if item is None:
            self.diag.error(code="SC0301", message=f"`{ast.unparse(base)}` cannot have a size", node=base,
                            hint="only str, bytes, list[...], dict[...] and set[...] take Max(...)")
            return None
        is_bytes = isinstance(base, ast.Name)
        return (ListType(item=item, max=count, is_bytes=is_bytes) if kind == "Max"
                else ArrayType(item=item, count=count, is_bytes=is_bytes))

    def collection_type(self, node: ast.Subscript, name: str, count: int) -> ValueType | None:
        """``dict[K, V]`` or ``set[T]`` with room for ``count`` keys"""
        parts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        if len(parts) != (2 if name == "dict" else 1):
            self.diag.error(code="SC0301", message=f"`{ast.unparse(node)}` needs "
                            + ("a type of keys and one of values" if name == "dict" else "one type"), node=node,
                            hint="for example: dict[Address, u64]" if name == "dict" else "for example: set[Address]")
            return None
        types = [self.value_type(part) for part in parts]
        key = types[0]
        if key is None or any(t is None for t in types):
            return None
        if not is_hashable(key):
            self.diag.error(code="SC0301",
                            message=f"{key} cannot be {'a key of a dict' if name == 'dict' else 'in a set'}",
                            node=parts[0],
                            hint="Python needs a value that never changes: a number, text, bytes, an Address, an Enum")
            return None
        if name == "set":
            return SetType(item=key, max=count)
        assert types[1] is not None
        return DictType(key=key, value=types[1], max=count)

    def constant_int(self, node: ast.expr) -> int | None:
        value = self.constants.get(node.id) if isinstance(node, ast.Name) and self.visible(node.id) else None
        if isinstance(node, ast.Attribute):
            value = self.class_constant(node)
        if isinstance(value, (ir.IntConst, Literal)) and value.value > 0:
            return value.value
        if isinstance(node, ast.Constant) and type(node.value) is int and node.value > 0:
            return node.value
        self.diag.error(code="SC0301", message="a size must be a positive number or an integer constant", node=node)
        return None

    # ---- functions ----

    def method_kind(self, fn: ast.FunctionDef) -> str:
        """``property``, ``staticmethod``, ``classmethod``, or ``method``."""
        if not fn.decorator_list:
            return "method"
        decorator = fn.decorator_list[0]
        name = decorator.id if isinstance(decorator, ast.Name) and not self.is_global(decorator.id) else ""
        if name in ("property", "staticmethod", "classmethod") and len(fn.decorator_list) == 1:
            return name
        hint = "methods can have @property, @staticmethod or @classmethod"
        if isinstance(decorator, ast.Attribute) and decorator.attr == "setter":
            hint = "write a method that changes the account, e.g. `def set_limit(self, limit: u64) -> None`"
        self.diag.error(code="SC0402", message=f"a method cannot have the decorator `@{ast.unparse(decorator)}`",
                        node=decorator, hint=hint)
        return "method"

    def is_only_for_values(self, fn: ast.FunctionDef) -> bool:
        """True for an inherited class method that makes a new object:
        accounts come from instructions, with ``Init``."""
        return is_inherited(fn) and self.method_kind(fn) == "classmethod" and makes_objects(fn)

    def signature(
        self, fn: ast.FunctionDef, owner: ir.AccountDef | StructType | EnumType | None, room: int | None = None,
        outer: str = "",
    ) -> FunctionInfo:
        """A helper function or method; its body is checked later. ``room``:
        how many values its ``*args`` can have, in one of its versions.
        ``outer``: the function around it."""
        source, vararg = (fn, owner), fn.args.vararg
        if vararg is not None:
            fn = without_star(fn)
        self_: ir.AccountParam | None = None
        kind = self.method_kind(fn) if owner is not None else "function"
        is_static = kind in ("staticmethod", "classmethod")
        if owner is not None and kind == "classmethod":
            if not fn.args.args:
                self.diag.error(code="SC0405", message="the first parameter of a class method is `cls`", node=fn)
            else:
                fn = class_method(fn=fn, cls=owner.name)
        if owner is not None:
            # The class may be one of another file, which inherits the method.
            self.own_class = owner.name
            self.module = replace(self.module, names=self.module.names | {owner.name})
        arguments = self.plain_arguments(fn=fn, has_defaults=True)
        if owner is not None and not is_static:
            if not arguments or arguments[0].arg != "self":
                self.diag.error(code="SC0405", message="the first parameter of a method is `self`", node=fn,
                                hint="or write `@staticmethod` above it")
            if kind == "property" and len(arguments) > 1:
                self.diag.error(code="SC0405", message="a property has no parameters besides `self`", node=arguments[1])
            if kind == "property" and _returns_nothing(fn):
                self.diag.error(code="SC0406", message="a property must return a value", node=fn)
            if not isinstance(owner, ir.AccountDef) and fn.name.startswith("__"):
                self.diag.error(code="SC0405", message=f"`{fn.name}` is a special method, which programs cannot define",
                                node=fn,
                                hint="use another name, and call the method")
            arguments = arguments[1:]
        params: list[ir.AccountParam | ir.DataParam] = []
        if isinstance(owner, (StructType, EnumType)) and not is_static:
            params.append(ir.DataParam(name="self", type=owner, span=Span.of(fn)))
        elif isinstance(owner, ir.AccountDef) and not is_static:
            self_ = ir.AccountParam(name="self", kind=ir.AccountKind.PROGRAM_ACCOUNT, account=owner, span=Span.of(fn),
                                    is_self=True)
        keyword_only = frozenset(arg.arg for arg in fn.args.kwonlyargs)
        if vararg is not None and room is not None:
            t = self.value_type(vararg.annotation) if vararg.annotation is not None else None
            if vararg.annotation is None:
                self.diag.error(code="SC0301", message=f"parameter `{vararg.arg}` needs a type annotation", node=vararg)
            rest = ([ir.DataParam(name=vararg.arg, type=ListType(item=t, max=room), span=Span.of(vararg),
                                  is_fixed=True)] if t is not None else [])
        for arg in arguments:
            if vararg is not None and room is not None and arg.arg in keyword_only:
                params, rest = [*params, *rest], []
            p = self.param(arg)
            if isinstance(p, ir.RestParam) or (isinstance(p, ir.AccountParam) and p.init):
                self.diag.error(code="SC0405", message="only instructions can take new accounts or a list of accounts",
                                node=arg)
            elif isinstance(p, ir.AccountParam) and p.optional:
                self.diag.error(code="SC0405", message="only instructions can take an optional account", node=arg,
                                hint="check for None before the call, and pass an account that is there")
            elif p is not None:
                params.append(p)
        if vararg is not None and room is not None:
            params += rest
        returns = self.function_return_type(fn)
        function = ir.Function(name=fn.name, params=params, returns=returns, body=[], span=Span.of(fn), self_=self_,
                               owner=owner.name if owner is not None and self_ is None else None)
        function.number = room or 0
        if outer:
            self.nested_count += 1
            function.outer, function.number = outer, self.nested_count
        self.parameter_defaults(function=function, fn=fn)
        info = FunctionInfo(function=function, node=fn, module=self.module, is_property=kind == "property",
                            is_static=is_static)
        info.keyword_only, info.source = keyword_only, source
        info.variadic = vararg.arg if vararg is not None else ""
        if owner is None and fn.decorator_list:
            self.native_function(info=info, decorator=fn.decorator_list[0])
        self.own_class = ""
        return info

    def version(self, info: FunctionInfo, room: int) -> FunctionInfo:
        """The function with ``*args`` for up to ``room`` of them."""
        room = max(room, 1)
        if room not in info.versions:
            assert info.source is not None
            fn, owner = info.source
            with self.inside(info.module):
                new = self.signature(fn=fn, owner=owner, room=room, outer=info.function.outer)
            new.captured, new.functions = info.captured, info.functions
            new.function.params += [p for p in info.function.params if p.name in info.captured]
            info.versions[room] = new
            if isinstance(owner, ir.AccountDef) and not info.is_static:
                owner.methods.append(new.function)
        return info.versions[room]

    def check_all(self, info: FunctionInfo) -> None:
        """Check a function, or its versions, also if nobody calls it."""
        if not info.variadic:
            self.check_function(info)
            return
        for version in list(info.versions.values()) or [self.version(info=info, room=1)]:
            self.check_function(version)

    def native_function(self, info: FunctionInfo, decorator: ast.expr) -> None:
        """``@rust("file.rs")``: the function of the same name in a Rust file."""
        info.state = "done"
        path = decorator.args[0] if isinstance(decorator, ast.Call) and len(decorator.args) == 1 else None
        if not (isinstance(path, ast.Constant) and isinstance(path.value, str)):
            self.diag.error(code="SC0402", message="@rust takes the name of a Rust file", node=decorator,
                            hint='for example: @rust("math.rs")')
            return
        file = self.path.parent / path.value
        if file.suffix != ".rs" or not file.stem.isidentifier() or not file.is_file():
            self.diag.error(code="SC0402", message=f"there is no Rust file `{path.value}` next to the program",
                            node=path)
            return
        for p in info.function.params:
            if isinstance(p, ir.AccountParam):
                self.diag.error(code="SC0405", message="Rust functions take values, not accounts", node=p.span)
        self.native[file.stem] = read_source(file)
        info.function.native = file.stem

    def check_function(self, info: FunctionInfo) -> None:
        """Check a body once, before the first function that calls it, so its
        effects are known to the callers."""
        if info.state != "new":
            return
        info.state = "checking"
        function = info.function
        errors_before = len(self.diag.items)
        with self.inside(info.module):
            accounts = [p for p in function.params if isinstance(p, ir.AccountParam)]
            values = [p for p in function.params if isinstance(p, ir.DataParam)]
            if function.self_ is not None:
                accounts.append(function.self_)
            checker = BodyChecker(fe=self, accounts=accounts, args=values, returns=function.returns,
                                  title=function.title)
            checker.know_functions(info.functions)
            checker.broken = _missing_parameters(node=info.node, found=[*accounts, *values])
            checker.has_broken_return_type = self.has_broken_return_type(info)
            function.body = checker.whole_body(info.node)
        function.programs = sorted(checker.programs, key=lambda kind: kind.value)
        info.calls_programs = checker.calls_programs
        info.withdraws = checker.withdraws
        info.replaces = checker.replaces
        info.changes = checker.changes
        info.value_reads = checker.value_reads
        info.reads_bump = checker.reads_bump
        info.uses_state = checker.uses_self_state
        function.uses_self_account = checker.uses_self_account
        info.links = checker.all_links
        function.returns_fresh = checker.returns_fresh
        function.returned = checker.returned
        if info.is_property and function.has_effect:
            self.diag.error(code="SC0405", message=f"the property `{function.name}` changes something", node=info.node,
                            hint="write a method, so that callers see that something happens: remove `@property`")
        if is_inherited(info.node):
            known = {(error.code, error.span) for error in self.diag.items[:errors_before]}
            new = self.diag.items[errors_before:]
            self.diag.items[errors_before:] = [error for error in new if (error.code, error.span) not in known]
        self.kept += self.diag.items[errors_before:]
        info.state = "done"

    def parameter_defaults(self, function: ir.Function, fn: ast.FunctionDef) -> None:
        positional = [*fn.args.posonlyargs, *fn.args.args]
        with_default = positional[len(positional) - len(fn.args.defaults):]
        pairs = [*zip(with_default, fn.args.defaults)]
        pairs += [(arg, node) for arg, node in zip(fn.args.kwonlyargs, fn.args.kw_defaults) if node is not None]
        for arg, node in pairs:
            param = next((p for p in function.params if p.name == arg.arg), None)
            if isinstance(param, ir.DataParam):
                self.defaults[function.key, arg.arg] = Default(node=node, type=param.type, module=self.module)
            elif param is not None:
                self.diag.error(code="SC0405", message="an account cannot have a default value", node=node)

    def default_value(self, owner: str, name: str) -> ir.Expr | None:
        """The default value of a parameter or field. None after an error."""
        default = self.defaults[owner, name]
        if default.is_checked:
            return default.value
        default.is_checked = True
        with self.inside(default.module):
            value = BodyChecker(fe=self, accounts=[], args=[]).expect(node=default.node, t=default.type)
        constant = self.without_names(value) if value is not None else None
        if value is not None and (constant is None or is_mutable(default.type)):
            self.diag.error(code="SC0404", message=f"the default value of `{name}` must be a constant",
                            node=default.node,
                            hint="Python shares a list or struct between all calls; give it where the function is called"
                            if is_mutable(default.type) else "numbers, True/False, text, bytes, Enum variants or None")
            return None
        default.value = constant
        return constant

    @staticmethod
    def has_broken_return_type(info: FunctionInfo) -> bool:
        """True after an error in ``-> ...``, which is reported there."""
        is_allowed = _returns_nothing(info.node) and not info.is_property
        return info.function.returns is None and not is_allowed

    def function_return_type(self, fn: ast.FunctionDef) -> ValueType | None:
        """Functions can also return ``tuple[A, B]``."""
        node = fn.returns
        is_empty = node is None or (isinstance(node, ast.Constant) and node.value is None)
        return self.return_type(fn) if node is None or is_empty else self.value_type(node)

    @staticmethod
    def is_tuple(node: ast.expr) -> bool:
        return isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "tuple"

    def tuple_of(self, node: ast.Subscript) -> ValueType | None:
        """The type ``tuple[A, B]``"""
        parts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        if any(isinstance(part, ast.Constant) and part.value is Ellipsis for part in parts):
            self.diag.error(code="SC0301", message="the size of a tuple must be known", node=node,
                            hint="write the type of each value, or use a list: `Annotated[list[u64], Max(10)]`")
            return None
        items = [self.value_type(part) for part in parts]
        types = tuple(t for t in items if t is not None)
        return self.tuple_type(types) if len(types) == len(items) else None

    def tuple_type(self, types: tuple[ValueType, ...]) -> TupleType:
        if types not in self.tuples:
            number = len(self.tuples) + 1
            while f"Tuple_{number}" in self.structs or any(f"Tuple_{number}" in m.names for m in self.modules.values()):
                number += len(self.tuples) + 1
            self.tuples[types] = TupleType(name=f"Tuple_{number}",
                                           fields=tuple((f"item_{i}", t) for i, t in enumerate(types)))
        return self.tuples[types]

    def return_type(self, fn: ast.FunctionDef) -> ValueType | None:
        if fn.returns is None:
            self.diag.error(code="SC0406",
                            message="the function must be annotated `-> None` or with the type it returns", node=fn,
                            hint="for example: def run(owner: Signer) -> None:")
            return None
        if _returns_nothing(fn):
            return None
        if isinstance(fn.returns, ast.Subscript) and isinstance(fn.returns.value, ast.Name) and fn.returns.value.id == "tuple":
            self.diag.error(code="SC0301", message="an instruction cannot return a tuple", node=fn.returns,
                            hint="define a @struct class, so that clients see the names of the values")
            return None
        return self.stored_type(t=self.value_type(fn.returns), node=fn.returns)

    def plain_arguments(self, fn: ast.FunctionDef, has_defaults: bool = False) -> list[ast.arg]:
        """Its parameters. ``has_defaults``: it is no instruction."""
        a = fn.args
        extra = [*([a.vararg] if a.vararg else []), *([a.kwarg] if a.kwarg else [])]
        for arg in extra:
            self.diag.error(code="SC0405", message="only plain parameters are supported", node=arg,
                            hint="write each parameter with its type; for many values, take a list")
        for d in [*a.defaults, *(d for d in a.kw_defaults if d is not None)] if not has_defaults else []:
            self.diag.error(code="SC0405", message="parameters of an instruction cannot have default values", node=d,
                            hint="clients always send all arguments; take `T | None` for one that may be missing")
        return [*a.posonlyargs, *a.args, *a.kwonlyargs]

    # ---- instructions ----

    def instruction(self, fn: ast.FunctionDef) -> ir.Instruction:
        accounts: list[ir.AccountParam] = []
        args: list[ir.DataParam] = []
        rest: ir.RestParam | None = None
        for arg in self.plain_arguments(fn):
            p = self.param(arg)
            if isinstance(p, ir.AccountParam):
                accounts.append(p)
            elif isinstance(p, ir.DataParam):
                if self.stored_type(t=p.type, node=arg) is not None:
                    args.append(p)
            elif isinstance(p, ir.RestParam):
                if rest is not None:
                    self.diag.error(code="SC0405", message="an instruction can take only one list of accounts",
                                    node=arg)
                rest = p
        inits = [p for p in accounts if p.init]
        if inits:
            self.check_payer(accounts=accounts, inits=inits)
        self.check_sizes(fn=fn, accounts=accounts, args=args, rest=rest)
        returns = self.return_type(fn)
        if returns is not None and returns.size > MAX_RETURN_SIZE:
            self.diag.error(code="SC0404", message=f"the value `{fn.name}` returns can need {returns.size} bytes; "
                                                   f"at most {MAX_RETURN_SIZE} are supported", node=fn.returns or fn,
                            hint="use an @event or an account for more data")
        checker = BodyChecker(fe=self, accounts=accounts, args=args, returns=returns, rest=rest, is_instruction=True,
                              title=fn.name)
        checker.broken = _missing_parameters(node=fn, found=[*accounts, *args, *([rest] if rest is not None else [])])
        checker.has_broken_return_type = returns is None and not _returns_nothing(fn)
        optional = [p.name for p in accounts if p.optional]
        if optional:
            self.check_presence(optional=optional, fn=fn)
        reported, start = {d.span.line for d in self.diag.items if d.code == "SC0423"}, len(self.diag.items)
        body = checker.whole_body(fn)
        # What else is wrong in the same line follows from that.
        self.diag.items[start:] = [d for d in self.diag.items[start:] if d.span.line not in reported]
        programs = set(checker.programs)
        if inits:
            programs.add(ir.AccountKind.SYSTEM_PROGRAM)
        for kind, name in _IMPLICIT.items():
            if kind in programs:
                if any(p.name == name for p in accounts):
                    self.diag.error(code="SC0203", message=f"the parameter `{name}` is added automatically", node=fn,
                                    hint="remove it from the parameters")
                accounts.append(ir.AccountParam(name=name, kind=kind, account=None, span=Span.of(fn), implicit=True))
        creates_later = any(p.account is not None and p.account.pda for p in inits)
        settles = creates_later and checker.withdraws
        return ir.Instruction(name=fn.name, discriminator=self.discriminator(fn), accounts=accounts, args=args,
                              returns=returns, body=body, span=Span.of(fn), rest=rest,
                              doc=ast.get_docstring(fn) or "", settles=settles)

    def check_presence(self, optional: list[str], fn: ast.FunctionDef) -> None:
        """Every use of an optional account comes after a check."""
        def is_require(function: ast.expr) -> bool:
            return self.resolve(function) == "require"

        Presence(optional=optional, diag=self.diag, is_require=is_require).block(statements=fn.body, known=frozenset())

    def check_payer(self, accounts: list[ir.AccountParam], inits: list[ir.AccountParam]) -> None:
        payers = [p for p in accounts if p.payer]
        if not payers:
            self.diag.error(code="SC0407", message=f"`{inits[0].name}` is created here, but no `Payer` pays for it",
                            node=inits[0].span, hint="add a parameter such as `payer: Payer`")
        for extra in payers[1:]:
            self.diag.error(code="SC0407", message="an instruction that creates accounts has exactly one `Payer`",
                            node=extra.span, hint=f"`{payers[0].name}` already pays; declare this one as `Signer`")

    def check_sizes(self, fn: ast.FunctionDef, accounts: list[ir.AccountParam], args: list[ir.DataParam],
                    rest: ir.RestParam | None) -> None:
        classes = [p.account for p in accounts if p.account is not None]
        classes += [rest.account] if rest is not None and rest.account is not None else []
        held = sum(_held_size(c) for c in classes)
        if held > MAX_HELD_SIZE:
            self.diag.error(code="SC0404", message=f"the accounts of `{fn.name}` need {held} bytes of memory together; "
                                                   f"at most {MAX_HELD_SIZE} are supported", node=fn,
                            hint="use fewer or smaller accounts in one instruction")
        size = sum(a.type.size for a in args)
        if size > MAX_VALUE_SIZE:
            self.diag.error(code="SC0404", message=f"the arguments of `{fn.name}` can need {size} bytes together; "
                                                   f"at most {MAX_VALUE_SIZE} are supported", node=fn,
                            hint="a transaction has at most 1232 bytes; send large data in parts")

    def discriminator(self, fn: ast.FunctionDef) -> bytes:
        """The bytes that select the instruction: Anchor's, or the ones given
        in ``@instruction(discriminator=b"...")``."""
        decorator = fn.decorator_list[0]
        if isinstance(decorator, ast.Call):
            keyword = decorator.keywords[0] if len(decorator.keywords) == 1 and not decorator.args else None
            value = keyword.value if keyword is not None and keyword.arg == "discriminator" else None
            if isinstance(value, ast.Constant) and isinstance(value.value, bytes) and value.value:
                return value.value
            self.diag.error(code="SC0402", message="@instruction takes only `discriminator=b\"...\"`", node=decorator)
        return hashlib.sha256(f"global:{fn.name}".encode()).digest()[:ir.DISCRIMINATOR_SIZE]

    # ---- parameters ----

    def param(self, arg: ast.arg) -> ir.AccountParam | ir.DataParam | ir.RestParam | None:
        span = Span.of(arg)
        ann = arg.annotation
        if ann is None:
            self.diag.error(code="SC0301", message=f"parameter `{arg.arg}` needs a type annotation", node=arg)
            return None
        present = without_none_type(ann)
        if present is not None and self.names_account(present):
            return self.optional_param(arg=arg, ann=present)
        rest = self.rest_param(name=arg.arg, ann=ann, span=span)
        if rest is not None:
            return rest

        wrapper: str | None = None
        inner = ann
        if isinstance(ann, ast.Subscript) and self.resolve(ann.value) in ("Mut", "Init", "InitIfNeeded"):
            wrapper = self.resolve(ann.value)
            inner = ann.slice
        alias = self.alias_of(inner)
        if alias is None:
            return self.typed_param(arg=arg, ann=ann, wrapper=wrapper, inner=inner)
        with self.inside(alias[1]):
            return self.typed_param(arg=arg, ann=ann if wrapper is not None else alias[0], wrapper=wrapper,
                                    inner=alias[0])

    def names_account(self, node: ast.expr) -> bool:
        """True for the type of an account parameter, also behind an alias."""
        if isinstance(node, ast.Subscript):
            wrapper = self.resolve(node.value)
            if wrapper == "Annotated" and isinstance(node.slice, ast.Tuple) and node.slice.elts:
                return self.names_account(node.slice.elts[0])
            return wrapper in ("Mut", "Init", "InitIfNeeded")
        alias = self.alias_of(node)
        if alias is not None:
            with self.inside(alias[1]):
                return self.names_account(alias[0])
        is_class = isinstance(node, ast.Name) and node.id in self.accounts and self.visible(node.id)
        return is_class or self.resolve(node) in _LIBRARY_ACCOUNTS

    def optional_param(self, arg: ast.arg, ann: ast.expr) -> ir.AccountParam | None:
        """``referrer: Profile | None``"""
        p = self.param(placed(new=ast.arg(arg=arg.arg, annotation=ann), like=arg))
        if not isinstance(p, ir.AccountParam):
            return None
        if p.payer or p.kind is ir.AccountKind.TRANSACTION:
            what = "the payer" if p.payer else "`Transaction`"
            self.diag.error(code="SC0408", message=f"{what} cannot be optional", node=ann, hint="remove `| None`")
            return None
        p.optional = True
        return p

    def typed_param(
        self, arg: ast.arg, ann: ast.expr, wrapper: str | None, inner: ast.expr,
    ) -> ir.AccountParam | ir.DataParam | None:
        """A parameter of type ``inner``, in ``wrapper`` (``Mut``, ``Init``)."""
        span = Span.of(arg)
        address: bytes | None = None
        if isinstance(inner, ast.Subscript) and self.resolve(inner.value) == "Annotated":
            fixed = self.fixed_address(inner)
            if fixed is not None:
                inner, address = fixed

        library_name = self.resolve(inner)
        if library_name in _LIBRARY_ACCOUNTS:
            kind = _LIBRARY_ACCOUNTS[library_name]
            is_payer = library_name == "Payer"
            if wrapper in ("Init", "InitIfNeeded"):
                hints = {"TokenAccount": "take `Mut[AnyAccount]` and call create_token_account(...)",
                         "Mint": "take `Mut[AnyAccount]` or `Mut[Signer]` and call create_mint(...)"}
                self.diag.error(code="SC0408", message=f"`{wrapper}[{library_name}]` is not supported", node=ann,
                                hint=hints.get(library_name, "`Init` creates accounts of this program's @account types"))
                return None
            if wrapper == "Mut" and is_payer:
                self.diag.error(code="SC0408", message="`Mut[Payer]` is not supported", node=ann,
                                hint="a `Payer` is always writable")
                return None
            if kind is ir.AccountKind.TRANSACTION:
                if wrapper is not None or address is not None:
                    self.diag.error(code="SC0408", message="`Transaction` can only be read, and has one address",
                                    node=ann,
                                    hint=f"write `{arg.arg}: Transaction`")
                    return None
                address = bytes(INSTRUCTIONS_SYSVAR)
            return ir.AccountParam(name=arg.arg, kind=kind, account=None, span=span,
                                   signer=kind is ir.AccountKind.SIGNER,
                                   writable=is_payer or wrapper == "Mut", payer=is_payer, address=address)

        if isinstance(inner, ast.Name) and inner.id in self.accounts and self.visible(inner.id):
            acct = self.accounts[inner.id]
            init = wrapper in ("Init", "InitIfNeeded")
            may_exist = wrapper == "InitIfNeeded"
            if may_exist and not acct.pda:
                self.diag.error(code="SC0408",
                                message=f"`InitIfNeeded[{inner.id}]` needs an account class with `seeds()`", node=ann,
                                hint="an account without seeds is always new: use `Init[...]`")
                return None
            if init and address is not None:
                self.diag.error(code="SC0408", message="a new account cannot have a fixed address with `At(...)`",
                                node=ann,
                                hint="give the class constant `seeds()`, e.g. `return (\"config\",)`")
                return None
            # A new keypair account signs its creation; a PDA is signed for by the program.
            return ir.AccountParam(name=arg.arg, kind=ir.AccountKind.PROGRAM_ACCOUNT, account=acct, span=span,
                                   signer=init and not acct.pda,
                                   writable=wrapper is not None, init=init, may_exist=may_exist,
                                   address=address)

        if wrapper is not None:
            self.diag.error(code="SC0408", message=f"`{ast.unparse(inner)}` is not an account type", node=inner,
                            hint=f"for example: {wrapper}[Counter], where Counter is an @account class")
            return None
        t = self.value_type(ann)
        return ir.DataParam(name=arg.arg, type=t, span=span) if t is not None else None

    def rest_param(self, name: str, ann: ast.expr, span: Span) -> ir.RestParam | None:
        """``list[...]`` of accounts: any number of them."""
        if not (isinstance(ann, ast.Subscript) and isinstance(ann.value, ast.Name) and ann.value.id == "list"):
            return None
        item = _without_mut(frontend=self, node=ann.slice)
        writable = item is not ann.slice
        library_name = self.resolve(item)
        if library_name in _LISTED_ACCOUNTS:
            return ir.RestParam(name=name, writable=writable, span=span, kind=_LIBRARY_ACCOUNTS[library_name])
        if isinstance(item, ast.Name) and item.id in self.accounts and self.visible(item.id):
            return ir.RestParam(name=name, writable=writable, span=span, kind=ir.AccountKind.PROGRAM_ACCOUNT,
                                account=self.accounts[item.id])
        return None

    def fixed_address(self, node: ast.Subscript) -> tuple[ast.expr, bytes] | None:
        """``Annotated[Program, At(address)]``: only this address is accepted."""
        parts = node.slice.elts if isinstance(node.slice, ast.Tuple) else []
        limit = parts[1] if len(parts) == 2 else None
        if not isinstance(limit, ast.Call) or self.resolve(limit.func) != "At" or len(limit.args) != 1:
            return None
        value = BodyChecker(fe=self, accounts=[], args=[]).expect(node=limit.args[0], t=ADDRESS)
        if value is None:
            return parts[0], bytes(32)  # already reported
        if not isinstance(value, ir.AddressConst):
            self.diag.error(code="SC0404", message="At(...) takes a constant address", node=limit)
            return None
        return parts[0], value.value

    def error_for(self, message: str) -> ir.ErrorDef:
        if message not in self.errors:
            self.errors[message] = ir.ErrorDef(code=FIRST_USER_ERROR + len(self.errors), message=message)
        return self.errors[message]


def without_none_type(node: ast.expr) -> ast.expr | None:
    """``T`` in ``T | None`` and ``None | T``; None for other types."""
    if not isinstance(node, ast.BinOp) or not isinstance(node.op, ast.BitOr):
        return None
    sides = [side for side in (node.left, node.right) if not (isinstance(side, ast.Constant) and side.value is None)]
    return sides[0] if len(sides) == 1 else None


def defined_name(stmt: ast.AnnAssign | ast.Assign) -> str:
    """The name of a constant or of a type alias."""
    target = stmt.targets[0] if isinstance(stmt, ast.Assign) else stmt.target
    assert isinstance(target, ast.Name)
    return target.id


def read_source(path: Path) -> str:
    """The text of a source file."""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ProjectError(f"{path} is not a text file in UTF-8") from None


def _is_unicode(text: str) -> bool:
    return not any(0xD800 <= ord(c) <= 0xDFFF for c in text)


def _held_size(account: ir.AccountDef) -> int:
    """The memory for one account, at most; see ``hold`` in ``memory.rs``."""
    size, align = memory_layout(StructType(name=account.name, fields=tuple((f.name, f.type) for f in account.fields)))
    return size + max(align, 8) - 1


def _returns_nothing(fn: ast.FunctionDef) -> bool:
    """True for ``-> None``."""
    return isinstance(fn.returns, ast.Constant) and fn.returns.value is None


def _missing_parameters(
    node: ast.FunctionDef, found: Sequence[ir.AccountParam | ir.DataParam | ir.RestParam],
) -> set[str]:
    """Parameters whose declaration has an error."""
    a = node.args
    names = {arg.arg for arg in [*a.posonlyargs, *a.args, *a.kwonlyargs]} - {"self"}
    return names - {parameter.name for parameter in found}


def _without_mut(frontend: Frontend, node: ast.expr) -> ast.expr:
    if isinstance(node, ast.Subscript) and frontend.resolve(node.value) == "Mut":
        return node.slice
    return node


def _has_tuple(t: ValueType) -> bool:
    return isinstance(t, TupleType) or any(_has_tuple(part) for part in parts_of(t))


class _PlainNames(ast.NodeTransformer):
    """``math.isqrt`` as one name, which ``Module.imports`` knows."""

    def __init__(self, modules: dict[str, str]) -> None:
        self.modules = modules

    def visit_Attribute(self, node: ast.Attribute) -> ast.expr:
        written = ast.unparse(node.value) if isinstance(node.value, (ast.Name, ast.Attribute)) else ""
        known = STANDARD_NAMES.get(self.modules.get(written, ""), frozenset())
        if node.attr in known:
            return ast.copy_location(new_node=ast.Name(id=f"{written}.{node.attr}", ctx=node.ctx), old_node=node)
        self.generic_visit(node)
        return node


class _QuotedTypes(ast.NodeTransformer):
    """``other: "Role"`` is ``other: Role``. Python needs the quotes for a
    class that is not complete yet; here the order does not matter."""

    def visit_arg(self, node: ast.arg) -> ast.arg:
        node.annotation = self.unquoted(node.annotation) if node.annotation is not None else None
        return node

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AnnAssign:
        node.annotation = self.unquoted(node.annotation)
        self.generic_visit(node)
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        node.returns = self.unquoted(node.returns) if node.returns is not None else None
        self.generic_visit(node)
        return node

    def unquoted(self, node: ast.expr) -> ast.expr:
        """The type without quotes, also in its parts. A text that is no type
        stays, and gives an error later."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            try:
                inner = ast.parse(source=node.value.strip(), mode="eval").body
            except SyntaxError:
                return node
            for part in ast.walk(inner):
                ast.copy_location(new_node=part, old_node=node)
            return self.unquoted(inner)
        if isinstance(node, ast.Subscript):
            node.slice = self.unquoted(node.slice)
        elif isinstance(node, ast.Tuple):
            node.elts = [self.unquoted(item) for item in node.elts]
        elif isinstance(node, ast.BinOp):
            node.left, node.right = self.unquoted(node.left), self.unquoted(node.right)
        return node


def with_plain_names(tree: ast.Module, modules: dict[str, str]) -> ast.Module:
    """The program as if it had imported each name of ``modules``."""
    if modules:
        _PlainNames(modules).visit(tree)
    return tree


def _contains(t: ValueType, wanted: StructType) -> bool:
    return t == wanted or any(_contains(t=part, wanted=wanted) for part in parts_of(t))
