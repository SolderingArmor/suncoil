"""Classes that inherit from others, written as classes that do not.

``class Vault(Owned)`` becomes a class with the fields, constants and methods
of ``Owned`` and its own ones. The later steps see only the result."""

from __future__ import annotations

import ast
from copy import copy, deepcopy
from typing import TypeVar

from .idioms import placed


def member_name(stmt: ast.stmt) -> str | None:
    """The name that a statement in a class defines."""
    if isinstance(stmt, ast.FunctionDef):
        return stmt.name
    target = stmt.targets[0] if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 else None
    if isinstance(stmt, ast.AnnAssign):
        target = stmt.target
    return target.id if isinstance(target, ast.Name) else None


class _ClassNames(ast.NodeTransformer):
    """In the body of a class, but not inside of its methods, its constants
    have short names: ``LIMIT`` is ``Vault.LIMIT``."""

    def __init__(self, cls: str, names: set[str]) -> None:
        self.cls = cls
        self.names = names

    def visit_Name(self, node: ast.Name) -> ast.expr:
        if node.id in self.names and isinstance(node.ctx, ast.Load):
            return placed(new=ast.Attribute(value=ast.Name(id=self.cls, ctx=ast.Load()), attr=node.id, ctx=ast.Load()),
                          like=node)
        return node


class _Super(ast.NodeTransformer):
    """``super().name`` is ``self.Base_name``. Collects the names."""

    def __init__(self, base: str, methods: set[str]) -> None:
        self.base = base
        self.methods = methods
        self.names: list[str] = []

    def visit_Attribute(self, node: ast.Attribute) -> ast.expr:
        self.generic_visit(node)
        value = node.value
        is_super = isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "super"
        if not is_super or node.attr not in self.methods:
            return node
        if node.attr not in self.names:
            self.names.append(node.attr)
        return placed(new=ast.Attribute(value=placed(new=ast.Name(id="self", ctx=ast.Load()), like=node),
                                        attr=f"{self.base}_{node.attr}", ctx=node.ctx), like=node)


class _OwnClass(ast.NodeTransformer):
    """``cls`` in a class method is the class."""

    def __init__(self, parameter: str, cls: str) -> None:
        self.parameter = parameter
        self.cls = cls

    def visit_Name(self, node: ast.Name) -> ast.expr:
        return placed(new=ast.Name(id=self.cls, ctx=node.ctx), like=node) if node.id == self.parameter else node


def is_constant(stmt: ast.stmt) -> bool:
    """True for ``LIMIT = u64(5)`` and ``LIMIT: ClassVar[u64] = 5``."""
    if isinstance(stmt, ast.AnnAssign):
        annotation = stmt.annotation
        is_class_variable = isinstance(annotation, ast.Subscript) and isinstance(annotation.value, ast.Name) \
            and annotation.value.id == "ClassVar"
        return is_class_variable and stmt.value is not None and isinstance(stmt.target, ast.Name)
    return isinstance(stmt, ast.Assign) and member_name(stmt) is not None


def with_full_names(cls: ast.ClassDef) -> ast.ClassDef:
    """``cls`` with ``Vault.LIMIT`` wherever its body says ``LIMIT``."""
    known: set[str] = set()
    full_names = _ClassNames(cls=cls.name, names=known)
    body: list[ast.stmt] = []
    for stmt in cls.body:
        if isinstance(stmt, ast.FunctionDef):
            stmt = copy(stmt)
            stmt.args = full_names.visit(deepcopy(stmt.args)) if known else stmt.args
        elif known:
            stmt = full_names.visit(deepcopy(stmt))
        body.append(stmt)
        name = member_name(stmt)
        if name is not None and is_constant(stmt):
            known.add(name)
    new = copy(cls)
    new.body = body
    return new


def class_method(fn: ast.FunctionDef, cls: str) -> ast.FunctionDef:
    """A ``@classmethod`` as a function that names its class."""
    new = deepcopy(fn)
    parameter = new.args.args.pop(0).arg
    renamed = _OwnClass(parameter=parameter, cls=cls)
    new.body = [renamed.visit(stmt) for stmt in new.body]
    return new


StatementType = TypeVar("StatementType", bound=ast.stmt)


def _copied(stmt: StatementType) -> StatementType:
    """A statement for a class that inherits it."""
    new = deepcopy(stmt)
    new.suncoil_inherited = True  # type: ignore[attr-defined]
    return new


def is_inherited(stmt: ast.stmt) -> bool:
    """True for a copy, whose errors are reported for the base class."""
    return hasattr(stmt, "suncoil_inherited")


def makes_objects(fn: ast.FunctionDef) -> bool:
    """True for a class method that calls ``cls(...)`` or returns ``Self``."""
    parameter = fn.args.args[0].arg if fn.args.args else ""
    calls = [node.func for node in ast.walk(fn) if isinstance(node, ast.Call)]
    is_calling = any(isinstance(f, ast.Name) and f.id == parameter for f in calls)
    return is_calling or (isinstance(fn.returns, ast.Name) and fn.returns.id == "Self")


def inherited(cls: ast.ClassDef, base: ast.ClassDef) -> ast.ClassDef:
    """``cls`` with everything it has from ``base``. Fields keep the order
    that dataclasses give them: those of the base come first."""
    own = [deepcopy(stmt) for stmt in cls.body]
    methods = {stmt.name: stmt for stmt in base.body if isinstance(stmt, ast.FunctionDef)}
    supers = _Super(base=base.name, methods=set(methods))
    own = [supers.visit(stmt) if isinstance(stmt, ast.FunctionDef) else stmt for stmt in own]
    called: list[ast.stmt] = []
    for called_name in supers.names:
        method = _copied(methods[called_name])
        method.name = f"{base.name}_{called_name}"
        called.append(method)
    # The docstring is one only at the start, which now is the base's.
    has_docstring = bool(own) and isinstance(own[0], ast.Expr) and member_name(own[0]) is None
    docstring = [own.pop(0)] if has_docstring else []
    replaced = {name: stmt for stmt in own if (name := member_name(stmt)) is not None}
    body: list[ast.stmt] = []
    used: set[str] = set()
    for stmt in base.body:
        name = member_name(stmt)
        if name is None:
            continue  # the docstring, or `pass`
        body.append(replaced[name] if name in replaced else _copied(stmt))
        used.add(name)
    is_new = [stmt for stmt in own if member_name(stmt) not in used or replaced[member_name(stmt) or ""] is not stmt]
    new = copy(cls)
    new.body = [*docstring, *body, *is_new, *called]
    return new
