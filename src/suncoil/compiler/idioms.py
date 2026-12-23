"""Python idioms, written in simpler Python.

``sum(p.votes for p in polls)``, ``a, b = b, a``, ``match`` and the like are
rewritten here into the loops, conditions and assignments that ``body.py``
checks. So they follow the same rules, also for values that Python would share.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterable, Iterator, Sequence
from copy import deepcopy
from dataclasses import replace
from math import prod
from typing import TYPE_CHECKING, TypeVar

from . import ir
from .diagnostics import Span
from .typed import Literal, has_order, is_mutable, without_none
from .types import (
    BOOL, I64, U8, U64, ArrayType, BoolType, DictType, EnumType, IntType, ListType, OptionType, SetType, TextType, TupleType, ValueType,
)

if TYPE_CHECKING:
    from .body import BodyChecker

NodeType = TypeVar("NodeType", bound=ast.AST)
MAX_REPEATED = 1024  # items of `[0] * n`
MAX_CASES = 60  # each is one more level of `else`


class Step(ast.stmt):
    """The innermost statement of a rewritten loop. ``run`` checks it, where
    the variables of the loop are known."""

    _fields = ()

    def __init__(self, run: Callable[[], ir.Stmt | None]) -> None:
        super().__init__()
        self.run = run


class ReturnValue(ast.stmt):
    """``name = value``, where ``value`` gets the type that the function
    returns."""

    _fields = ("value",)

    def __init__(self, name: str = "", value: ast.expr | None = None) -> None:
        super().__init__()
        self.name = name
        self.value = value


class _Broken(ast.NodeTransformer):
    """Sets a variable before each ``break`` of one loop."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.count = 0

    def visit_Break(self, node: ast.Break) -> list[ast.stmt]:
        self.count += 1
        return [placed(new=ast.Assign(targets=[_store(self.name)], value=ast.Constant(value=True)), like=node), node]

    def visit_For(self, node: ast.For) -> ast.stmt:
        return self.inner_loop(node)

    def visit_While(self, node: ast.While) -> ast.stmt:
        return self.inner_loop(node)

    def inner_loop(self, node: ast.For | ast.While) -> ast.stmt:
        """A ``break`` in the body leaves the inner loop, one in its ``else``
        this one."""
        node.orelse = [new for s in node.orelse for new in _listed(self.visit(s))]
        return node


class _Renamed(ast.NodeTransformer):
    """Gives a variable another name."""

    def __init__(self, old: str, new: str) -> None:
        self.old = old
        self.new = new

    def visit_Name(self, node: ast.Name) -> ast.Name:
        if node.id == self.old:
            node.id = self.new
        return node


def _listed(found: ast.stmt | list[ast.stmt]) -> list[ast.stmt]:
    return found if isinstance(found, list) else [found]


def placed(new: NodeType, like: ast.AST) -> NodeType:
    """``new``, whose nodes that are not in the source have the place of
    ``like`` in messages."""
    file = Span.of(like).file
    for node in ast.walk(new):
        if "lineno" in node._attributes and not hasattr(node, "lineno"):
            ast.copy_location(new_node=node, old_node=like)
        if not hasattr(node, "suncoil_file"):
            node.suncoil_file = file  # type: ignore[attr-defined]
    return new


def _load(name: str) -> ast.Name:
    return ast.Name(id=name, ctx=ast.Load())


def _store(name: str) -> ast.Name:
    return ast.Name(id=name, ctx=ast.Store())


def _call(name: str, *args: ast.expr) -> ast.Call:
    return ast.Call(func=_load(name), args=list(args), keywords=[])


def names_in(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _is_name(node: ast.expr) -> bool:
    """True for ``a`` and ``a.b.c``."""
    return isinstance(node, ast.Name) or (isinstance(node, ast.Attribute) and _is_name(node.value))


def is_simple(node: ast.expr) -> bool:
    """True if evaluating ``node`` twice is the same as once."""
    return not any(isinstance(n, (ast.Call, ast.GeneratorExp, ast.ListComp, ast.NamedExpr)) for n in ast.walk(node))


class Idioms:
    """The rewriting for one body."""

    def __init__(self, checker: BodyChecker) -> None:
        self.checker = checker
        self.diag = checker.diag
        self.temporaries = 0

    def temporary(self, what: str) -> str:
        """A variable that no program can have."""
        self.temporaries += 1
        return f"{self.temporaries}_{what}"

    def is_call(self, node: ast.AST, name: str) -> bool:
        """True for a call of this built-in function of Python."""
        return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name \
            and self.checker.is_builtin(name)

    def is_constant(self, node: ast.expr) -> bool:
        """True for literals, which take the type of the place they go to."""
        return isinstance(node, ast.Constant) or isinstance(self.checker.quiet(node), Literal)

    # ---- statements --------------------------------------------------------

    def statements(self, s: ast.stmt) -> Iterator[ast.stmt]:
        """``s``, or simpler statements that do the same. The caller checks
        each one before it asks for the next."""
        match s:
            case ast.Expr(value=ast.Constant(value=v)) if v is Ellipsis:
                return
            case ast.Assign() if len(s.targets) > 1:
                yield from self.chained_assignment(s)
            case ast.Assign(targets=[ast.Tuple() | ast.List() as target]):
                yield from self.unpack(target=target, value=s.value, s=s)
            case ast.For() | ast.While() if s.orelse:
                yield from self.loop_else(s)
            case ast.For():
                yield from self.for_loop(s)
            case ast.Match():
                yield from self.match(s)
            case ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Call() as inner))) \
                    if self.checker.dicts.method(inner) == "setdefault" and len(inner.args) == 2:
                yield from self.changed_default(s=s, call=inner)
            case ast.Assign(targets=[ast.Subscript(value=ast.Call() as inner)]) \
                    | ast.AugAssign(target=ast.Subscript(value=ast.Call() as inner)) \
                    if self.checker.dicts.method(inner) == "setdefault" and len(inner.args) == 2:
                yield from self.changed_default(s=s, call=inner)
            case ast.If(test=ast.Compare() | ast.Call() as test) if self.checker.homes.changes_inside(test) \
                    and (isinstance(test, ast.Compare) or self.checker.type_of(test) == BOOL):
                name = self.temporary("test")
                yield placed(new=ast.Assign(targets=[_store(name)], value=test), like=test)
                yield placed(new=ast.If(test=_load(name), body=s.body, orelse=s.orelse), like=s)
            case ast.Return() if self.checker.homes.changes_inside(s.value) and self.checker.returns is not None:
                name = self.temporary("result")
                yield placed(new=ReturnValue(name=name, value=s.value), like=s)
                yield placed(new=ast.Return(_load(name)), like=s)
            case ast.With():
                yield from self.checker.closures.with_statement(s)
            case _:
                yield s

    def chained_assignment(self, s: ast.Assign) -> Iterator[ast.stmt]:
        """``a = b = value``"""
        value = s.value
        if not self.is_constant(value):
            name = self.temporary("value")
            yield placed(new=ast.Assign(targets=[_store(name)], value=value), like=s)
            value = _load(name)
        for target in s.targets:
            yield from self.statements(placed(new=ast.Assign(targets=[target], value=value), like=s))

    def unpack(self, target: ast.Tuple | ast.List, value: ast.expr, s: ast.stmt) -> Iterator[ast.stmt]:
        """``a, b = value``. Python computes all values before it assigns."""
        targets = target.elts
        star = next((i for i, t in enumerate(targets) if isinstance(t, ast.Starred)), None)
        if (self.is_call(node=value, name="divmod") and isinstance(value, ast.Call) and len(value.args) == 2
            and not value.keywords):
            names: list[ast.expr] = []
            for arg in value.args:
                if self.is_constant(arg):
                    names.append(arg)
                    continue
                name = self.temporary("divided")
                yield placed(new=ast.Assign(targets=[_store(name)], value=arg), like=arg)
                names.append(_load(name))
            quotient, rest = (ast.BinOp(left=names[0], op=ast.FloorDiv(), right=names[1]),
                              ast.BinOp(left=names[0], op=ast.Mod(), right=names[1]))
            value = placed(new=ast.Tuple(elts=[quotient, rest], ctx=ast.Load()), like=value)
        if isinstance(value, (ast.Tuple, ast.List)) and star is None:
            yield from self.unpack_values(targets=targets, values=value.elts, s=s)
            return
        if isinstance(value, ast.Name) and self.checker.lookup(value.id) is not None:
            name = value.id
        elif star is None and self.checker.texts.method(value) == "split" and isinstance(value, ast.Call):
            name = self.temporary("values")
            split = value
            yield placed(new=Step(lambda: self.parts_of_text(name=name, value=split, count=len(targets))), like=s)
        else:
            name = self.temporary("values")
            yield placed(new=ast.Assign(targets=[_store(name)], value=value), like=s)
        variable = self.checker.lookup(name)
        if variable is None:
            self.give_up(targets)
            return
        t = without_none(variable.type)
        assert t is not None
        if star is not None:
            yield from self.unpack_star(targets=targets, star=star, name=name, t=t, value=value, s=s)
            return
        parts: list[ast.expr]
        if isinstance(t, TupleType):
            parts = [ast.Attribute(value=_load(name), attr=field, ctx=ast.Load()) for field, _ in t.fields]
        elif isinstance(t, ArrayType):
            parts = [ast.Subscript(value=_load(name), slice=ast.Constant(i), ctx=ast.Load())
                     for i in range(min(t.count, 256))]
        elif isinstance(t, ListType):
            yield self.check_count(name=name, t=t, count=len(targets), kind=ir.CompareKind.EQ, node=value)
            parts = [ast.Subscript(value=_load(name), slice=ast.Constant(i), ctx=ast.Load())
                     for i in range(len(targets))]
        else:
            self.diag.error(code="SC0305", message=f"cannot unpack {t} into {len(targets)} names", node=s,
                            hint="tuples and lists can be unpacked")
            self.give_up(targets)
            return
        yield from self.assign_all(targets=targets, values=[placed(new=part, like=value) for part in parts], s=s)

    def parts_of_text(self, name: str, value: ast.Call, count: int) -> ir.Stmt | None:
        """``a, b = text.split(":")``: more parts than names fail anyway."""
        parts = self.checker.texts.call(node=value, name="split", count=count)
        return self.checker.new_variable(name=name, value=parts) if parts is not None else None

    def check_count(self, name: str, t: ValueType, count: int, kind: ir.CompareKind, node: ast.AST) -> ast.stmt:
        """Fails if a list has not as many items as there are names."""
        span = Span.of(node)
        text = f"this list needs {'exactly' if kind is ir.CompareKind.EQ else 'at least'} {count} items"
        variable = self.checker.lookup(name)
        items = self.checker.plain(ir.Local(name=name, type=variable.type if variable is not None else t, span=span))
        assert not isinstance(items, Literal)
        condition = ir.Compare(op=kind, left=ir.Length(value=items, span=span),
                               right=ir.IntConst(value=count, type=U64, span=span), span=span)
        return placed(new=Step(lambda: ir.Require(cond=condition, error=self.checker.fe.error_for(text), span=span)),
                      like=node)

    def unpack_star(
        self, targets: Sequence[ast.expr], star: int, name: str, t: ValueType, value: ast.expr, s: ast.stmt,
    ) -> Iterator[ast.stmt]:
        """``first, *others, last = items``"""
        starred = targets[star]
        after = len(targets) - star - 1
        assert isinstance(starred, ast.Starred)
        size = len(t.fields) if isinstance(t, TupleType) else t.count if isinstance(t, ArrayType) else None
        if size is None and not isinstance(t, ListType):
            self.diag.error(code="SC0305", message=f"cannot unpack {t} into {len(targets)} names", node=s,
                            hint="tuples and lists can be unpacked")
            self.give_up(targets)
            return
        if size is not None and size < len(targets):
            text = f"{size} values for {len(targets) - 1} names" if size < len(targets) - 1 else "nothing is left for `*`"
            self.diag.error(code="SC0306", message=text, node=s)
            self.give_up(targets)
            return
        if isinstance(t, ListType):
            yield self.check_count(name=name, t=t, count=len(targets) - 1, kind=ir.CompareKind.GE, node=value)
        for i, target in enumerate(targets):
            place = i if i < star else i - len(targets)
            if i != star:
                item = ast.Subscript(value=_load(name), slice=self.number(place), ctx=ast.Load())
                yield from self.statements(placed(new=ast.Assign(targets=[target], value=item), like=s))
            elif isinstance(t, TupleType):
                fields = t.fields[star:len(t.fields) - after]
                if len({kind for _, kind in fields}) != 1:
                    self.diag.error(code="SC0305",
                                    message=f"the values for `*{ast.unparse(starred.value)}` have different types",
                                    node=starred)
                    self.give_up(targets)
                    return
                values: list[ast.expr] = [ast.Attribute(value=_load(name), attr=field, ctx=ast.Load()) for field,
                                          _ in fields]
                store = placed(new=ast.List(elts=values, ctx=ast.Load()), like=s)
                kind, goal = ListType(item=fields[0][1], max=len(fields)), starred.value
                yield placed(new=Step(lambda: self.checker.first_or_new_value(
                    target=goal, value=store, ann=kind, span=Span.of(s))), like=s)
            else:
                rest = ast.Slice(lower=self.number(star), upper=self.number(-after) if after else None, step=None)
                yield from self.statements(placed(new=ast.Assign(
                    targets=[starred.value], value=ast.Subscript(value=_load(name), slice=rest, ctx=ast.Load())),
                                                  like=s))

    @staticmethod
    def number(value: int) -> ast.expr:
        return ast.Constant(value) if value >= 0 else ast.UnaryOp(op=ast.USub(), operand=ast.Constant(-value))

    def unpack_values(self, targets: Sequence[ast.expr], values: Sequence[ast.expr], s: ast.stmt) -> Iterator[ast.stmt]:
        """``a, b = x, y``"""
        is_direct = all(isinstance(t, ast.Name) for t in targets) and not any(
            isinstance(t, ast.Name) and t.id in names_in(value)
            for i, t in enumerate(targets) for value in values[i + 1:])
        if is_direct or len(targets) != len(values):
            yield from self.assign_all(targets=targets, values=values, s=s)
            return
        kept: list[ast.expr] = []
        for target, value in zip(targets, values):
            if self.is_constant(value):
                kept.append(value)
                continue
            name = self.temporary("value")
            yield self.assignment(name=name, value=value, target=target)
            kept.append(placed(new=_load(name), like=value))
        yield from self.assign_all(targets=targets, values=kept, s=s)

    def assignment(self, name: str, value: ast.expr, target: ast.expr) -> ast.stmt:
        """``name = value``, with the type of ``target`` if that exists: then
        ``value`` can be ``1 if a else 2``."""
        known = self.checker.quiet_value(target)
        t = known.type if known is not None else None
        store = placed(new=_store(name), like=value)
        return placed(new=Step(lambda: self.checker.first_or_new_value(
            target=store, value=value, ann=t, span=Span.of(value))), like=value)

    def assign_all(self, targets: Sequence[ast.expr], values: Sequence[ast.expr], s: ast.stmt) -> Iterator[ast.stmt]:
        if len(targets) != len(values):
            self.diag.error(code="SC0306", message=f"{len(values)} values for {len(targets)} names", node=s)
            self.give_up(targets)
            return
        for target, value in zip(targets, values):
            yield from self.statements(placed(new=ast.Assign(targets=[target], value=value), like=s))

    def give_up(self, targets: Iterable[ast.expr]) -> None:
        """Later uses of these names are no further errors."""
        for target in targets:
            self.checker.broken |= names_in(target)

    def loop_else(self, s: ast.For | ast.While) -> Iterator[ast.stmt]:
        """``else`` runs unless a ``break`` left the loop."""
        name = self.temporary("is_broken")
        marker = _Broken(name)
        loop = deepcopy(s)
        loop.orelse = []
        loop.body = [new for inner in loop.body for new in _listed(marker.visit(inner))]
        if marker.count == 0:
            yield from self.statements(loop)
            for statement in s.orelse:
                yield from self.statements(statement)
            return
        yield placed(new=ast.Assign(targets=[_store(name)], value=ast.Constant(value=False)), like=s)
        yield from self.statements(loop)
        yield placed(new=ast.If(test=ast.UnaryOp(op=ast.Not(), operand=_load(name)), body=s.orelse, orelse=[]),
                     like=s.orelse[0])

    # ---- loops ----

    def changed_default(self, s: ast.stmt, call: ast.Call) -> Iterator[ast.stmt]:
        """``items.setdefault(key, []).append(value)`` and
        ``items.setdefault(key, {})[other] = value`` change the value in the
        dict."""
        assert isinstance(call.func, ast.Attribute)
        items, (key, default) = call.func.value, call.args
        is_empty = any(self.is_call(node=default, name=name) for name in ("dict", "set", "list")) \
            and isinstance(default, ast.Call) and not default.args and not default.keywords
        simple = [items] if is_empty else [items, default]
        if isinstance(s, ast.Assign):
            # Python finds the value before it looks for the key.
            simple += [key, s.value]
            if any(ast.unparse(part) == ast.unparse(items) for part in ast.walk(s.value) if isinstance(part, ast.expr)):
                simple.append(call)
        if any(isinstance(part, (ast.Call, ast.NamedExpr)) for node in simple for part in ast.walk(node)):
            self.diag.error(code="SC0102", message="`setdefault` needs a dict, key and values without calls here",
                            node=call,
                            hint="use two statements: `if key not in items: items[key] = ...`")
            return
        t = self.checker.dicts.type_at(items)
        assert isinstance(t, DictType)
        name, key_type = self.temporary("key"), t.key

        def keep_key() -> ir.Stmt | None:
            value = self.checker.expect(node=key, t=key_type)
            return self.checker.new_variable(name=name, value=value) if value is not None else None

        yield placed(new=Step(keep_key), like=s)
        if self.checker.lookup(name) is None:
            return
        is_missing = ast.Compare(left=_load(name), ops=[ast.NotIn()], comparators=[items])
        yield placed(new=ast.If(
            test=is_missing,
            body=[ast.Assign(targets=[ast.Subscript(value=items, slice=_load(name), ctx=ast.Store())], value=default)],
            orelse=[]), like=s)
        changed = deepcopy(s)
        found = ast.Subscript(value=items, slice=_load(name), ctx=ast.Load())
        if isinstance(changed, (ast.Assign, ast.AugAssign)):
            target = changed.targets[0] if isinstance(changed, ast.Assign) else changed.target
            assert isinstance(target, ast.Subscript)
            target.value = found
        else:
            assert isinstance(changed, ast.Expr) and isinstance(changed.value, ast.Call)
            assert isinstance(changed.value.func, ast.Attribute)
            changed.value.func.value = found
        yield placed(new=changed, like=s)

    def for_loop(self, s: ast.For) -> Iterator[ast.stmt]:
        """Loops with ``zip``, a start for ``enumerate``, or several names."""
        target, source, counter = s.target, s.iter, None
        if (self.is_call(node=source, name="enumerate") and isinstance(source, ast.Call)
            and isinstance(target, ast.Tuple)
            and len(target.elts) == 2 and isinstance(target.elts[0], ast.Name)):
            start = self.start_of(source)
            if start is not None:
                if not isinstance(start, ast.Constant):
                    first = self.temporary("start")
                    yield placed(new=ast.Assign(targets=[_store(first)], value=start), like=start)
                    start = _load(first)
                raw = self.temporary("index")
                counted = ast.Assign(targets=[target.elts[0]],
                                     value=ast.BinOp(left=_load(raw), op=ast.Add(), right=start))
                plain = ast.Call(func=source.func, args=source.args[:1], keywords=[])
                loop = ast.For(target=ast.Tuple(elts=[_store(raw), target.elts[1]], ctx=ast.Store()), iter=plain,
                               body=[counted, *s.body], orelse=[])
                yield from self.for_loop(placed(new=loop, like=s))
                return
            if len(source.args) == 1 and not source.keywords:
                counter, target, source = target.elts[0], target.elts[1], source.args[0]
        if self.is_call(node=source, name="zip") and isinstance(source, ast.Call):
            yield from self.zip_loop(s=s, target=target, call=source, counter=counter)
        elif isinstance(target, (ast.Tuple, ast.List)) and not self.is_call(node=source, name="enumerate"):
            item = self.temporary("item")
            body = [ast.Assign(targets=[target], value=_load(item)), *s.body]
            name: ast.expr = _store(item)
            if counter is not None:
                name = ast.Tuple(elts=[counter, name], ctx=ast.Store())
            yield placed(new=ast.For(target=name, iter=s.iter, body=body, orelse=[]), like=s)
        else:
            yield s

    @staticmethod
    def start_of(call: ast.Call) -> ast.expr | None:
        """``start`` in ``enumerate(items, start)``, if it is not simply 0."""
        start = call.args[1] if len(call.args) == 2 and not call.keywords else None
        if len(call.args) == 1 and len(call.keywords) == 1 and call.keywords[0].arg == "start":
            start = call.keywords[0].value
        return start

    def zip_loop(
        self, s: ast.For, target: ast.expr, call: ast.Call, counter: ast.expr | None,
    ) -> Iterator[ast.stmt]:
        names = target.elts if isinstance(target, (ast.Tuple, ast.List)) else []
        if len(names) != len(call.args) or len(names) < 2 or call.keywords:
            self.diag.error(code="SC0102", message="zip needs one variable for each of its lists", node=s.target,
                            hint="for example: for name, amount in zip(names, amounts)")
            self.give_up([target])
            return
        if not all(self.checker.is_builtin(name) for name in ("range", "len", "min")):
            self.diag.error(code="SC0102", message="zip needs the `range`, `len` and `min` of Python", node=call,
                            hint="give the function of the program with one of these names another name")
            return
        lists: list[ast.expr] = []
        dicts = self.checker.dicts
        sources = [view[0] if (view := dicts.view(arg)) is not None else arg for arg in call.args]
        for arg in [dicts.as_list(arg) for arg in call.args]:
            if _is_name(arg):
                lists.append(arg)
                continue
            name = self.temporary("list")
            same = placed(new=ast.List(elts=arg.elts, ctx=ast.Load()), like=arg) if isinstance(arg, ast.Tuple) else arg
            yield placed(new=ast.Assign(targets=[_store(name)], value=same), like=arg)
            lists.append(placed(new=_load(name), like=arg))
        index = self.temporary("index")
        length = _call("len", lists[0])
        for items in lists[1:]:
            length = _call("min", length, _call("len", items))
        body: list[ast.stmt] = [ast.Assign(targets=[counter], value=_load(index))] if counter is not None else []
        body += [ast.Assign(targets=[name], value=ast.Subscript(value=items, slice=_load(index), ctx=ast.Load()))
                 for name, items in zip(names, lists)]
        before = len(self.checker.object_changes)
        yield placed(new=ast.For(target=_store(index), iter=_call("range", length), body=[*body, *s.body], orelse=[]),
                     like=s)
        changes = [change for change, _ in self.checker.object_changes[before:]]
        for items in [*lists, *(source for source in sources if dicts.type_at(source) is not None)]:
            if any(self.checker.changes_list(change=change, node=items) for change in changes):
                self.diag.error(code="SC0420",
                                message=f"`{ast.unparse(items)}` changes inside a loop over it with `zip`", node=call,
                                hint="collect the changes in a variable, and make them after the loop")

    # ---- match ----

    def match(self, s: ast.Match) -> Iterator[ast.stmt]:
        """``match`` as ``if``, ``elif`` and ``else``"""
        subject = s.subject
        if len(s.cases) > MAX_CASES:
            self.diag.error(code="SC0101", message=f"a `match` can have at most {MAX_CASES} cases", node=s,
                            hint="split it into functions, or use a list")
            return
        if not isinstance(subject, ast.Name):
            name = self.temporary("subject")
            yield placed(new=ast.Assign(targets=[_store(name)], value=subject), like=subject)
            subject = placed(new=_load(name), like=subject)
        value = self.checker.value(subject)
        if value is None:
            return
        t = value.type
        tests: list[ast.expr | None] = []
        bodies: list[list[ast.stmt]] = []
        covered: set[str] = set()
        for case in s.cases:
            body = case.body
            pattern = case.pattern
            if isinstance(pattern, ast.MatchAs) and pattern.pattern is None and pattern.name is not None:
                if case.guard is not None:
                    self.unsupported(pattern)
                    return
                body, test = ([placed(new=ast.Assign(targets=[_store(pattern.name)], value=subject), like=pattern),
                               *body], None)
            else:
                found = self.pattern(pattern=pattern, subject=subject)
                if found is None:
                    self.unsupported(pattern)
                    return
                test = None if isinstance(found, bool) else found
            if case.guard is None and test is not None:
                covered |= {ast.unparse(p) for p in self.values(pattern)}
            if case.guard is not None:
                test = case.guard if test is None else ast.BoolOp(op=ast.And(), values=[test, case.guard])
            tests.append(test)
            bodies.append(body)
        if None not in tests and self.is_everything(t=t, covered=covered) and s.cases[-1].guard is None:
            tests[-1] = None  # what is left is always the last case
        else_: list[ast.stmt] = []
        for test, body, case in reversed(list(zip(tests, bodies, s.cases))):
            else_ = (body if test is None
                     else [placed(new=ast.If(test=test, body=body, orelse=else_), like=case.pattern)])
        if tests[0] is None:
            else_ = [placed(new=ast.If(test=ast.Constant(value=True), body=else_, orelse=[]),
                            like=s)]  # a block of its own
        yield from else_

    def unsupported(self, pattern: ast.pattern) -> None:
        self.diag.error(code="SC0102", message=f"the pattern `{ast.unparse(pattern)}` is not supported", node=pattern,
                        hint="supported: numbers, text, Enum variants, None, `a | b`, a name, and `_`")

    def pattern(self, pattern: ast.pattern, subject: ast.expr) -> ast.expr | bool | None:
        """The condition for a pattern. True: it always matches."""
        match pattern:
            case ast.MatchValue():
                return placed(new=ast.Compare(left=subject, ops=[ast.Eq()], comparators=[pattern.value]), like=pattern)
            case ast.MatchSingleton(value=None):
                return placed(new=ast.Compare(left=subject, ops=[ast.Is()], comparators=[ast.Constant(value=None)]),
                              like=pattern)
            case ast.MatchSingleton():
                return (subject if pattern.value
                        else placed(new=ast.UnaryOp(op=ast.Not(), operand=subject), like=pattern))
            case ast.MatchAs(pattern=None, name=None):
                return True
            case ast.MatchOr():
                tests: list[ast.expr] = []
                for part in pattern.patterns:
                    test = self.pattern(pattern=part, subject=subject)
                    if test is None or isinstance(test, bool):
                        return test
                    tests.append(test)
                return placed(new=ast.BoolOp(op=ast.Or(), values=tests), like=pattern)
        return None

    def values(self, pattern: ast.pattern) -> list[ast.expr]:
        if isinstance(pattern, ast.MatchOr):
            return [value for part in pattern.patterns for value in self.values(part)]
        if isinstance(pattern, ast.MatchSingleton):
            return [ast.Constant(pattern.value)]
        return [pattern.value] if isinstance(pattern, ast.MatchValue) else []

    @staticmethod
    def is_everything(t: ValueType, covered: set[str]) -> bool:
        if isinstance(t, EnumType):
            return covered >= {f"{t.name}.{variant}" for variant in t.variants}
        return isinstance(t, BoolType) and covered >= {"True", "False"}

    # ---- values that need a loop -------------------------------------------

    def looped(
        self, source: ast.expr, step: Callable[[ast.expr], ir.Stmt | None], after_loop: Callable[[], ir.Stmt] | None = None,
    ) -> list[ir.Stmt] | None:
        """Runs ``step`` for each item of a list or of ``x for x in items``,
        and ``after_loop`` after each loop that is inside another one."""
        checker = self.checker
        if isinstance(source, (ast.GeneratorExp, ast.ListComp)):
            source = self.with_own_names(source)
            item, generators = source.elt, source.generators
        else:
            name = self.temporary("item")
            item = placed(new=_load(name), like=source)
            generators = [ast.comprehension(target=_store(name), iter=source, ifs=[], is_async=0)]
        body: ast.stmt = Step(lambda: step(item))
        inner: list[ast.stmt] = [body]
        for generator in reversed(generators):
            for condition in reversed(generator.ifs):
                inner = [ast.If(test=condition, body=inner, orelse=[])]
            body = ast.For(target=generator.target, iter=generator.iter, body=inner, orelse=[])
            inner = [body, Step(after_loop)] if after_loop is not None else [body]
        errors, statement = len(self.diag.items), checker.statement
        found = checker.block([placed(new=body, like=source)])
        checker.statement = statement
        return found if len(self.diag.items) == errors else None

    def with_own_names(self, source: ast.GeneratorExp | ast.ListComp) -> ast.GeneratorExp | ast.ListComp:
        """The variables of a comprehension are its own: ``p`` in
        ``sum(p.votes for p in polls)`` may also be a name outside."""
        names = {n for generator in source.generators for n in names_in(generator.target) if n != "_"}
        taken = sorted(n for n in names if self.checker.is_taken(n))
        if not taken:
            return source
        source = deepcopy(source)
        first = source.generators[0].iter  # looked up outside
        source.generators[0].iter = ast.Constant(value=None)
        for name in taken:
            source = _Renamed(old=name, new=self.temporary(name)).visit(source)
        source.generators[0].iter = first
        return source

    def aggregate(self, name: str, node: ast.Call) -> ir.Expr | None:
        """``sum``, ``min``, ``max``, ``any`` and ``all`` of many values"""
        allowed = {k.arg: k.value for k in node.keywords if name in ("min", "max") and k.arg in ("default", "key")}
        default, key = allowed.get("default"), allowed.get("key")
        if len(node.args) != 1 or len(node.keywords) != len(allowed):
            self.diag.error(code="SC0409", message=f"{name}(...) takes one list, or `... for item in items`", node=node,
                            hint=f"for example: {name}(item.amount for item in items)" if name in ("sum", "min", "max")
                            else f"for example: {name}(item.amount > 0 for item in items)")
            return None
        source = node.args[0]
        if name in ("any", "all"):
            return self.any_or_all(name=name, source=source, node=node)
        if key is not None:
            source = self.checker.dicts.as_list(source)
            return self.best(name=name, source=source, key=key, default=default, node=node)
        return (self.sum(source=source, node=node) if name == "sum"
                else self.smallest(name=name, source=source, default=default, node=node))

    def sum(self, source: ast.expr, node: ast.Call) -> ir.Expr | None:
        span, total = Span.of(node), self.temporary("sum")
        found: list[IntType] = []

        def add(item: ast.expr) -> ir.Stmt | None:
            value = self.integer(item) if not self.checker.is_untyped(item) else self.checker.expect(node=item, t=U64)
            if value is None:
                return None
            if isinstance(value.type, BoolType):  # counts how often it is True
                found.append(U64)
                one = ir.BinOp(op=ir.BinOpKind.ADD, left=ir.Local(name=total, type=U64, span=span),
                               right=ir.IntConst(value=1, type=U64, span=span), type=U64, span=span)
                return ir.If(cond=value,
                             then=[ir.Assign(target=ir.Local(name=total, type=U64, span=span), value=one, span=span)],
                             else_=[], span=span)
            assert isinstance(value.type, IntType)
            found.append(value.type)
            target = ir.Local(name=total, type=value.type, span=span)
            return ir.Assign(target=target,
                             value=ir.BinOp(op=ir.BinOpKind.ADD, left=target, right=value, type=value.type, span=span),
                             span=span)

        steps = self.looped(source=source, step=add)
        if steps is None or not found:
            return None
        t = found[0]
        return ir.Compute(stmts=[ir.Let(name=total, type=t, value=ir.IntConst(value=0, type=t, span=span), span=span),
                                 *steps], result=ir.Local(name=total, type=t, span=span), type=t, span=span)

    def integer(self, item: ast.expr) -> ir.Expr | None:
        """An item to add or compare: an integer, or True or False."""
        typed = self.checker.expr(item)
        if typed is None:
            return None
        if isinstance(typed, Literal):
            return self.checker.expect(node=item, t=I64 if isinstance(item, ast.UnaryOp) else U64)
        value = self.checker.plain(typed)
        assert not isinstance(value, Literal)
        if not isinstance(value.type, (IntType, BoolType)):
            self.diag.error(code="SC0305", message=f"this needs integers, not {value.type}", node=item)
            return None
        return value

    def smallest(self, name: str, source: ast.expr, default: ast.expr | None, node: ast.Call) -> ir.Expr | None:
        """``min`` or ``max``; without items, ``default``, or it fails."""
        span, best, item_name = Span.of(node), self.temporary("best"), self.temporary("value")
        found: list[ValueType] = []
        if default is not None and not is_simple(default):
            self.diag.error(code="SC0409", message="`default` must be a simple value", node=default,
                            hint="assign it to a variable first")
            return None

        def compare(item: ast.expr) -> ir.Stmt | None:
            typed = self.checker.expr(item)
            value = self.integer(item) if isinstance(typed, Literal) else \
                self.checker.plain(typed) if typed is not None else None
            if value is None or isinstance(value, Literal):
                return None
            if not has_order(value.type):
                self.diag.error(code="SC0305", message=f"`{name}` needs numbers, text or addresses, not {value.type}",
                                node=item,
                                hint=f"say what to compare: `{name}(items, key=lambda item: item.price)`")
                return None
            t = value.type
            found.append(t)
            target, new = (ir.Local(name=best, type=OptionType(t), span=span),
                           ir.Local(name=item_name, type=t, span=span))
            kind = ir.CompareKind.LT if name == "min" else ir.CompareKind.GT
            better = ir.Compare(op=kind, left=new, right=ir.Unwrap(value=target, type=t, span=span), span=span)
            is_first = ir.IsNone(value=target, span=span)
            keep = ir.If(
                cond=ir.BoolOp(op="or", values=[is_first, better], span=span),
                then=[ir.Assign(target=target, value=ir.Some(value=new, type=OptionType(t), span=span), span=span)],
                else_=[], span=span)
            return ir.If(cond=ir.BoolConst(value=True, span=span),
                         then=[ir.Let(name=item_name, type=t, value=value, span=span), keep], else_=[], span=span)

        steps = self.looped(source=source, step=compare)
        if steps is None or not found:
            return None
        t = found[0]
        result = ir.Local(name=best, type=OptionType(t), span=span)
        value: ir.Expr = ir.NotEmpty(value=result, type=t, span=span)
        if default is not None:
            other = self.checker.expect(node=default, t=t)
            if other is None:
                return None
            value = ir.IfExpr(cond=ir.IsNone(value=result, span=span), then=other,
                              else_=ir.Unwrap(value=result, type=t, span=span), type=t, span=span)
        start = ir.Let(name=best, type=OptionType(t), value=ir.NoneConst(type=OptionType(t), span=span), span=span)
        return ir.Compute(stmts=[start, *steps], result=value, type=t, span=span)

    def best(
        self, name: str, source: ast.expr, key: ast.expr, default: ast.expr | None, node: ast.Call,
    ) -> ir.Expr | None:
        """``max(items, key=lambda item: item.votes)``: finds the index of the
        item, so that the result is the item of the list."""
        span, checker = Span.of(node), self.checker
        steps: list[ir.Stmt] = []
        items = source
        if not is_simple(source):
            kept = self.temporary("items")
            made = (ast.ListComp(elt=source.elt, generators=source.generators) if isinstance(source, ast.GeneratorExp)
                    else source)
            step = checker.assign(target=placed(new=_store(kept), like=source), value=placed(new=made, like=source),
                                  ann=None, span=span)
            if step is None:
                return None
            steps.append(step)
            items = placed(new=_load(kept), like=source)
        best_key, best_index, index = self.temporary("best"), self.temporary("place"), self.temporary("index")
        found: list[ValueType] = []

        def compare(item: ast.expr) -> ir.Stmt | None:
            value = checker.closures.apply(function=key, args=[item], node=node)
            typed = (checker.coerce(typed=value, t=U64 if value.value >= 0 else I64, node=item)
                     if isinstance(value, Literal) else value)
            if typed is None:
                return None
            plain = checker.plain(typed)
            assert not isinstance(plain, Literal)
            t = plain.type
            if not has_order(t):
                self.diag.error(code="SC0305", message=f"the key must be a number, text or an address, not {t}",
                                node=key)
                return None
            found.append(t)
            target, new = (ir.Local(name=best_key, type=OptionType(t), span=span),
                           ir.Local(name=f"{best_key}_new", type=t, span=span))
            kind = ir.CompareKind.LT if name == "min" else ir.CompareKind.GT
            better = ir.Compare(op=kind, left=new, right=ir.Unwrap(value=target, type=t, span=span), span=span)
            place = ir.Local(name=best_index, type=OptionType(U64), span=span)
            keep = ir.If(cond=ir.BoolOp(op="or", values=[ir.IsNone(value=target, span=span), better], span=span), then=[
                ir.Assign(target=target, value=ir.Some(value=new, type=OptionType(t), span=span), span=span),
                ir.Assign(
                    target=place,
                    value=ir.Some(value=ir.Local(name=index, type=U64, span=span), type=OptionType(U64), span=span),
                    span=span)], else_=[], span=span)
            return ir.If(cond=ir.BoolConst(value=True, span=span),
                         then=[ir.Let(name=f"{best_key}_new", type=t, value=plain, span=span), keep], else_=[],
                         span=span)

        before = len(checker.object_changes)
        loop = self.with_indexes(items=items, index=index, step=compare, node=node)
        if loop is None or not found or not self.is_unchanged(items=items, before=before, node=key):
            return None
        steps += [self.none(name=best_key, t=found[0], span=span), self.none(name=best_index, t=U64, span=span), *loop]
        return self.item_at(items=items, steps=steps, place=best_index, default=default, node=node)

    @staticmethod
    def none(name: str, t: ValueType, span: Span) -> ir.Stmt:
        return ir.Let(name=name, type=OptionType(t), value=ir.NoneConst(type=OptionType(t), span=span), span=span)

    def with_indexes(
        self, items: ast.expr, index: str, step: Callable[[ast.expr], ir.Stmt | None], node: ast.AST,
    ) -> list[ir.Stmt] | None:
        """Runs ``step`` for each item, with its index in a variable."""
        checker, item = self.checker, self.temporary("item")
        body = Step(lambda: step(placed(new=_load(item), like=items)))
        target = ast.Tuple(elts=[_store(index), _store(item)], ctx=ast.Store())
        errors, statement = len(self.diag.items), checker.statement
        found = checker.block([placed(new=ast.For(target=target, iter=_call("enumerate", items), body=[body],
                                                  orelse=[]), like=node)])
        checker.statement = statement
        return found if len(self.diag.items) == errors else None

    def item_at(
        self, items: ast.expr, steps: list[ir.Stmt], place: str, default: ast.expr | None, node: ast.AST,
    ) -> ir.Expr | None:
        """The item whose index is in the variable ``place``, if there is one."""
        span, checker = Span.of(node), self.checker
        found = checker.value(items)
        if found is None:
            return None
        base = checker.plain(found)
        assert not isinstance(base, Literal) and isinstance(base.type, (ListType, ArrayType))
        t = base.type.item
        known = ir.Local(name=place, type=OptionType(U64), span=span)
        if default is None:
            result: ir.Expr = ir.Index(base=base, index=ir.NotEmpty(value=known, type=U64, span=span), type=t,
                                       span=span)
        else:
            kind = OptionType(t) if isinstance(default, ast.Constant) and default.value is None and not isinstance(t, OptionType) \
                else t
            other = checker.expect(node=default, t=kind)
            if other is None:
                return None
            item: ir.Expr = ir.Index(base=base, index=ir.Unwrap(value=known, type=U64, span=span), type=t, span=span)
            item = ir.Some(value=item, type=kind, span=span) if isinstance(kind, OptionType) and kind != t else item
            result = ir.IfExpr(cond=ir.IsNone(value=known, span=span), then=other, else_=item, type=kind, span=span)
        return ir.Compute(stmts=steps, result=result, type=result.type, span=span)

    def next(self, node: ast.Call) -> ir.Expr | None:
        """``next(item for item in items if condition)``, or a default."""
        source = node.args[0] if node.args else None
        if not isinstance(source, ast.GeneratorExp) or len(node.args) > 2 or node.keywords or len(source.generators) != 1:
            self.diag.error(code="SC0409",
                            message="next(...) takes `... for item in items if ...`, and what to use if there is none",
                            node=node,
                            hint="for example: next((p for p in polls if p.id == id), None)")
            return None
        default = node.args[1] if len(node.args) == 2 else None
        if default is not None and not is_simple(default):
            self.diag.error(code="SC0409", message="the default must be a simple value", node=default,
                            hint="assign it to a variable first")
            return None
        generator = source.generators[0]
        is_item = isinstance(source.elt, ast.Name) and isinstance(generator.target, ast.Name) \
            and source.elt.id == generator.target.id
        items = self.checker.quiet_value(generator.iter)
        if is_item and items is not None and isinstance(items.type, (ListType, ArrayType)):
            return self.first_item(source=source, default=default, node=node)
        return self.first_value(source=source, default=default, node=node)

    def leave_loop(self) -> ir.Stmt:
        breaks = self.checker.breaks
        breaks[-1] = breaks[-1].merge(self.checker.flow)
        return ir.Break(Span(line=1, col=0, end_line=1, end_col=1))

    def first_item(self, source: ast.GeneratorExp, default: ast.expr | None, node: ast.Call) -> ir.Expr | None:
        """The result is the item of the list, as in Python."""
        span, checker = Span.of(node), self.checker
        generator = self.with_own_names(source).generators[0]
        index, place = self.temporary("index"), self.temporary("place")

        def keep() -> ir.Stmt | None:
            found = ir.Some(value=ir.Local(name=index, type=U64, span=span), type=OptionType(U64), span=span)
            leave = self.leave_loop()
            return ir.If(
                cond=ir.BoolConst(value=True, span=span),
                then=[ir.Assign(target=ir.Local(name=place, type=OptionType(U64), span=span), value=found, span=span),
                      leave], else_=[], span=span)

        body: ast.stmt = Step(keep)
        for condition in reversed(generator.ifs):
            body = ast.If(test=condition, body=[body], orelse=[])
        target = ast.Tuple(elts=[_store(index), generator.target], ctx=ast.Store())
        errors, statement, before = len(self.diag.items), checker.statement, len(checker.object_changes)
        loop = checker.block([placed(new=ast.For(target=target, iter=_call("enumerate", generator.iter), body=[body],
                                                 orelse=[]), like=node)])
        checker.statement = statement
        if len(self.diag.items) != errors or not self.is_unchanged(items=generator.iter, before=before, node=node):
            return None
        return self.item_at(items=generator.iter, steps=[self.none(name=place, t=U64, span=span), *loop], place=place,
                            default=default, node=node)

    def first_value(self, source: ast.GeneratorExp, default: ast.expr | None, node: ast.Call) -> ir.Expr | None:
        span, name = Span.of(node), self.temporary("first")
        types: list[ValueType] = []

        def keep(item: ast.expr) -> ir.Stmt | None:
            typed = self.checker.expr(item)
            value = self.checker.expect(node=item, t=U64) if isinstance(typed, Literal) else typed
            if value is None or not self.is_new(value=value, node=item):
                return None
            types.append(value.type)
            target = ir.Local(name=name, type=OptionType(value.type), span=span)
            store = ir.Assign(target=target, value=ir.Some(value=value, type=OptionType(value.type), span=span),
                              span=span)
            return ir.If(cond=ir.BoolConst(value=True, span=span), then=[store, self.leave_loop()], else_=[], span=span)

        loop = self.looped(source=source, step=keep)
        if loop is None or not types:
            return None
        t = types[0]
        steps = [self.none(name=name, t=t, span=span), *loop]
        known = ir.Local(name=name, type=OptionType(t), span=span)
        if default is None:
            return ir.Compute(stmts=steps, result=ir.NotEmpty(value=known, type=t, span=span), type=t, span=span)
        if isinstance(default, ast.Constant) and default.value is None and not isinstance(t, OptionType):
            return ir.Compute(stmts=steps, result=known, type=known.type, span=span)
        other = self.checker.expect(node=default, t=t)
        if other is None:
            return None
        return ir.Compute(
            stmts=steps,
            result=ir.IfExpr(cond=ir.IsNone(value=known, span=span), then=other,
                             else_=ir.Unwrap(value=known, type=t, span=span), type=t, span=span), type=t, span=span)

    def any_or_all(self, name: str, source: ast.expr, node: ast.Call) -> ir.Expr | None:
        """Stops at the first item that decides."""
        span, result, is_any = Span.of(node), self.temporary(name), name == "any"
        target = ir.Local(name=result, type=BOOL, span=span)

        def test(item: ast.expr) -> ir.Stmt | None:
            value = self.checker.condition(item)
            if value is None:
                return None
            breaks = self.checker.breaks
            breaks[-1] = breaks[-1].merge(self.checker.flow)
            decides = value if is_any else ir.Not(operand=value, span=span)
            return ir.If(
                cond=decides,
                then=[ir.Assign(target=target, value=ir.BoolConst(value=is_any, span=span), span=span), ir.Break(span)],
                else_=[], span=span)

        def leave() -> ir.Stmt:
            """Also ends the loop around the one that has decided."""
            breaks = self.checker.breaks
            breaks[-1] = breaks[-1].merge(self.checker.flow)
            return ir.If(cond=target if is_any else ir.Not(operand=target, span=span), then=[ir.Break(span)], else_=[],
                         span=span)

        steps = self.looped(source=source, step=test, after_loop=leave)
        if steps is None:
            return None
        return ir.Compute(stmts=[ir.Let(name=result, type=BOOL, value=ir.BoolConst(value=not is_any, span=span),
                                        span=span), *steps], result=target, type=BOOL, span=span)

    def smaller(self, name: str, first: ir.Expr, second: ir.Expr, span: Span) -> ir.Expr:
        """``min(a, b)`` and ``max(a, b)`` of text, addresses or tuples. The
        first one wins if they are equal."""
        names = self.temporary("first"), self.temporary("second")
        steps: list[ir.Stmt] = [ir.Let(name=n, type=value.type, value=value, span=span) for n,
                                value in zip(names, (first, second))]
        a, b = ir.Local(name=names[0], type=first.type, span=span), ir.Local(name=names[1], type=first.type, span=span)
        is_second = ir.Compare(op=ir.CompareKind.LT if name == "min" else ir.CompareKind.GT, left=b, right=a, span=span)
        return ir.Compute(stmts=steps, result=ir.IfExpr(cond=is_second, then=b, else_=a, type=first.type, span=span),
                          type=first.type, span=span)

    # ---- new lists ----

    def exact_count(self, node: ast.ListComp) -> int | None:
        """How many items a comprehension always gives, if that is known."""
        counts = [self.exact_rounds(generator.iter) if not generator.ifs else None for generator in node.generators]
        known = [count for count in counts if count is not None]
        return prod(known) if len(known) == len(counts) else None

    def exact_rounds(self, source: ast.expr) -> int | None:
        """How often a loop over ``source`` always runs, if that is known."""
        if isinstance(source, (ast.Tuple, ast.List)):
            return len(source.elts)
        if isinstance(source, ast.Call):
            if self.is_call(node=source, name="range"):
                numbers = [self.checker.constant_number(arg) for arg in source.args]
                known = [number for number in numbers if number is not None]
                is_valid = 1 <= len(known) == len(numbers) <= 3 and (len(known) < 3 or known[2] != 0)
                return len(range(*known)) if is_valid else None
            if self.is_call(node=source, name="zip"):
                counts = [self.exact_rounds(arg) for arg in source.args]
                sizes = [count for count in counts if count is not None]
                return min(sizes) if sizes and len(sizes) == len(counts) else None
            is_same_length = any(self.is_call(node=source, name=name) for name in ("enumerate", "reversed"))
            return self.exact_rounds(source.args[0]) if is_same_length and source.args else None
        items = self.checker.quiet_value(source)
        return items.type.count if items is not None and isinstance(items.type, ArrayType) else None

    def exact_comprehension(self, node: ast.ListComp, t: ArrayType) -> ir.Expr | None:
        """``[value for i in range(3)]`` as a list of exactly three items."""
        span, checker = Span.of(node), self.checker
        count = self.exact_count(node)
        if count != t.count:
            found = "its number of items is only known when it runs" if count is None else f"it gives {count} items"
            self.diag.error(code="SC0305", message=f"a comprehension cannot give {t}", node=node,
                            hint=f"{found}; use `Max(...)` instead of `Exactly(...)`")
            return None
        name, position = self.temporary("list"), self.temporary("position")
        target, index = ir.Local(name=name, type=t, span=span), ir.Local(name=position, type=U64, span=span)

        def put(item: ast.expr) -> ir.Stmt | None:
            value = checker.expect(node=item, t=t.item)
            if value is None or not self.is_new(value=value, node=item):
                return None
            following = ir.BinOp(op=ir.BinOpKind.ADD, left=index, right=ir.IntConst(value=1, type=U64, span=span),
                                 type=U64, span=span)
            steps: list[ir.Stmt] = [ir.Assign(target=ir.Index(base=target, index=index, type=t.item, span=span),
                                              value=value, span=span),
                                    ir.Assign(target=index, value=following, span=span)]
            return ir.If(cond=ir.BoolConst(value=True, span=span), then=steps, else_=[], span=span)

        steps = self.looped(source=node, step=put)
        if steps is None:
            return None
        start: list[ir.Stmt] = [
            ir.Let(name=name, type=t, value=ir.Zero(type=t, span=span), span=span),
            ir.Let(name=position, type=U64, value=ir.IntConst(value=0, type=U64, span=span), span=span)]
        return ir.Compute(stmts=[*start, *steps], result=target, type=t, span=span)

    def bytes_value(self, item: ast.expr) -> ir.Expr | None:
        value = self.checker.known(item)
        if value is None or (isinstance(value.type, (ListType, ArrayType)) and value.type.is_bytes):
            return value
        self.diag.error(code="SC0305", message=f"expected bytes, found {value.type}", node=item)
        return None

    def joined_parts(self, source: ast.List | ast.Tuple, node: ast.Call) -> ir.Expr | None:
        """``b"".join([a, b])``, whose values may have different sizes."""
        found = [self.bytes_value(item) for item in source.elts]
        parts = [part for part in found if part is not None]
        if len(parts) != len(found):
            return None
        sizes = [part.type.max if isinstance(part.type, ListType) else part.type.count
                 for part in parts if isinstance(part.type, (ListType, ArrayType))]
        span, name = Span.of(node), self.temporary("bytes")
        t = ListType(item=U8, max=sum(sizes), is_bytes=True)
        target = ir.Local(name=name, type=t, span=span)
        steps: list[ir.Stmt] = [ir.Let(name=name, type=t, value=ir.Zero(type=t, span=span), span=span)]
        steps += [ir.Extend(items=target, value=part, span=span) for part in parts]
        return ir.Compute(stmts=steps, result=target, type=t, span=span)

    def is_bytes_join(self, node: ast.Call) -> bool:
        separator = node.func.value if isinstance(node.func, ast.Attribute) else None
        return isinstance(separator, ast.Constant) and isinstance(separator.value, bytes)

    def joined_bytes(self, node: ast.Call) -> ir.Expr | None:
        """``b"".join(parts)``"""
        separator = node.func.value if isinstance(node.func, ast.Attribute) else None
        source = node.args[0] if len(node.args) == 1 and not node.keywords else None
        if source is None or not isinstance(separator, ast.Constant) or separator.value != b"":
            self.diag.error(code="SC0409", message="only `b\"\".join(parts)` works for bytes", node=node,
                            hint="add what is between the parts with `+=` in a loop")
            return None
        if isinstance(source, (ast.List, ast.Tuple)):
            return self.joined_parts(source=source, node=node)
        is_made = isinstance(source, (ast.GeneratorExp, ast.ListComp))
        count = self.most_items(source) if isinstance(source, (ast.GeneratorExp, ast.ListComp)) else self.room_of(source)
        if count is None:
            self.diag.error(code="SC0307", message="the size of these bytes is not known", node=source,
                            hint="put the parts into a list with a type first" if is_made else None)
            return None
        span, name, most = Span.of(node), self.temporary("bytes"), count
        found: list[ListType] = []

        def add(item: ast.expr) -> ir.Stmt | None:
            value = self.bytes_value(item)
            if value is None:
                return None
            assert isinstance(value.type, (ListType, ArrayType))
            size = value.type.max if isinstance(value.type, ListType) else value.type.count
            found.append(ListType(item=U8, max=most * size, is_bytes=True))
            return ir.Extend(items=ir.Local(name=name, type=found[0], span=span), value=value, span=span)

        steps = self.looped(source=source, step=add)
        if steps is None or not found:
            return None
        t = found[0]
        return ir.Compute(stmts=[ir.Let(name=name, type=t, value=ir.Zero(type=t, span=span), span=span), *steps],
                          result=ir.Local(name=name, type=t, span=span), type=t, span=span)

    def comprehension(
        self, node: ast.ListComp | ast.GeneratorExp, t: ListType | None, limit: int = 0, is_filter: bool = False,
    ) -> ir.Expr | None:
        """``[value for item in items if condition]``. Without ``t``, the
        first look at ``value`` gives its type, for up to ``limit`` items."""
        span, name = Span.of(node), self.temporary("list")
        found: list[ListType] = [t] if t is not None else []

        def append(item: ast.expr) -> ir.Stmt | None:
            value = self.checker.expect(node=item, t=found[0].item) if found else self.checker.value(item)
            if value is None or not (is_filter or self.is_new(value=value, node=item)):
                return None
            if not found:
                found.append(ListType(item=value.type, max=limit))
            return ir.Append(items=ir.Local(name=name, type=found[0], span=span), value=value, span=span)

        steps = self.looped(source=node, step=append)
        if steps is None or not found:
            return None
        t = found[0]
        return ir.Compute(stmts=[ir.Let(name=name, type=t, value=ir.ListNew(type=t, items=[], span=span), span=span),
                                 *steps], result=ir.Local(name=name, type=t, span=span), type=t, span=span)

    def is_computed(self, source: ast.expr) -> bool:
        """True for a call that is not `range` and the like."""
        is_special = isinstance(source, ast.Call) and isinstance(source.func, ast.Name) \
            and source.func.id in ("range", "zip", "enumerate", "reversed") and self.checker.is_builtin(source.func.id)
        return not is_simple(source) and not is_special

    def comprehension_of_result(self, node: ast.ListComp) -> ir.Expr | None:
        """``[f(x) for x in make()]``: the type of the source is known after
        looking at it once."""
        generator, name = node.generators[0], self.temporary("source")
        step = self.checker.assign(target=placed(new=_store(name), like=generator.iter), value=generator.iter, ann=None,
                                   span=Span.of(generator.iter))
        if step is None:
            return None
        source = placed(new=_load(name), like=generator.iter)
        again = placed(new=ast.ListComp(
            elt=node.elt,
            generators=[ast.comprehension(target=generator.target, iter=source, ifs=generator.ifs, is_async=0)]),
                       like=node)
        result = self.checker.expr(again)
        if not isinstance(result, ir.Compute):
            return None
        return ir.Compute(stmts=[step, *result.stmts], result=result.result, type=result.type, span=result.span)

    def most_items(self, node: ast.ListComp | ast.GeneratorExp | ast.SetComp | ast.DictComp) -> int | None:
        """How many items a comprehension can give, if its source says so."""
        rooms = [self.most_rounds(generator.iter) for generator in node.generators]
        known = [room for room in rooms if room is not None]
        return prod(known) if len(known) == len(rooms) else None

    def most_rounds(self, steps: ast.expr) -> int | None:
        """How often a loop over ``steps`` can run."""
        if isinstance(steps, (ast.Tuple, ast.List)):
            return max(len(steps.elts), 1)
        if (self.is_call(node=steps, name="range") and isinstance(steps, ast.Call) and 0 < len(steps.args) <= 3
            and not steps.keywords):
            numbers = [self.checker.constant_number(arg) for arg in steps.args]
            known = [number for number in numbers if number is not None]
            is_known = len(known) == len(numbers) and (len(known) < 3 or known[2] != 0)
            return max(len(range(*known)), 1) if is_known else None
        return self.room_of(steps)

    def room_of(self, source: ast.expr) -> int | None:
        """The most items of a source of a loop."""
        if (any(self.is_call(node=source, name=name) for name in ("reversed", "enumerate", "zip"))
            and isinstance(source, ast.Call)):
            rooms = [self.room_of(arg)
                     for arg in (source.args if self.is_call(node=source, name="zip") else source.args[:1])]
            known = [room for room in rooms if room is not None]
            return min(known) if known and len(known) == len(rooms) else None
        view = self.checker.dicts.view(source)
        items = self.checker.quiet_value(view[0] if view is not None else source)
        t = without_none(items.type) if items is not None else None
        if isinstance(t, (DictType, SetType)):
            return t.max
        if isinstance(t, TextType):
            return max(t.max, 1)
        if isinstance(t, ListType):
            return t.max
        return t.count if isinstance(t, ArrayType) else None

    @staticmethod
    def is_filter(target: ast.expr, value: ast.expr) -> bool:
        """True for ``items = [item for item in items if condition]``"""
        if not isinstance(value, ast.ListComp) or len(value.generators) != 1 or not is_simple(target):
            return False
        source = value.generators[0]
        is_same_item = isinstance(source.target, ast.Name) and isinstance(value.elt, ast.Name) \
            and source.target.id == value.elt.id
        return is_same_item and ast.unparse(source.iter) == ast.unparse(target)

    def compared_once(self, node: ast.Compare) -> ir.Expr | None:
        """``low <= call() < high`` with one call."""
        checker = self.checker
        steps: list[ir.Stmt] = []
        operands: list[ast.expr] = []
        for operand in (node.left, node.comparators[0]):
            if isinstance(checker.quiet(operand), Literal):
                operands.append(operand)
                continue
            name = self.temporary("compared")
            step = checker.assign(target=placed(new=_store(name), like=operand), value=operand, ann=None,
                                  span=Span.of(operand))
            if step is None:
                return None
            steps.append(step)
            operands.append(placed(new=_load(name), like=operand))
        errors = len(self.diag.items)
        again = placed(new=ast.Compare(left=operands[0], ops=node.ops, comparators=[operands[1], node.comparators[1]]),
                       like=node)
        result = checker.compare(again)
        for i, error in enumerate(self.diag.items[errors:], start=errors):
            for new, old in zip(operands, (node.left, node.comparators[0])):
                if error.hint is not None:
                    error = replace(error, hint=error.hint.replace(ast.unparse(new), ast.unparse(old)))
            self.diag.items[i] = error
        if result is None or isinstance(result, Literal):
            return None
        return ir.Compute(stmts=steps, result=result, type=BOOL, span=Span.of(node))

    def is_new(self, value: ir.Expr, node: ast.expr) -> bool:
        """An error if the new list would share an item with another place."""
        if not self.checker.is_shared_part(value):
            return True
        self.diag.error(code="SC0411", message=f"`{ast.unparse(node)}` would be the same object in two lists",
                        node=node,
                        hint=f"store a copy: `deepcopy({ast.unparse(node)})`")
        return False

    def joined(self, node: ast.BinOp, t: ListType) -> ir.Expr | None:
        """``left + right`` as a ``t``. It fails if there are too many items."""
        parts = [self.checker.extension(t=t, node=side) for side in (node.left, node.right)]
        checked = [part for part in parts if part is not None]
        return self.together(parts=checked, t=t, node=node) if len(checked) == len(parts) else None

    def concatenated(self, left: ir.Expr, right: ir.Expr, node: ast.AST) -> ir.Expr | None:
        """The same without a type to fit: there is room for everything."""
        assert isinstance(left.type, (ListType, ArrayType)) and isinstance(right.type, (ListType, ArrayType))
        sizes = [t.max if isinstance(t, ListType) else t.count for t in (left.type, right.type)]
        if left.type.item != right.type.item:
            self.diag.error(code="SC0302", message=f"cannot combine {left.type} and {right.type} in `+`", node=node)
            return None
        return self.together(parts=[left, right],
                             t=ListType(item=left.type.item, max=sum(sizes), is_bytes=left.type.is_bytes), node=node)

    def together(self, parts: list[ir.Expr], t: ListType, node: ast.AST) -> ir.Expr | None:
        span, name = Span.of(node), self.temporary("list")
        if is_mutable(t.item):
            self.diag.error(code="SC0102", message=f"`+` does not work with lists of {t.item}", node=node,
                            hint="use `items.append(...)`, with a `deepcopy(...)` of what is stored elsewhere")
            return None
        for part in parts:
            if isinstance(part.type, (ListType, ArrayType)) and part.type.is_bytes != t.is_bytes:
                self.diag.error(code="SC0302", message="cannot combine a list and bytes in `+`", node=node)
                return None
        target = ir.Local(name=name, type=t, span=span)
        steps: list[ir.Stmt] = [ir.Let(name=name, type=t, value=ir.ListNew(type=t, items=[], span=span), span=span)]
        steps += [ir.Extend(items=target, value=part, span=span) for part in parts]
        return ir.Compute(stmts=steps, result=target, type=t, span=span)

    def repeated(self, node: ast.BinOp) -> ast.List | None:
        """``[0] * 8`` with all its items. None if ``node`` is something else."""
        items, count = (node.left, node.right) if isinstance(node.left, ast.List) else (node.right, node.left)
        if not isinstance(node.op, ast.Mult) or not isinstance(items, ast.List):
            return None
        times = self.checker.constant_number(count)
        if times is None or not 0 <= times * len(items.elts) <= MAX_REPEATED or not all(map(is_simple, items.elts)):
            return None
        return placed(new=ast.List(elts=items.elts * times, ctx=ast.Load()), like=node)

    def listed(self, node: ast.Call) -> ast.expr | None:
        """``list(items)`` as ``[item for item in items]``"""
        if len(node.args) != 1 or node.keywords:
            self.diag.error(code="SC0409", message="list(...) takes one list, range or `... for item in items`",
                            node=node,
                            hint="an empty list is `[]`, with a type: `items: Annotated[list[u64], Max(10)] = []`")
            return None
        source = node.args[0]
        if isinstance(source, (ast.GeneratorExp, ast.ListComp)):
            return placed(new=ast.ListComp(elt=source.elt, generators=source.generators), like=node)
        name = self.temporary("item")
        return placed(new=ast.ListComp(
            elt=_load(name), generators=[ast.comprehension(target=_store(name), iter=source, ifs=[], is_async=0)]),
                      like=node)

    def is_unchanged(self, items: ast.expr, before: int, node: ast.AST) -> bool:
        """False, with an error, if a function that got the items one by one
        has added or removed some."""
        changes = [change for change, _ in self.checker.object_changes[before:]]
        if not any(self.checker.changes_list(change=change, node=items) for change in changes):
            return True
        self.diag.error(code="SC0420", message=f"`{ast.unparse(items)}` changes while its items are compared",
                        node=node,
                        hint="use a function that only reads")
        return False

    def keys(self, items: ast.expr, t: ListType | ArrayType, key: ast.expr, node: ast.AST) -> ir.Compute | None:
        """A list with the ``key`` of each item. Python also computes all of
        them before it sorts."""
        span, name = Span.of(node), self.temporary("keys")
        room = t.max if isinstance(t, ListType) else t.count
        found: list[ListType] = []

        def append(item: ast.expr) -> ir.Stmt | None:
            typed = self.checker.closures.apply(function=key, args=[item], node=item)
            value = (self.checker.coerce(typed=typed, t=U64 if typed.value >= 0 else I64, node=item)
                     if isinstance(typed, Literal) else typed)
            if value is None:
                return None
            if not has_order(value.type):
                self.diag.error(code="SC0305",
                                message=f"the key must be a number, text or an address, not {value.type}", node=key,
                                hint="to sort by two values, sort by the second one first, then by the first one")
                return None
            found.append(ListType(item=value.type, max=room))
            return ir.Append(items=ir.Local(name=name, type=found[0], span=span), value=value, span=span)

        before = len(self.checker.object_changes)
        steps = self.looped(source=items, step=append)
        if steps is None or not found or not self.is_unchanged(items=items, before=before, node=key):
            return None
        start = ir.Let(name=name, type=found[0], value=ir.ListNew(type=found[0], items=[], span=span), span=span)
        return ir.Compute(stmts=[start, *steps], result=ir.Local(name=name, type=found[0], span=span), type=found[0],
                          span=span)

    def sorted(self, node: ast.Call, t: ListType | None) -> ir.Expr | None:
        """``sorted(items)``"""
        order = self.sort_order(call=node, arguments=1)
        if order is None:
            return None
        descending, key = order
        source = self.checker.dicts.as_list(node.args[0])
        value: ir.Expr | None
        limit = self.most_items(source) if isinstance(source, (ast.GeneratorExp, ast.ListComp)) else None
        if isinstance(source, (ast.GeneratorExp, ast.ListComp)) and (t is not None or limit is not None):
            value = self.comprehension(node=source, t=t, limit=limit or 0)
        else:
            value = self.checker.known(source)
        if value is None:
            return None
        found = value.type
        if not isinstance(found, (ListType, ArrayType)) or (key is None and not self.can_sort(t=found, node=node)):
            if not isinstance(found, (ListType, ArrayType)):
                self.diag.error(code="SC0305", message=f"sorted(...) needs a list, not {found}", node=source)
            return None
        span, name = Span.of(node), self.temporary("sorted")
        target = ir.Local(name=name, type=found, span=span)
        if key is None:
            return ir.Compute(stmts=[
                ir.Let(name=name, type=found, value=value, span=span),
                self.sort(items=target, is_descending=descending, span=span)], result=target, type=found, span=span)
        if is_mutable(found.item) and not self.is_new(value=value, node=source):
            return None
        variable = self.checker.new_variable(name=name, value=value)
        keys = self.keys(items=placed(new=_load(name), like=source), t=found, key=key, node=node)
        self.checker.scopes[-1].pop(name)
        if keys is None:
            return None
        steps = [variable, *keys.stmts, self.sort(items=target, is_descending=descending, span=span, keys=keys.result)]
        return ir.Compute(stmts=steps, result=target, type=found, span=span)

    def can_sort(self, t: ListType | ArrayType, node: ast.AST) -> bool:
        if has_order(t.item) and not t.is_bytes:
            return True
        self.diag.error(code="SC0302", message=f"items of {t} cannot be sorted", node=node,
                        hint="lists of numbers, addresses and text can; keep a list of structs in order with `insert`")
        return False

    @staticmethod
    def sort(items: ir.Expr, is_descending: bool | ir.Expr, span: Span, keys: ir.Expr | None = None) -> ir.Stmt:
        if isinstance(is_descending, bool):
            return ir.Sort(items=items, is_descending=is_descending, span=span, keys=keys)
        return ir.If(cond=is_descending, then=[ir.Sort(items=items, is_descending=True, span=span, keys=keys)],
                     else_=[ir.Sort(items=items, is_descending=False, span=span, keys=keys)], span=span)

    def sort_order(self, call: ast.Call, arguments: int) -> tuple[bool | ir.Expr, ast.expr | None] | None:
        """``reverse=True`` and ``key=...`` of ``sorted`` and ``sort``. None
        after an error."""
        given = {keyword.arg: keyword.value for keyword in call.keywords}
        reverse = given.get("reverse", ast.Constant(value=False))
        value: bool | ir.Expr | None
        if isinstance(reverse, ast.Constant):
            value = reverse.value if isinstance(reverse.value, bool) else None
        else:
            value = self.checker.bool_expr(reverse)
            if value is None:
                return None
        if len(call.args) != arguments or not given.keys() <= {"reverse", "key"} or value is None:
            self.diag.error(code="SC0409",
                            message=f"`{ast.unparse(call.func)}` takes only `key=...` and `reverse=True`", node=call,
                            hint="for example: `key=lambda item: item.price`")
            return None
        return value, given.get("key")

    def display(self, node: ast.List | ast.Tuple) -> ir.Expr | None:
        """``(a, b, c)`` where a loop goes over it: the first item that is no
        bare number gives the type."""
        typed = [self.checker.expr(item) for item in node.elts]
        known = [value for value in typed if value is not None]
        if len(known) != len(typed):
            return None
        if not known:
            self.diag.error(code="SC0305", message="there is nothing in this list", node=node)
            return None
        first = next((value for value in known if not isinstance(value, Literal)), None)
        t: ValueType
        if first is None:
            t = I64 if any(value.value < 0 for value in known if isinstance(value, Literal)) else U64
        else:
            t = first.type
            if isinstance(t, TextType):
                t = TextType(max(value.type.max for value in known if not isinstance(value, Literal)
                                 and isinstance(value.type, TextType)))
        items = [self.checker.coerce(typed=value, t=t, node=item) for value, item in zip(known, node.elts)]
        checked = [item for item in items if item is not None]
        return (ir.ListNew(type=ArrayType(item=t, count=len(items)), items=checked, span=Span.of(node))
                if len(checked) == len(items) else None)
