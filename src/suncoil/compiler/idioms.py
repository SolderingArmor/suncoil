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
        return [placed(ast.Assign([_store(self.name)], ast.Constant(True)), node), node]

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
            ast.copy_location(node, like)
        if not hasattr(node, "suncoil_file"):
            node.suncoil_file = file  # type: ignore[attr-defined]
    return new


def _load(name: str) -> ast.Name:
    return ast.Name(name, ast.Load())


def _store(name: str) -> ast.Name:
    return ast.Name(name, ast.Store())


def _call(name: str, *args: ast.expr) -> ast.Call:
    return ast.Call(_load(name), list(args), [])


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
                yield from self.unpack(target, s.value, s)
            case ast.For() | ast.While() if s.orelse:
                yield from self.loop_else(s)
            case ast.For():
                yield from self.for_loop(s)
            case ast.Match():
                yield from self.match(s)
            case ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Call() as inner))) \
                    if self.checker.dicts.method(inner) == "setdefault" and len(inner.args) == 2:
                yield from self.changed_default(s, inner)
            case ast.Assign(targets=[ast.Subscript(value=ast.Call() as inner)]) \
                    | ast.AugAssign(target=ast.Subscript(value=ast.Call() as inner)) \
                    if self.checker.dicts.method(inner) == "setdefault" and len(inner.args) == 2:
                yield from self.changed_default(s, inner)
            case ast.If(test=ast.Compare() | ast.Call() as test) if self.checker.homes.changes_inside(test) \
                    and (isinstance(test, ast.Compare) or self.checker.type_of(test) == BOOL):
                name = self.temporary("test")
                yield placed(ast.Assign([_store(name)], test), test)
                yield placed(ast.If(_load(name), s.body, s.orelse), s)
            case ast.Return() if self.checker.homes.changes_inside(s.value) and self.checker.returns is not None:
                name = self.temporary("result")
                yield placed(ReturnValue(name, s.value), s)
                yield placed(ast.Return(_load(name)), s)
            case ast.With():
                yield from self.checker.closures.with_statement(s)
            case _:
                yield s

    def chained_assignment(self, s: ast.Assign) -> Iterator[ast.stmt]:
        """``a = b = value``"""
        value = s.value
        if not self.is_constant(value):
            name = self.temporary("value")
            yield placed(ast.Assign([_store(name)], value), s)
            value = _load(name)
        for target in s.targets:
            yield from self.statements(placed(ast.Assign([target], value), s))

    def unpack(self, target: ast.Tuple | ast.List, value: ast.expr, s: ast.stmt) -> Iterator[ast.stmt]:
        """``a, b = value``. Python computes all values before it assigns."""
        targets = target.elts
        star = next((i for i, t in enumerate(targets) if isinstance(t, ast.Starred)), None)
        if self.is_call(value, "divmod") and isinstance(value, ast.Call) and len(value.args) == 2 and not value.keywords:
            names: list[ast.expr] = []
            for arg in value.args:
                if self.is_constant(arg):
                    names.append(arg)
                    continue
                name = self.temporary("divided")
                yield placed(ast.Assign([_store(name)], arg), arg)
                names.append(_load(name))
            quotient, rest = ast.BinOp(names[0], ast.FloorDiv(), names[1]), ast.BinOp(names[0], ast.Mod(), names[1])
            value = placed(ast.Tuple([quotient, rest], ast.Load()), value)
        if isinstance(value, (ast.Tuple, ast.List)) and star is None:
            yield from self.unpack_values(targets, value.elts, s)
            return
        if isinstance(value, ast.Name) and self.checker.lookup(value.id) is not None:
            name = value.id
        elif star is None and self.checker.texts.method(value) == "split" and isinstance(value, ast.Call):
            name = self.temporary("values")
            split = value
            yield placed(Step(lambda: self.parts_of_text(name, split, len(targets))), s)
        else:
            name = self.temporary("values")
            yield placed(ast.Assign([_store(name)], value), s)
        variable = self.checker.lookup(name)
        if variable is None:
            self.give_up(targets)
            return
        t = without_none(variable.type)
        assert t is not None
        if star is not None:
            yield from self.unpack_star(targets, star, name, t, value, s)
            return
        parts: list[ast.expr]
        if isinstance(t, TupleType):
            parts = [ast.Attribute(_load(name), field, ast.Load()) for field, _ in t.fields]
        elif isinstance(t, ArrayType):
            parts = [ast.Subscript(_load(name), ast.Constant(i), ast.Load()) for i in range(min(t.count, 256))]
        elif isinstance(t, ListType):
            yield self.check_count(name, t, len(targets), ir.CompareKind.EQ, value)
            parts = [ast.Subscript(_load(name), ast.Constant(i), ast.Load()) for i in range(len(targets))]
        else:
            self.diag.error("SC0305", f"cannot unpack {t} into {len(targets)} names", s,
                            hint="tuples and lists can be unpacked")
            self.give_up(targets)
            return
        yield from self.assign_all(targets, [placed(part, value) for part in parts], s)

    def parts_of_text(self, name: str, value: ast.Call, count: int) -> ir.Stmt | None:
        """``a, b = text.split(":")``: more parts than names fail anyway."""
        parts = self.checker.texts.call(value, "split", count=count)
        return self.checker.new_variable(name, parts) if parts is not None else None

    def check_count(self, name: str, t: ValueType, count: int, kind: ir.CompareKind, node: ast.AST) -> ast.stmt:
        """Fails if a list has not as many items as there are names."""
        span = Span.of(node)
        text = f"this list needs {'exactly' if kind is ir.CompareKind.EQ else 'at least'} {count} items"
        variable = self.checker.lookup(name)
        items = self.checker.plain(ir.Local(name, variable.type if variable is not None else t, span))
        assert not isinstance(items, Literal)
        condition = ir.Compare(kind, ir.Length(items, span), ir.IntConst(count, U64, span), span)
        return placed(Step(lambda: ir.Require(condition, self.checker.fe.error_for(text), span)), node)

    def unpack_star(
        self, targets: Sequence[ast.expr], star: int, name: str, t: ValueType, value: ast.expr, s: ast.stmt,
    ) -> Iterator[ast.stmt]:
        """``first, *others, last = items``"""
        starred = targets[star]
        after = len(targets) - star - 1
        assert isinstance(starred, ast.Starred)
        size = len(t.fields) if isinstance(t, TupleType) else t.count if isinstance(t, ArrayType) else None
        if size is None and not isinstance(t, ListType):
            self.diag.error("SC0305", f"cannot unpack {t} into {len(targets)} names", s, hint="tuples and lists can be unpacked")
            self.give_up(targets)
            return
        if size is not None and size < len(targets):
            text = f"{size} values for {len(targets) - 1} names" if size < len(targets) - 1 else "nothing is left for `*`"
            self.diag.error("SC0306", text, s)
            self.give_up(targets)
            return
        if isinstance(t, ListType):
            yield self.check_count(name, t, len(targets) - 1, ir.CompareKind.GE, value)
        for i, target in enumerate(targets):
            place = i if i < star else i - len(targets)
            if i != star:
                item = ast.Subscript(_load(name), self.number(place), ast.Load())
                yield from self.statements(placed(ast.Assign([target], item), s))
            elif isinstance(t, TupleType):
                fields = t.fields[star:len(t.fields) - after]
                if len({kind for _, kind in fields}) != 1:
                    self.diag.error("SC0305", f"the values for `*{ast.unparse(starred.value)}` have different types", starred)
                    self.give_up(targets)
                    return
                values: list[ast.expr] = [ast.Attribute(_load(name), field, ast.Load()) for field, _ in fields]
                store = placed(ast.List(values, ast.Load()), s)
                kind, goal = ListType(fields[0][1], len(fields)), starred.value
                yield placed(Step(lambda: self.checker.first_or_new_value(goal, store, kind, Span.of(s))), s)
            else:
                rest = ast.Slice(self.number(star), self.number(-after) if after else None, None)
                yield from self.statements(placed(ast.Assign([starred.value], ast.Subscript(_load(name), rest, ast.Load())), s))

    @staticmethod
    def number(value: int) -> ast.expr:
        return ast.Constant(value) if value >= 0 else ast.UnaryOp(ast.USub(), ast.Constant(-value))

    def unpack_values(self, targets: Sequence[ast.expr], values: Sequence[ast.expr], s: ast.stmt) -> Iterator[ast.stmt]:
        """``a, b = x, y``"""
        is_direct = all(isinstance(t, ast.Name) for t in targets) and not any(
            isinstance(t, ast.Name) and t.id in names_in(value)
            for i, t in enumerate(targets) for value in values[i + 1:])
        if is_direct or len(targets) != len(values):
            yield from self.assign_all(targets, values, s)
            return
        kept: list[ast.expr] = []
        for target, value in zip(targets, values):
            if self.is_constant(value):
                kept.append(value)
                continue
            name = self.temporary("value")
            yield self.assignment(name, value, target)
            kept.append(placed(_load(name), value))
        yield from self.assign_all(targets, kept, s)

    def assignment(self, name: str, value: ast.expr, target: ast.expr) -> ast.stmt:
        """``name = value``, with the type of ``target`` if that exists: then
        ``value`` can be ``1 if a else 2``."""
        known = self.checker.quiet_value(target)
        t = known.type if known is not None else None
        store = placed(_store(name), value)
        return placed(Step(lambda: self.checker.first_or_new_value(store, value, t, Span.of(value))), value)

    def assign_all(self, targets: Sequence[ast.expr], values: Sequence[ast.expr], s: ast.stmt) -> Iterator[ast.stmt]:
        if len(targets) != len(values):
            self.diag.error("SC0306", f"{len(values)} values for {len(targets)} names", s)
            self.give_up(targets)
            return
        for target, value in zip(targets, values):
            yield from self.statements(placed(ast.Assign([target], value), s))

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
        yield placed(ast.Assign([_store(name)], ast.Constant(False)), s)
        yield from self.statements(loop)
        yield placed(ast.If(ast.UnaryOp(ast.Not(), _load(name)), s.orelse, []), s.orelse[0])

    # ---- loops ----

    def changed_default(self, s: ast.stmt, call: ast.Call) -> Iterator[ast.stmt]:
        """``items.setdefault(key, []).append(value)`` and
        ``items.setdefault(key, {})[other] = value`` change the value in the
        dict."""
        assert isinstance(call.func, ast.Attribute)
        items, (key, default) = call.func.value, call.args
        is_empty = any(self.is_call(default, name) for name in ("dict", "set", "list")) \
            and isinstance(default, ast.Call) and not default.args and not default.keywords
        simple = [items] if is_empty else [items, default]
        if isinstance(s, ast.Assign):
            # Python finds the value before it looks for the key.
            simple += [key, s.value]
            if any(ast.unparse(part) == ast.unparse(items) for part in ast.walk(s.value) if isinstance(part, ast.expr)):
                simple.append(call)
        if any(isinstance(part, (ast.Call, ast.NamedExpr)) for node in simple for part in ast.walk(node)):
            self.diag.error("SC0102", "`setdefault` needs a dict, key and values without calls here", call,
                            hint="use two statements: `if key not in items: items[key] = ...`")
            return
        t = self.checker.dicts.type_at(items)
        assert isinstance(t, DictType)
        name, key_type = self.temporary("key"), t.key

        def keep_key() -> ir.Stmt | None:
            value = self.checker.expect(key, key_type)
            return self.checker.new_variable(name, value) if value is not None else None

        yield placed(Step(keep_key), s)
        if self.checker.lookup(name) is None:
            return
        is_missing = ast.Compare(_load(name), [ast.NotIn()], [items])
        yield placed(ast.If(is_missing, [ast.Assign([ast.Subscript(items, _load(name), ast.Store())], default)], []), s)
        changed = deepcopy(s)
        found = ast.Subscript(items, _load(name), ast.Load())
        if isinstance(changed, (ast.Assign, ast.AugAssign)):
            target = changed.targets[0] if isinstance(changed, ast.Assign) else changed.target
            assert isinstance(target, ast.Subscript)
            target.value = found
        else:
            assert isinstance(changed, ast.Expr) and isinstance(changed.value, ast.Call)
            assert isinstance(changed.value.func, ast.Attribute)
            changed.value.func.value = found
        yield placed(changed, s)

    def for_loop(self, s: ast.For) -> Iterator[ast.stmt]:
        """Loops with ``zip``, a start for ``enumerate``, or several names."""
        target, source, counter = s.target, s.iter, None
        if self.is_call(source, "enumerate") and isinstance(source, ast.Call) and isinstance(target, ast.Tuple) \
                and len(target.elts) == 2 and isinstance(target.elts[0], ast.Name):
            start = self.start_of(source)
            if start is not None:
                if not isinstance(start, ast.Constant):
                    first = self.temporary("start")
                    yield placed(ast.Assign([_store(first)], start), start)
                    start = _load(first)
                raw = self.temporary("index")
                counted = ast.Assign([target.elts[0]], ast.BinOp(_load(raw), ast.Add(), start))
                plain = ast.Call(source.func, source.args[:1], [])
                loop = ast.For(ast.Tuple([_store(raw), target.elts[1]], ast.Store()), plain, [counted, *s.body], [])
                yield from self.for_loop(placed(loop, s))
                return
            if len(source.args) == 1 and not source.keywords:
                counter, target, source = target.elts[0], target.elts[1], source.args[0]
        if self.is_call(source, "zip") and isinstance(source, ast.Call):
            yield from self.zip_loop(s, target, source, counter)
        elif isinstance(target, (ast.Tuple, ast.List)) and not self.is_call(source, "enumerate"):
            item = self.temporary("item")
            body = [ast.Assign([target], _load(item)), *s.body]
            name: ast.expr = _store(item)
            if counter is not None:
                name = ast.Tuple([counter, name], ast.Store())
            yield placed(ast.For(name, s.iter, body, []), s)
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
            self.diag.error("SC0102", "zip needs one variable for each of its lists", s.target,
                            hint="for example: for name, amount in zip(names, amounts)")
            self.give_up([target])
            return
        if not all(self.checker.is_builtin(name) for name in ("range", "len", "min")):
            self.diag.error("SC0102", "zip needs the `range`, `len` and `min` of Python", call,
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
            same = placed(ast.List(arg.elts, ast.Load()), arg) if isinstance(arg, ast.Tuple) else arg
            yield placed(ast.Assign([_store(name)], same), arg)
            lists.append(placed(_load(name), arg))
        index = self.temporary("index")
        length = _call("len", lists[0])
        for items in lists[1:]:
            length = _call("min", length, _call("len", items))
        body: list[ast.stmt] = [ast.Assign([counter], _load(index))] if counter is not None else []
        body += [ast.Assign([name], ast.Subscript(items, _load(index), ast.Load())) for name, items in zip(names, lists)]
        before = len(self.checker.object_changes)
        yield placed(ast.For(_store(index), _call("range", length), [*body, *s.body], []), s)
        changes = [change for change, _ in self.checker.object_changes[before:]]
        for items in [*lists, *(source for source in sources if dicts.type_at(source) is not None)]:
            if any(self.checker.changes_list(change, items) for change in changes):
                self.diag.error("SC0420", f"`{ast.unparse(items)}` changes inside a loop over it with `zip`", call,
                                hint="collect the changes in a variable, and make them after the loop")

    # ---- match ----

    def match(self, s: ast.Match) -> Iterator[ast.stmt]:
        """``match`` as ``if``, ``elif`` and ``else``"""
        subject = s.subject
        if len(s.cases) > MAX_CASES:
            self.diag.error("SC0101", f"a `match` can have at most {MAX_CASES} cases", s,
                            hint="split it into functions, or use a list")
            return
        if not isinstance(subject, ast.Name):
            name = self.temporary("subject")
            yield placed(ast.Assign([_store(name)], subject), subject)
            subject = placed(_load(name), subject)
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
                body, test = [placed(ast.Assign([_store(pattern.name)], subject), pattern), *body], None
            else:
                found = self.pattern(pattern, subject)
                if found is None:
                    self.unsupported(pattern)
                    return
                test = None if isinstance(found, bool) else found
            if case.guard is None and test is not None:
                covered |= {ast.unparse(p) for p in self.values(pattern)}
            if case.guard is not None:
                test = case.guard if test is None else ast.BoolOp(ast.And(), [test, case.guard])
            tests.append(test)
            bodies.append(body)
        if None not in tests and self.is_everything(t, covered) and s.cases[-1].guard is None:
            tests[-1] = None  # what is left is always the last case
        else_: list[ast.stmt] = []
        for test, body, case in reversed(list(zip(tests, bodies, s.cases))):
            else_ = body if test is None else [placed(ast.If(test, body, else_), case.pattern)]
        if tests[0] is None:
            else_ = [placed(ast.If(ast.Constant(True), else_, []), s)]  # a block of its own
        yield from else_

    def unsupported(self, pattern: ast.pattern) -> None:
        self.diag.error("SC0102", f"the pattern `{ast.unparse(pattern)}` is not supported", pattern,
                        hint="supported: numbers, text, Enum variants, None, `a | b`, a name, and `_`")

    def pattern(self, pattern: ast.pattern, subject: ast.expr) -> ast.expr | bool | None:
        """The condition for a pattern. True: it always matches."""
        match pattern:
            case ast.MatchValue():
                return placed(ast.Compare(subject, [ast.Eq()], [pattern.value]), pattern)
            case ast.MatchSingleton(value=None):
                return placed(ast.Compare(subject, [ast.Is()], [ast.Constant(None)]), pattern)
            case ast.MatchSingleton():
                return subject if pattern.value else placed(ast.UnaryOp(ast.Not(), subject), pattern)
            case ast.MatchAs(pattern=None, name=None):
                return True
            case ast.MatchOr():
                tests: list[ast.expr] = []
                for part in pattern.patterns:
                    test = self.pattern(part, subject)
                    if test is None or isinstance(test, bool):
                        return test
                    tests.append(test)
                return placed(ast.BoolOp(ast.Or(), tests), pattern)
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
            item = placed(_load(name), source)
            generators = [ast.comprehension(_store(name), source, [], 0)]
        body: ast.stmt = Step(lambda: step(item))
        inner: list[ast.stmt] = [body]
        for generator in reversed(generators):
            for condition in reversed(generator.ifs):
                inner = [ast.If(condition, inner, [])]
            body = ast.For(generator.target, generator.iter, inner, [])
            inner = [body, Step(after_loop)] if after_loop is not None else [body]
        errors, statement = len(self.diag.items), checker.statement
        found = checker.block([placed(body, source)])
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
        source.generators[0].iter = ast.Constant(None)
        for name in taken:
            source = _Renamed(name, self.temporary(name)).visit(source)
        source.generators[0].iter = first
        return source

    def aggregate(self, name: str, node: ast.Call) -> ir.Expr | None:
        """``sum``, ``min``, ``max``, ``any`` and ``all`` of many values"""
        allowed = {k.arg: k.value for k in node.keywords if name in ("min", "max") and k.arg in ("default", "key")}
        default, key = allowed.get("default"), allowed.get("key")
        if len(node.args) != 1 or len(node.keywords) != len(allowed):
            self.diag.error("SC0409", f"{name}(...) takes one list, or `... for item in items`", node,
                            hint=f"for example: {name}(item.amount for item in items)" if name in ("sum", "min", "max")
                            else f"for example: {name}(item.amount > 0 for item in items)")
            return None
        source = node.args[0]
        if name in ("any", "all"):
            return self.any_or_all(name, source, node)
        if key is not None:
            source = self.checker.dicts.as_list(source)
            return self.best(name, source, key, default, node)
        return self.sum(source, node) if name == "sum" else self.smallest(name, source, default, node)

    def sum(self, source: ast.expr, node: ast.Call) -> ir.Expr | None:
        span, total = Span.of(node), self.temporary("sum")
        found: list[IntType] = []

        def add(item: ast.expr) -> ir.Stmt | None:
            value = self.integer(item) if not self.checker.is_untyped(item) else self.checker.expect(item, U64)
            if value is None:
                return None
            if isinstance(value.type, BoolType):  # counts how often it is True
                found.append(U64)
                one = ir.BinOp(ir.BinOpKind.ADD, ir.Local(total, U64, span), ir.IntConst(1, U64, span), U64, span)
                return ir.If(value, [ir.Assign(ir.Local(total, U64, span), one, span)], [], span)
            assert isinstance(value.type, IntType)
            found.append(value.type)
            target = ir.Local(total, value.type, span)
            return ir.Assign(target, ir.BinOp(ir.BinOpKind.ADD, target, value, value.type, span), span)

        steps = self.looped(source, add)
        if steps is None or not found:
            return None
        t = found[0]
        return ir.Compute([ir.Let(total, t, ir.IntConst(0, t, span), span), *steps], ir.Local(total, t, span), t, span)

    def integer(self, item: ast.expr) -> ir.Expr | None:
        """An item to add or compare: an integer, or True or False."""
        typed = self.checker.expr(item)
        if typed is None:
            return None
        if isinstance(typed, Literal):
            return self.checker.expect(item, I64 if isinstance(item, ast.UnaryOp) else U64)
        value = self.checker.plain(typed)
        assert not isinstance(value, Literal)
        if not isinstance(value.type, (IntType, BoolType)):
            self.diag.error("SC0305", f"this needs integers, not {value.type}", item)
            return None
        return value

    def smallest(self, name: str, source: ast.expr, default: ast.expr | None, node: ast.Call) -> ir.Expr | None:
        """``min`` or ``max``; without items, ``default``, or it fails."""
        span, best, item_name = Span.of(node), self.temporary("best"), self.temporary("value")
        found: list[ValueType] = []
        if default is not None and not is_simple(default):
            self.diag.error("SC0409", "`default` must be a simple value", default, hint="assign it to a variable first")
            return None

        def compare(item: ast.expr) -> ir.Stmt | None:
            typed = self.checker.expr(item)
            value = self.integer(item) if isinstance(typed, Literal) else \
                self.checker.plain(typed) if typed is not None else None
            if value is None or isinstance(value, Literal):
                return None
            if not has_order(value.type):
                self.diag.error("SC0305", f"`{name}` needs numbers, text or addresses, not {value.type}", item,
                                hint=f"say what to compare: `{name}(items, key=lambda item: item.price)`")
                return None
            t = value.type
            found.append(t)
            target, new = ir.Local(best, OptionType(t), span), ir.Local(item_name, t, span)
            kind = ir.CompareKind.LT if name == "min" else ir.CompareKind.GT
            better = ir.Compare(kind, new, ir.Unwrap(target, t, span), span)
            is_first = ir.IsNone(target, span)
            keep = ir.If(ir.BoolOp("or", [is_first, better], span), [ir.Assign(target, ir.Some(new, OptionType(t), span), span)],
                         [], span)
            return ir.If(ir.BoolConst(True, span), [ir.Let(item_name, t, value, span), keep], [], span)

        steps = self.looped(source, compare)
        if steps is None or not found:
            return None
        t = found[0]
        result = ir.Local(best, OptionType(t), span)
        value: ir.Expr = ir.NotEmpty(result, t, span)
        if default is not None:
            other = self.checker.expect(default, t)
            if other is None:
                return None
            value = ir.IfExpr(ir.IsNone(result, span), other, ir.Unwrap(result, t, span), t, span)
        start = ir.Let(best, OptionType(t), ir.NoneConst(OptionType(t), span), span)
        return ir.Compute([start, *steps], value, t, span)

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
            made = ast.ListComp(source.elt, source.generators) if isinstance(source, ast.GeneratorExp) else source
            step = checker.assign(placed(_store(kept), source), placed(made, source), None, span)
            if step is None:
                return None
            steps.append(step)
            items = placed(_load(kept), source)
        best_key, best_index, index = self.temporary("best"), self.temporary("place"), self.temporary("index")
        found: list[ValueType] = []

        def compare(item: ast.expr) -> ir.Stmt | None:
            value = checker.closures.apply(key, [item], node)
            typed = checker.coerce(value, U64 if value.value >= 0 else I64, item) if isinstance(value, Literal) else value
            if typed is None:
                return None
            plain = checker.plain(typed)
            assert not isinstance(plain, Literal)
            t = plain.type
            if not has_order(t):
                self.diag.error("SC0305", f"the key must be a number, text or an address, not {t}", key)
                return None
            found.append(t)
            target, new = ir.Local(best_key, OptionType(t), span), ir.Local(f"{best_key}_new", t, span)
            kind = ir.CompareKind.LT if name == "min" else ir.CompareKind.GT
            better = ir.Compare(kind, new, ir.Unwrap(target, t, span), span)
            place = ir.Local(best_index, OptionType(U64), span)
            keep = ir.If(ir.BoolOp("or", [ir.IsNone(target, span), better], span), [
                ir.Assign(target, ir.Some(new, OptionType(t), span), span),
                ir.Assign(place, ir.Some(ir.Local(index, U64, span), OptionType(U64), span), span)], [], span)
            return ir.If(ir.BoolConst(True, span), [ir.Let(f"{best_key}_new", t, plain, span), keep], [], span)

        before = len(checker.object_changes)
        loop = self.with_indexes(items, index, compare, node)
        if loop is None or not found or not self.is_unchanged(items, before, key):
            return None
        steps += [self.none(best_key, found[0], span), self.none(best_index, U64, span), *loop]
        return self.item_at(items, steps, best_index, default, node)

    @staticmethod
    def none(name: str, t: ValueType, span: Span) -> ir.Stmt:
        return ir.Let(name, OptionType(t), ir.NoneConst(OptionType(t), span), span)

    def with_indexes(
        self, items: ast.expr, index: str, step: Callable[[ast.expr], ir.Stmt | None], node: ast.AST,
    ) -> list[ir.Stmt] | None:
        """Runs ``step`` for each item, with its index in a variable."""
        checker, item = self.checker, self.temporary("item")
        body = Step(lambda: step(placed(_load(item), items)))
        target = ast.Tuple([_store(index), _store(item)], ast.Store())
        errors, statement = len(self.diag.items), checker.statement
        found = checker.block([placed(ast.For(target, _call("enumerate", items), [body], []), node)])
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
        known = ir.Local(place, OptionType(U64), span)
        if default is None:
            result: ir.Expr = ir.Index(base, ir.NotEmpty(known, U64, span), t, span)
        else:
            kind = OptionType(t) if isinstance(default, ast.Constant) and default.value is None and not isinstance(t, OptionType) \
                else t
            other = checker.expect(default, kind)
            if other is None:
                return None
            item: ir.Expr = ir.Index(base, ir.Unwrap(known, U64, span), t, span)
            item = ir.Some(item, kind, span) if isinstance(kind, OptionType) and kind != t else item
            result = ir.IfExpr(ir.IsNone(known, span), other, item, kind, span)
        return ir.Compute(steps, result, result.type, span)

    def next(self, node: ast.Call) -> ir.Expr | None:
        """``next(item for item in items if condition)``, or a default."""
        source = node.args[0] if node.args else None
        if not isinstance(source, ast.GeneratorExp) or len(node.args) > 2 or node.keywords or len(source.generators) != 1:
            self.diag.error("SC0409", "next(...) takes `... for item in items if ...`, and what to use if there is none", node,
                            hint="for example: next((p for p in polls if p.id == id), None)")
            return None
        default = node.args[1] if len(node.args) == 2 else None
        if default is not None and not is_simple(default):
            self.diag.error("SC0409", "the default must be a simple value", default, hint="assign it to a variable first")
            return None
        generator = source.generators[0]
        is_item = isinstance(source.elt, ast.Name) and isinstance(generator.target, ast.Name) \
            and source.elt.id == generator.target.id
        items = self.checker.quiet_value(generator.iter)
        if is_item and items is not None and isinstance(items.type, (ListType, ArrayType)):
            return self.first_item(source, default, node)
        return self.first_value(source, default, node)

    def leave_loop(self) -> ir.Stmt:
        breaks = self.checker.breaks
        breaks[-1] = breaks[-1].merge(self.checker.flow)
        return ir.Break(Span(1, 0, 1, 1))

    def first_item(self, source: ast.GeneratorExp, default: ast.expr | None, node: ast.Call) -> ir.Expr | None:
        """The result is the item of the list, as in Python."""
        span, checker = Span.of(node), self.checker
        generator = self.with_own_names(source).generators[0]
        index, place = self.temporary("index"), self.temporary("place")

        def keep() -> ir.Stmt | None:
            found = ir.Some(ir.Local(index, U64, span), OptionType(U64), span)
            leave = self.leave_loop()
            return ir.If(ir.BoolConst(True, span), [ir.Assign(ir.Local(place, OptionType(U64), span), found, span), leave], [], span)

        body: ast.stmt = Step(keep)
        for condition in reversed(generator.ifs):
            body = ast.If(condition, [body], [])
        target = ast.Tuple([_store(index), generator.target], ast.Store())
        errors, statement, before = len(self.diag.items), checker.statement, len(checker.object_changes)
        loop = checker.block([placed(ast.For(target, _call("enumerate", generator.iter), [body], []), node)])
        checker.statement = statement
        if len(self.diag.items) != errors or not self.is_unchanged(generator.iter, before, node):
            return None
        return self.item_at(generator.iter, [self.none(place, U64, span), *loop], place, default, node)

    def first_value(self, source: ast.GeneratorExp, default: ast.expr | None, node: ast.Call) -> ir.Expr | None:
        span, name = Span.of(node), self.temporary("first")
        types: list[ValueType] = []

        def keep(item: ast.expr) -> ir.Stmt | None:
            typed = self.checker.expr(item)
            value = self.checker.expect(item, U64) if isinstance(typed, Literal) else typed
            if value is None or not self.is_new(value, item):
                return None
            types.append(value.type)
            target = ir.Local(name, OptionType(value.type), span)
            store = ir.Assign(target, ir.Some(value, OptionType(value.type), span), span)
            return ir.If(ir.BoolConst(True, span), [store, self.leave_loop()], [], span)

        loop = self.looped(source, keep)
        if loop is None or not types:
            return None
        t = types[0]
        steps = [self.none(name, t, span), *loop]
        known = ir.Local(name, OptionType(t), span)
        if default is None:
            return ir.Compute(steps, ir.NotEmpty(known, t, span), t, span)
        if isinstance(default, ast.Constant) and default.value is None and not isinstance(t, OptionType):
            return ir.Compute(steps, known, known.type, span)
        other = self.checker.expect(default, t)
        if other is None:
            return None
        return ir.Compute(steps, ir.IfExpr(ir.IsNone(known, span), other, ir.Unwrap(known, t, span), t, span), t, span)

    def any_or_all(self, name: str, source: ast.expr, node: ast.Call) -> ir.Expr | None:
        """Stops at the first item that decides."""
        span, result, is_any = Span.of(node), self.temporary(name), name == "any"
        target = ir.Local(result, BOOL, span)

        def test(item: ast.expr) -> ir.Stmt | None:
            value = self.checker.condition(item)
            if value is None:
                return None
            breaks = self.checker.breaks
            breaks[-1] = breaks[-1].merge(self.checker.flow)
            decides = value if is_any else ir.Not(value, span)
            return ir.If(decides, [ir.Assign(target, ir.BoolConst(is_any, span), span), ir.Break(span)], [], span)

        def leave() -> ir.Stmt:
            """Also ends the loop around the one that has decided."""
            breaks = self.checker.breaks
            breaks[-1] = breaks[-1].merge(self.checker.flow)
            return ir.If(target if is_any else ir.Not(target, span), [ir.Break(span)], [], span)

        steps = self.looped(source, test, leave)
        if steps is None:
            return None
        return ir.Compute([ir.Let(result, BOOL, ir.BoolConst(not is_any, span), span), *steps], target, BOOL, span)

    def smaller(self, name: str, first: ir.Expr, second: ir.Expr, span: Span) -> ir.Expr:
        """``min(a, b)`` and ``max(a, b)`` of text, addresses or tuples. The
        first one wins if they are equal."""
        names = self.temporary("first"), self.temporary("second")
        steps: list[ir.Stmt] = [ir.Let(n, value.type, value, span) for n, value in zip(names, (first, second))]
        a, b = ir.Local(names[0], first.type, span), ir.Local(names[1], first.type, span)
        is_second = ir.Compare(ir.CompareKind.LT if name == "min" else ir.CompareKind.GT, b, a, span)
        return ir.Compute(steps, ir.IfExpr(is_second, b, a, first.type, span), first.type, span)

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
            if self.is_call(source, "range"):
                numbers = [self.checker.constant_number(arg) for arg in source.args]
                known = [number for number in numbers if number is not None]
                is_valid = 1 <= len(known) == len(numbers) <= 3 and (len(known) < 3 or known[2] != 0)
                return len(range(*known)) if is_valid else None
            if self.is_call(source, "zip"):
                counts = [self.exact_rounds(arg) for arg in source.args]
                sizes = [count for count in counts if count is not None]
                return min(sizes) if sizes and len(sizes) == len(counts) else None
            is_same_length = any(self.is_call(source, name) for name in ("enumerate", "reversed"))
            return self.exact_rounds(source.args[0]) if is_same_length and source.args else None
        items = self.checker.quiet_value(source)
        return items.type.count if items is not None and isinstance(items.type, ArrayType) else None

    def exact_comprehension(self, node: ast.ListComp, t: ArrayType) -> ir.Expr | None:
        """``[value for i in range(3)]`` as a list of exactly three items."""
        span, checker = Span.of(node), self.checker
        count = self.exact_count(node)
        if count != t.count:
            found = "its number of items is only known when it runs" if count is None else f"it gives {count} items"
            self.diag.error("SC0305", f"a comprehension cannot give {t}", node,
                            hint=f"{found}; use `Max(...)` instead of `Exactly(...)`")
            return None
        name, position = self.temporary("list"), self.temporary("position")
        target, index = ir.Local(name, t, span), ir.Local(position, U64, span)

        def put(item: ast.expr) -> ir.Stmt | None:
            value = checker.expect(item, t.item)
            if value is None or not self.is_new(value, item):
                return None
            following = ir.BinOp(ir.BinOpKind.ADD, index, ir.IntConst(1, U64, span), U64, span)
            steps: list[ir.Stmt] = [ir.Assign(ir.Index(target, index, t.item, span), value, span), ir.Assign(index, following, span)]
            return ir.If(ir.BoolConst(True, span), steps, [], span)

        steps = self.looped(node, put)
        if steps is None:
            return None
        start: list[ir.Stmt] = [ir.Let(name, t, ir.Zero(t, span), span), ir.Let(position, U64, ir.IntConst(0, U64, span), span)]
        return ir.Compute([*start, *steps], target, t, span)

    def bytes_value(self, item: ast.expr) -> ir.Expr | None:
        value = self.checker.known(item)
        if value is None or (isinstance(value.type, (ListType, ArrayType)) and value.type.is_bytes):
            return value
        self.diag.error("SC0305", f"expected bytes, found {value.type}", item)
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
        t = ListType(U8, sum(sizes), is_bytes=True)
        target = ir.Local(name, t, span)
        steps: list[ir.Stmt] = [ir.Let(name, t, ir.Zero(t, span), span)]
        steps += [ir.Extend(target, part, span) for part in parts]
        return ir.Compute(steps, target, t, span)

    def is_bytes_join(self, node: ast.Call) -> bool:
        separator = node.func.value if isinstance(node.func, ast.Attribute) else None
        return isinstance(separator, ast.Constant) and isinstance(separator.value, bytes)

    def joined_bytes(self, node: ast.Call) -> ir.Expr | None:
        """``b"".join(parts)``"""
        separator = node.func.value if isinstance(node.func, ast.Attribute) else None
        source = node.args[0] if len(node.args) == 1 and not node.keywords else None
        if source is None or not isinstance(separator, ast.Constant) or separator.value != b"":
            self.diag.error("SC0409", "only `b\"\".join(parts)` works for bytes", node,
                            hint="add what is between the parts with `+=` in a loop")
            return None
        if isinstance(source, (ast.List, ast.Tuple)):
            return self.joined_parts(source, node)
        is_made = isinstance(source, (ast.GeneratorExp, ast.ListComp))
        count = self.most_items(source) if isinstance(source, (ast.GeneratorExp, ast.ListComp)) else self.room_of(source)
        if count is None:
            self.diag.error("SC0307", "the size of these bytes is not known", source,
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
            found.append(ListType(U8, most * size, is_bytes=True))
            return ir.Extend(ir.Local(name, found[0], span), value, span)

        steps = self.looped(source, add)
        if steps is None or not found:
            return None
        t = found[0]
        return ir.Compute([ir.Let(name, t, ir.Zero(t, span), span), *steps], ir.Local(name, t, span), t, span)

    def comprehension(
        self, node: ast.ListComp | ast.GeneratorExp, t: ListType | None, limit: int = 0, is_filter: bool = False,
    ) -> ir.Expr | None:
        """``[value for item in items if condition]``. Without ``t``, the
        first look at ``value`` gives its type, for up to ``limit`` items."""
        span, name = Span.of(node), self.temporary("list")
        found: list[ListType] = [t] if t is not None else []

        def append(item: ast.expr) -> ir.Stmt | None:
            value = self.checker.expect(item, found[0].item) if found else self.checker.value(item)
            if value is None or not (is_filter or self.is_new(value, item)):
                return None
            if not found:
                found.append(ListType(value.type, limit))
            return ir.Append(ir.Local(name, found[0], span), value, span)

        steps = self.looped(node, append)
        if steps is None or not found:
            return None
        t = found[0]
        return ir.Compute([ir.Let(name, t, ir.ListNew(t, [], span), span), *steps], ir.Local(name, t, span), t, span)

    def is_computed(self, source: ast.expr) -> bool:
        """True for a call that is not `range` and the like."""
        is_special = isinstance(source, ast.Call) and isinstance(source.func, ast.Name) \
            and source.func.id in ("range", "zip", "enumerate", "reversed") and self.checker.is_builtin(source.func.id)
        return not is_simple(source) and not is_special

    def comprehension_of_result(self, node: ast.ListComp) -> ir.Expr | None:
        """``[f(x) for x in make()]``: the type of the source is known after
        looking at it once."""
        generator, name = node.generators[0], self.temporary("source")
        step = self.checker.assign(placed(_store(name), generator.iter), generator.iter, None, Span.of(generator.iter))
        if step is None:
            return None
        source = placed(_load(name), generator.iter)
        again = placed(ast.ListComp(node.elt, [ast.comprehension(generator.target, source, generator.ifs, 0)]), node)
        result = self.checker.expr(again)
        if not isinstance(result, ir.Compute):
            return None
        return ir.Compute([step, *result.stmts], result.result, result.type, result.span)

    def most_items(self, node: ast.ListComp | ast.GeneratorExp | ast.SetComp | ast.DictComp) -> int | None:
        """How many items a comprehension can give, if its source says so."""
        rooms = [self.most_rounds(generator.iter) for generator in node.generators]
        known = [room for room in rooms if room is not None]
        return prod(known) if len(known) == len(rooms) else None

    def most_rounds(self, steps: ast.expr) -> int | None:
        """How often a loop over ``steps`` can run."""
        if isinstance(steps, (ast.Tuple, ast.List)):
            return max(len(steps.elts), 1)
        if self.is_call(steps, "range") and isinstance(steps, ast.Call) and 0 < len(steps.args) <= 3 and not steps.keywords:
            numbers = [self.checker.constant_number(arg) for arg in steps.args]
            known = [number for number in numbers if number is not None]
            is_known = len(known) == len(numbers) and (len(known) < 3 or known[2] != 0)
            return max(len(range(*known)), 1) if is_known else None
        return self.room_of(steps)

    def room_of(self, source: ast.expr) -> int | None:
        """The most items of a source of a loop."""
        if any(self.is_call(source, name) for name in ("reversed", "enumerate", "zip")) and isinstance(source, ast.Call):
            rooms = [self.room_of(arg) for arg in (source.args if self.is_call(source, "zip") else source.args[:1])]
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
            step = checker.assign(placed(_store(name), operand), operand, None, Span.of(operand))
            if step is None:
                return None
            steps.append(step)
            operands.append(placed(_load(name), operand))
        errors = len(self.diag.items)
        again = placed(ast.Compare(operands[0], node.ops, [operands[1], node.comparators[1]]), node)
        result = checker.compare(again)
        for i, error in enumerate(self.diag.items[errors:], errors):
            for new, old in zip(operands, (node.left, node.comparators[0])):
                if error.hint is not None:
                    error = replace(error, hint=error.hint.replace(ast.unparse(new), ast.unparse(old)))
            self.diag.items[i] = error
        if result is None or isinstance(result, Literal):
            return None
        return ir.Compute(steps, result, BOOL, Span.of(node))

    def is_new(self, value: ir.Expr, node: ast.expr) -> bool:
        """An error if the new list would share an item with another place."""
        if not self.checker.is_shared_part(value):
            return True
        self.diag.error("SC0411", f"`{ast.unparse(node)}` would be the same object in two lists", node,
                        hint=f"store a copy: `deepcopy({ast.unparse(node)})`")
        return False

    def joined(self, node: ast.BinOp, t: ListType) -> ir.Expr | None:
        """``left + right`` as a ``t``. It fails if there are too many items."""
        parts = [self.checker.extension(t, side) for side in (node.left, node.right)]
        checked = [part for part in parts if part is not None]
        return self.together(checked, t, node) if len(checked) == len(parts) else None

    def concatenated(self, left: ir.Expr, right: ir.Expr, node: ast.AST) -> ir.Expr | None:
        """The same without a type to fit: there is room for everything."""
        assert isinstance(left.type, (ListType, ArrayType)) and isinstance(right.type, (ListType, ArrayType))
        sizes = [t.max if isinstance(t, ListType) else t.count for t in (left.type, right.type)]
        if left.type.item != right.type.item:
            self.diag.error("SC0302", f"cannot combine {left.type} and {right.type} in `+`", node)
            return None
        return self.together([left, right], ListType(left.type.item, sum(sizes), left.type.is_bytes), node)

    def together(self, parts: list[ir.Expr], t: ListType, node: ast.AST) -> ir.Expr | None:
        span, name = Span.of(node), self.temporary("list")
        if is_mutable(t.item):
            self.diag.error("SC0102", f"`+` does not work with lists of {t.item}", node,
                            hint="use `items.append(...)`, with a `deepcopy(...)` of what is stored elsewhere")
            return None
        for part in parts:
            if isinstance(part.type, (ListType, ArrayType)) and part.type.is_bytes != t.is_bytes:
                self.diag.error("SC0302", "cannot combine a list and bytes in `+`", node)
                return None
        target = ir.Local(name, t, span)
        steps: list[ir.Stmt] = [ir.Let(name, t, ir.ListNew(t, [], span), span)]
        steps += [ir.Extend(target, part, span) for part in parts]
        return ir.Compute(steps, target, t, span)

    def repeated(self, node: ast.BinOp) -> ast.List | None:
        """``[0] * 8`` with all its items. None if ``node`` is something else."""
        items, count = (node.left, node.right) if isinstance(node.left, ast.List) else (node.right, node.left)
        if not isinstance(node.op, ast.Mult) or not isinstance(items, ast.List):
            return None
        times = self.checker.constant_number(count)
        if times is None or not 0 <= times * len(items.elts) <= MAX_REPEATED or not all(map(is_simple, items.elts)):
            return None
        return placed(ast.List(items.elts * times, ast.Load()), node)

    def listed(self, node: ast.Call) -> ast.expr | None:
        """``list(items)`` as ``[item for item in items]``"""
        if len(node.args) != 1 or node.keywords:
            self.diag.error("SC0409", "list(...) takes one list, range or `... for item in items`", node,
                            hint="an empty list is `[]`, with a type: `items: Annotated[list[u64], Max(10)] = []`")
            return None
        source = node.args[0]
        if isinstance(source, (ast.GeneratorExp, ast.ListComp)):
            return placed(ast.ListComp(source.elt, source.generators), node)
        name = self.temporary("item")
        return placed(ast.ListComp(_load(name), [ast.comprehension(_store(name), source, [], 0)]), node)

    def is_unchanged(self, items: ast.expr, before: int, node: ast.AST) -> bool:
        """False, with an error, if a function that got the items one by one
        has added or removed some."""
        changes = [change for change, _ in self.checker.object_changes[before:]]
        if not any(self.checker.changes_list(change, items) for change in changes):
            return True
        self.diag.error("SC0420", f"`{ast.unparse(items)}` changes while its items are compared", node,
                        hint="use a function that only reads")
        return False

    def keys(self, items: ast.expr, t: ListType | ArrayType, key: ast.expr, node: ast.AST) -> ir.Compute | None:
        """A list with the ``key`` of each item. Python also computes all of
        them before it sorts."""
        span, name = Span.of(node), self.temporary("keys")
        room = t.max if isinstance(t, ListType) else t.count
        found: list[ListType] = []

        def append(item: ast.expr) -> ir.Stmt | None:
            typed = self.checker.closures.apply(key, [item], item)
            value = self.checker.coerce(typed, U64 if typed.value >= 0 else I64, item) if isinstance(typed, Literal) else typed
            if value is None:
                return None
            if not has_order(value.type):
                self.diag.error("SC0305", f"the key must be a number, text or an address, not {value.type}", key,
                                hint="to sort by two values, sort by the second one first, then by the first one")
                return None
            found.append(ListType(value.type, room))
            return ir.Append(ir.Local(name, found[0], span), value, span)

        before = len(self.checker.object_changes)
        steps = self.looped(items, append)
        if steps is None or not found or not self.is_unchanged(items, before, key):
            return None
        start = ir.Let(name, found[0], ir.ListNew(found[0], [], span), span)
        return ir.Compute([start, *steps], ir.Local(name, found[0], span), found[0], span)

    def sorted(self, node: ast.Call, t: ListType | None) -> ir.Expr | None:
        """``sorted(items)``"""
        order = self.sort_order(node, 1)
        if order is None:
            return None
        descending, key = order
        source = self.checker.dicts.as_list(node.args[0])
        value: ir.Expr | None
        limit = self.most_items(source) if isinstance(source, (ast.GeneratorExp, ast.ListComp)) else None
        if isinstance(source, (ast.GeneratorExp, ast.ListComp)) and (t is not None or limit is not None):
            value = self.comprehension(source, t, limit or 0)
        else:
            value = self.checker.known(source)
        if value is None:
            return None
        found = value.type
        if not isinstance(found, (ListType, ArrayType)) or (key is None and not self.can_sort(found, node)):
            if not isinstance(found, (ListType, ArrayType)):
                self.diag.error("SC0305", f"sorted(...) needs a list, not {found}", source)
            return None
        span, name = Span.of(node), self.temporary("sorted")
        target = ir.Local(name, found, span)
        if key is None:
            return ir.Compute([ir.Let(name, found, value, span), self.sort(target, descending, span)], target, found, span)
        if is_mutable(found.item) and not self.is_new(value, source):
            return None
        variable = self.checker.new_variable(name, value)
        keys = self.keys(placed(_load(name), source), found, key, node)
        self.checker.scopes[-1].pop(name)
        if keys is None:
            return None
        steps = [variable, *keys.stmts, self.sort(target, descending, span, keys.result)]
        return ir.Compute(steps, target, found, span)

    def can_sort(self, t: ListType | ArrayType, node: ast.AST) -> bool:
        if has_order(t.item) and not t.is_bytes:
            return True
        self.diag.error("SC0302", f"items of {t} cannot be sorted", node,
                        hint="lists of numbers, addresses and text can; keep a list of structs in order with `insert`")
        return False

    @staticmethod
    def sort(items: ir.Expr, is_descending: bool | ir.Expr, span: Span, keys: ir.Expr | None = None) -> ir.Stmt:
        if isinstance(is_descending, bool):
            return ir.Sort(items, is_descending, span, keys)
        return ir.If(is_descending, [ir.Sort(items, True, span, keys)], [ir.Sort(items, False, span, keys)], span)

    def sort_order(self, call: ast.Call, arguments: int) -> tuple[bool | ir.Expr, ast.expr | None] | None:
        """``reverse=True`` and ``key=...`` of ``sorted`` and ``sort``. None
        after an error."""
        given = {keyword.arg: keyword.value for keyword in call.keywords}
        reverse = given.get("reverse", ast.Constant(False))
        value: bool | ir.Expr | None
        if isinstance(reverse, ast.Constant):
            value = reverse.value if isinstance(reverse.value, bool) else None
        else:
            value = self.checker.bool_expr(reverse)
            if value is None:
                return None
        if len(call.args) != arguments or not given.keys() <= {"reverse", "key"} or value is None:
            self.diag.error("SC0409", f"`{ast.unparse(call.func)}` takes only `key=...` and `reverse=True`", call,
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
            self.diag.error("SC0305", "there is nothing in this list", node)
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
        items = [self.checker.coerce(value, t, item) for value, item in zip(known, node.elts)]
        checked = [item for item in items if item is not None]
        return ir.ListNew(ArrayType(t, len(items)), checked, Span.of(node)) if len(checked) == len(items) else None
