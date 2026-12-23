"""``dict`` and ``set``: literals, methods, operators and loops."""

from __future__ import annotations

import ast
from dataclasses import replace
from typing import TYPE_CHECKING

from . import ir
from .diagnostics import Span
from .idioms import is_simple, placed
from .typed import is_hashable, is_mutable, without_none
from .types import ArrayType, BOOL, DictType, OptionType, SetType, ValueType

if TYPE_CHECKING:
    from .body import BodyChecker, Variable
    from .homes import Home

Collection = DictType | SetType

_DICT_METHODS: dict[str, tuple[list[str], list[str]]] = {
    "get": (["key"], ["default"]), "pop": (["key"], ["default"]), "popitem": ([], []), "setdefault": (["key", "default"], []),
    "update": (["other"], []), "clear": ([], []), "copy": ([], []), "keys": ([], []), "values": ([], []), "items": ([], []),
}
"""Methods of a dict: parameters that are needed, and others. Python accepts
none of them by name."""
_SET_METHODS: dict[str, tuple[list[str], list[str]]] = {
    "add": (["item"], []), "remove": (["item"], []), "discard": (["item"], []), "pop": ([], []), "clear": ([], []),
    "copy": ([], []), "update": (["other"], []), "union": (["other"], []), "intersection": (["other"], []),
    "difference": (["other"], []), "symmetric_difference": (["other"], []), "issubset": (["other"], []),
    "issuperset": (["other"], []), "isdisjoint": (["other"], []), "intersection_update": (["other"], []),
    "difference_update": (["other"], []), "symmetric_difference_update": (["other"], []),
}
_CHANGES: dict[type[ast.operator], str] = {
    ast.BitOr: "update", ast.BitAnd: "keep", ast.Sub: "drop_all", ast.BitXor: "toggle",
}
"""What an operator does in place, as a method of the runtime."""
_UPDATES = {
    "update": "update", "intersection_update": "keep", "difference_update": "drop_all",
    "symmetric_difference_update": "toggle",
}
_OPERATORS: dict[str, ast.operator] = {
    "union": ast.BitOr(), "intersection": ast.BitAnd(), "difference": ast.Sub(), "symmetric_difference": ast.BitXor(),
}
_COMPARISONS: dict[str, ast.cmpop] = {"issubset": ast.LtE(), "issuperset": ast.GtE()}
_SUBSET = {
    ir.CompareKind.LE: ("is_subset", False), ir.CompareKind.LT: ("is_proper_subset", False),
    ir.CompareKind.GE: ("is_subset", True), ir.CompareKind.GT: ("is_proper_subset", True),
}
"""Method of the runtime for a comparison, and whether the sides change places."""


def same_content(a: ValueType, b: ValueType) -> bool:
    """True for two dicts or sets that only differ in their ``Max``."""
    if isinstance(a, DictType) and isinstance(b, DictType):
        return (a.key, a.value) == (b.key, b.value)
    return isinstance(a, SetType) and isinstance(b, SetType) and a.item == b.item


class Dicts:
    """The dicts and sets of one body."""

    def __init__(self, checker: BodyChecker) -> None:
        self.checker = checker
        self.idioms = checker.idioms
        self.diag = checker.diag

    # ---- what is one -------------------------------------------------------

    def type_at(self, node: ast.expr) -> Collection | None:
        """The type of ``node`` if it is a dict or set."""
        t = without_none(self.checker.type_of(node))
        return t if isinstance(t, (DictType, SetType)) else None

    def method(self, node: ast.expr) -> str | None:
        """The name of the method if ``node`` calls one of a dict or set."""
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            return None
        name = node.func.attr
        if name not in _DICT_METHODS and name not in _SET_METHODS:
            return None
        t = self.type_at(node.func.value)
        known = _DICT_METHODS if isinstance(t, DictType) else _SET_METHODS if isinstance(t, SetType) else {}
        return name if name in known else None

    def type_of(self, node: ast.Call, name: str) -> ValueType | None:
        """The type of the result of a method."""
        assert isinstance(node.func, ast.Attribute)
        t = self.type_at(node.func.value)
        if name in ("copy", *_OPERATORS):
            return t
        if isinstance(t, SetType):
            return t.item if name == "pop" else BOOL if name in ("isdisjoint", *_COMPARISONS) else None
        if t is None or name not in ("get", "pop", "setdefault"):
            return None
        is_optional = name == "get" and self.has_no_default(node) and not isinstance(t.value, OptionType)
        return OptionType(t.value) if is_optional else t.value

    @staticmethod
    def has_no_default(node: ast.Call) -> bool:
        """True for ``get(key)``, and for ``get(key, None)``."""
        default = node.args[1] if len(node.args) > 1 else None
        return default is None or (isinstance(default, ast.Constant) and default.value is None)

    def view(self, node: ast.expr) -> tuple[ast.expr, str] | None:
        """The dict in ``items.keys()``, ``.values()`` or ``.items()``."""
        name = self.method(node)
        if name not in ("keys", "values", "items") or not isinstance(node, ast.Call):
            return None
        assert isinstance(node.func, ast.Attribute)
        return node.func.value, name

    def as_list(self, node: ast.expr) -> ast.expr:
        """``list(node)`` for a dict, set or view; other nodes stay as they are."""
        if self.type_at(node) is None and self.view(node) is None:
            return node
        name = self.idioms.temporary("item")
        generator = ast.comprehension(ast.Name(name, ast.Store()), node, [], 0)
        return placed(ast.ListComp(ast.Name(name, ast.Load()), [generator]), node)

    # ---- new ones ----------------------------------------------------------

    def new(self, node: ast.expr, t: Collection) -> ir.Expr | bool | None:
        """A literal, comprehension, ``set(...)`` or operator as a ``t``. None
        if ``node`` is something else, False after an error."""
        is_dict = isinstance(t, DictType)
        match node:
            case ast.Dict() if is_dict:
                return self.dict_new(node, t) or False
            case ast.Set() if not is_dict:
                return self.set_new(node.elts, t, node) or False
            case ast.DictComp() if is_dict:
                return self.comprehension(node, t) or False
            case ast.SetComp() if not is_dict:
                return self.comprehension(node, t) or False
            case ast.BinOp() if type(node.op) in _CHANGES:
                return self.combined(node, t) or False
            case ast.Call() if self.idioms.is_call(node, "dict" if is_dict else "set"):
                return self.converted(node, t) or False
        return None

    def is_display(self, node: ast.expr) -> bool:
        """True for a new dict or set that does not say its type."""
        return isinstance(node, (ast.Set, ast.Dict, ast.SetComp, ast.DictComp)) \
            or self.idioms.is_call(node, "set") or self.idioms.is_call(node, "dict")

    def display(self, node: ast.expr, like: Collection) -> ir.Expr | None:
        """Another operand: ``{1, 2}`` gets the type of ``like``, with room
        for its own items."""
        size = len(node.elts) if isinstance(node, ast.Set) else len(node.keys) if isinstance(node, ast.Dict) else None
        if size is not None:
            has_more = isinstance(node, ast.Dict) and None in node.keys
            return self.checker.expect(node, replace(like, max=like.max if has_more else size))
        if self.is_display(node):
            has_own_type = isinstance(node, ast.Call) and len(node.args) == 1 and self.type_at(node.args[0]) is not None
            return self.checker.known(node) if has_own_type else self.checker.expect(node, like)
        if isinstance(node, (ast.List, ast.ListComp, ast.Tuple)):
            hint = f"write `set({ast.unparse(node)})`" if isinstance(like, SetType) else "write it as `{key: value}`"
            self.diag.error("SC0305", f"expected {like}, found a list", node, hint=hint)
            return None
        return self.checker.known(node)

    def dict_new(self, node: ast.Dict, t: ValueType) -> ir.Expr | None:
        """``{key: value, **others}``"""
        assert isinstance(t, DictType)
        span = Span.of(node)
        if None not in node.keys and len(node.keys) > t.max:
            self.diag.error("SC0306", f"{len(node.keys)} keys do not fit {t}", node)
            return None
        keys: list[ir.Expr] = []
        values: list[ir.Expr] = []
        target = ir.Local(self.idioms.temporary("dict"), t, span)
        steps: list[ir.Stmt] = [ir.Let(target.name, t, ir.CollectionNew(t, [], [], span), span)]
        for key_node, value_node in zip(node.keys, node.values):
            if key_node is None:
                others = self.display(value_node, t)
                if others is None or not self.fits(others, t, value_node) or not self.can_share(t, value_node):
                    return None
                steps.append(ir.CollectionChange("update", target, [others], span))
                continue
            key = self.checker.expect(key_node, t.key)
            value = self.checker.expect(value_node, t.value)
            if key is None or value is None or not self.idioms.is_new(value, value_node):
                return None
            keys.append(key)
            values.append(value)
            steps.append(ir.CollectionChange("put", target, [key, value], span))
        if None in node.keys:
            return ir.Compute(steps, target, t, span)
        return ir.CollectionNew(t, keys, values, span)

    def set_new(self, items: list[ast.expr], t: ValueType, node: ast.expr) -> ir.Expr | None:
        assert isinstance(t, SetType)
        if len(items) > t.max:
            self.diag.error("SC0306", f"{len(items)} items do not fit {t}", node)
            return None
        checked = [self.checker.expect(item, t.item) for item in items]
        found = [item for item in checked if item is not None]
        return ir.CollectionNew(t, found, [], Span.of(node)) if len(found) == len(checked) else None

    @staticmethod
    def is_filter(target: ast.expr, value: ast.expr) -> bool:
        """True for ``votes = {key: value for key, value in votes.items() if
        condition}``"""
        if not isinstance(value, ast.DictComp) or len(value.generators) != 1 or not is_simple(target):
            return False
        source, pair = value.generators[0].iter, value.generators[0].target
        is_same_value = isinstance(pair, ast.Tuple) and len(pair.elts) == 2 and isinstance(value.value, ast.Name) \
            and isinstance(pair.elts[1], ast.Name) and pair.elts[1].id == value.value.id
        return is_same_value and ast.unparse(source) == f"{ast.unparse(target)}.items()"

    def comprehension(
        self, node: ast.SetComp | ast.DictComp, t: ValueType | None, is_filter: bool = False,
    ) -> ir.Expr | None:
        """``{key: value for ...}`` and ``{item for ...}``. Without ``t``, the
        first look at the items gives the type, if the source has a size."""
        span, name, checker = Span.of(node), self.idioms.temporary("dict"), self.checker
        limit = self.idioms.most_items(node) if t is None else 0
        if limit is None:
            self.cannot_infer(node)
            return None
        found: list[Collection] = [t] if isinstance(t, (DictType, SetType)) else []

        def add(item: ast.expr) -> ir.Stmt | None:
            parts = item.elts if isinstance(item, ast.Tuple) and isinstance(node, ast.DictComp) else [item]
            known: list[ValueType] = []
            if found:
                known = [found[0].key, found[0].value] if isinstance(found[0], DictType) else [found[0].item]
            values = [checker.expect(part, known[i]) if known else checker.value(part) for i, part in enumerate(parts)]
            args = [value for value in values if value is not None]
            is_shared = len(args) == 2 and not is_filter and not self.idioms.is_new(args[1], parts[1])
            if len(args) < len(parts) or is_shared:
                return None
            if not found:
                if not is_hashable(args[0].type):
                    self.diag.error("SC0301", f"{args[0].type} cannot be a key", parts[0])
                    return None
                found.append(DictType(args[0].type, args[1].type, limit) if len(args) == 2 else SetType(args[0].type, limit))
            method = "put" if len(args) == 2 else "add"
            return ir.CollectionChange(method, ir.Local(name, found[0], span), args, span)

        item = ast.Tuple([node.key, node.value], ast.Load()) if isinstance(node, ast.DictComp) else node.elt
        steps = self.idioms.looped(placed(ast.GeneratorExp(item, node.generators), node), add)
        if steps is None or not found:
            return None
        result = found[0]
        return ir.Compute([ir.Let(name, result, ir.CollectionNew(result, [], [], span), span), *steps],
                          ir.Local(name, result, span), result, span)

    def small_set(self, node: ast.Set) -> ir.Expr | None:
        """``{a, b, c}`` that no variable keeps: its values give the type."""
        values = self.idioms.display(placed(ast.List(node.elts, ast.Load()), node))
        if values is None:
            return None
        assert isinstance(values.type, ArrayType)
        return self.set_new(node.elts, SetType(values.type.item, values.type.count), node)

    def cannot_infer(self, node: ast.expr) -> None:
        is_dict = isinstance(node, (ast.Dict, ast.DictComp)) or self.idioms.is_call(node, "dict")
        kind, example = ("dict", "dict[u8, u64]") if is_dict else ("set", "set[u64]")
        self.diag.error("SC0307", f"cannot infer the type of this {kind}", node,
                        hint=f"annotate the variable, e.g. `items: Annotated[{example}, Max(10)] = ...`")

    def converted(self, node: ast.Call, t: Collection | None) -> ir.Expr | None:
        """``set(items)`` and ``dict(items)``"""
        is_dict = self.idioms.is_call(node, "dict")
        if len(node.args) > 1 or node.keywords:
            self.diag.error("SC0409", f"{'dict' if is_dict else 'set'}(...) takes one value to copy", node,
                            hint="write the keys and values in braces: `{key: value}`" if is_dict else None)
            return None
        if not node.args:
            if t is None:
                self.cannot_infer(node)
                return None
            return ir.CollectionNew(t, [], [], Span.of(node))
        source = node.args[0]
        if self.type_at(source) is not None and isinstance(self.type_at(source), DictType) == is_dict:
            return self.copy(source, t, node)
        item: ast.expr
        if isinstance(source, (ast.GeneratorExp, ast.ListComp)):
            item, generators = source.elt, source.generators
        elif is_dict:
            names = [self.idioms.temporary(what) for what in ("key", "value")]
            target = ast.Tuple([ast.Name(name, ast.Store()) for name in names], ast.Store())
            item = ast.Tuple([ast.Name(name, ast.Load()) for name in names], ast.Load())
            generators = [ast.comprehension(target, source, [], 0)]
        else:
            name = self.idioms.temporary("item")
            item = ast.Name(name, ast.Load())
            generators = [ast.comprehension(ast.Name(name, ast.Store()), source, [], 0)]
        if not is_dict:
            return self.comprehension(placed(ast.SetComp(item, generators), node), t)
        if not isinstance(item, ast.Tuple) or len(item.elts) != 2:
            self.diag.error("SC0409", "dict(...) takes pairs of a key and a value", node,
                            hint="for example: {item.key: item.value for item in items}")
            return None
        return self.comprehension(placed(ast.DictComp(item.elts[0], item.elts[1], generators), node), t)

    def copy(self, source: ast.expr, t: Collection | None, node: ast.AST) -> ir.Expr | None:
        """``items.copy()``, as a ``t`` if that is needed"""
        items = self.checker.known(source)
        if items is None:
            return None
        assert isinstance(items.type, (DictType, SetType))
        if not self.can_share(items.type, node):
            return None
        copied = ir.Copied(items, items.type, Span.of(node))
        return self.with_room(copied, t) if t is not None and same_content(items.type, t) else copied

    def can_share(self, t: ValueType, node: ast.AST) -> bool:
        """An error if a copy would have the same lists or structs."""
        if not isinstance(t, DictType) or not is_mutable(t.value):
            return True
        self.diag.error("SC0411", f"each {t.value} would be the same object in two dicts", node,
                        hint="copy them, too: `deepcopy(items)`")
        return False

    @staticmethod
    def with_room(value: ir.Expr, t: Collection) -> ir.Expr:
        """``value`` as a ``t``, which fails if there is no room."""
        if value.type == t:
            return value
        target = ir.Local("1_fitted", t, value.span)
        return ir.Compute([ir.Let(target.name, t, ir.CollectionNew(t, [], [], value.span), value.span),
                           ir.CollectionChange("update", target, [value], value.span)], target, t, value.span)

    def fits(self, value: ir.Expr, t: ValueType, node: ast.AST) -> bool:
        """An error if ``value`` has other keys or values than ``t``."""
        if same_content(value.type, t):
            return True
        self.diag.error("SC0305", f"expected {t}, found {value.type}", node)
        return False

    # ---- operators ---------------------------------------------------------

    def combined(self, node: ast.BinOp, t: Collection | None, left: ir.Expr | None = None) -> ir.Expr | None:
        """``left | right`` and, for sets, ``&``, ``-`` and ``^``. ``left``:
        its left side, if that is checked already."""
        span = Span.of(node)
        known = without_none(left.type) if left is not None else None
        like = t or (known if isinstance(known, (DictType, SetType)) else None)
        like = like or self.type_at(node.left) or self.type_at(node.right)
        if like is None:
            self.cannot_infer(node.left)
            return None
        if left is not None:
            plain = self.checker.plain(left)
            assert isinstance(plain, ir.Expr)
            left = plain
        else:
            left = self.display(node.left, like)
        before = len(self.checker.object_changes)
        right = self.display(node.right, like) if left is not None else None
        if left is None or right is None or not self.checker.check_operand_kept(left, before, node):
            return None
        op = self.operation(node.op, left.type, node)
        if op is None or not self.fits(right, left.type, node.right) or (t is not None and not self.fits(left, t, node.left)):
            return None
        assert isinstance(left.type, (DictType, SetType)) and isinstance(right.type, (DictType, SetType))
        if not self.can_share(left.type, node):
            return None
        grows = op in ("update", "toggle")
        room = (t or replace(left.type, max=left.type.max + right.type.max)) if grows else left.type
        target = ir.Local(self.idioms.temporary("dict"), room, span)
        steps: list[ir.Stmt] = [ir.Let(target.name, room, self.with_room(left, room), span),
                                ir.CollectionChange(op, target, [right], span)]
        result = ir.Compute(steps, target, room, span)
        return result if t is None else self.with_room(result, t)

    def operation(self, op: ast.operator, t: ValueType, node: ast.AST) -> str | None:
        """The method of the runtime for an operator, or None after an error."""
        method = _CHANGES.get(type(op))
        if method is None or (isinstance(t, DictType) and method != "update"):
            self.diag.error("SC0302", f"this operator does not work with {t}", node,
                            hint="dicts have `|`; sets have `|`, `&`, `-` and `^`")
            return None
        return method

    def assigned(self, items: ir.Expr, op: ast.operator, value: ast.expr, node: ast.AugAssign) -> ir.Stmt | None:
        """``items |= value``"""
        method = self.operation(op, items.type, node)
        return self.change(items, method, value, node.target, node) if method is not None else None

    def change(self, items: ir.Expr, method: str, value: ast.expr, target: ast.expr, node: ast.AST) -> ir.Stmt | None:
        """Changes ``items`` by another dict or set."""
        assert isinstance(items.type, (DictType, SetType))
        others = self.display(value, items.type)
        if others is None or not self.fits(others, items.type, value) or not self.can_share(items.type, value) \
                or not self.checker.check_mutable(items, target):
            return None
        self.checker.changed(items, in_list=True)
        return ir.CollectionChange(method, items, [others], Span.of(node))

    def compared(self, op: ir.CompareKind, left: ir.Expr, right: ir.Expr, node: ast.Compare) -> ir.Expr | None:
        """``==`` does not depend on the order; ``<=`` is "is a subset of"."""
        span = Span.of(node)
        if op in (ir.CompareKind.EQ, ir.CompareKind.NE):
            return ir.Compare(op, left, right, span)
        if isinstance(left.type, DictType):
            self.diag.error("SC0302", f"{left.type} values can only be compared with == and !=", node)
            return None
        method, is_swapped = _SUBSET[op]
        items, other = (right, left) if is_swapped else (left, right)
        return ir.CollectionCall(method, items, [other], BOOL, span)

    # ---- items -------------------------------------------------------------

    def items_of(self, node: ast.Call, is_twice: bool = False) -> ir.Expr | None:
        """The dict or set whose method is called. ``is_twice``: the compiled
        program evaluates it more than once."""
        assert isinstance(node.func, ast.Attribute)
        value = node.func.value
        if is_twice and any(isinstance(part, (ast.Call, ast.NamedExpr)) for part in ast.walk(value)):
            self.diag.error("SC0102", f"`{node.func.attr}` needs a dict whose place is a simple value", value,
                            hint="assign the index or key to a variable first")
            return None
        self.checker.bases.add(value)
        return self.checker.known(value)

    def arguments(self, node: ast.Call, name: str, t: ValueType) -> dict[str, ast.expr] | None:
        needed, others = (_DICT_METHODS if isinstance(t, DictType) else _SET_METHODS)[name]
        if node.keywords:
            self.diag.error("SC0409", f"`{name}` takes its arguments without a name", node.keywords[0])
            return None
        return self.checker.bind(node, name, needed, others)

    def put(self, items: ir.Expr, key: ir.Expr, value: ir.Expr, node: ast.AST) -> ir.Stmt:
        """``items[key] = value``"""
        assert isinstance(items.type, DictType)
        checker, place = self.checker, ir.Index(items, key, items.type.value, Span.of(node))
        checker.store_part(place, value)
        self.replaced(items, node)
        checker.changed(place)
        checker.changed(items, in_list=True)
        return ir.Assign(place, value, Span.of(node))

    def replaced(self, items: ir.Expr, node: ast.AST) -> None:
        """Another object may be at a key now."""
        path = self.checker.place_path(items)
        if path is not None and isinstance(items.type, DictType) and is_mutable(items.type.value):
            self.checker.check_replaced((*path, "*"), node)

    def removed(self, items: ir.Expr, key: ir.Expr | None, node: ast.AST) -> ir.Pop:
        """Removes a key. Values of other keys stay where they are."""
        assert isinstance(items.type, (DictType, SetType))
        self.replaced(items, node)
        self.checker.changed(items, in_list=True)
        t = items.type.value if isinstance(items.type, DictType) else items.type.item
        return ir.Pop(items, t, Span.of(node), key)

    def delete(self, target: ast.Subscript, node: ast.Delete) -> ir.Stmt | None:
        """``del items[key]``"""
        self.checker.bases.add(target.value)
        items = self.checker.known(target.value)
        if items is None or not self.checker.check_mutable(items, target.value):
            return None
        if not isinstance(items.type, DictType):
            self.diag.error("SC0303", f"{items.type} has no items with a key", target, hint="use `items.discard(value)`")
            return None
        key = self.checker.expect(target.slice, items.type.key)
        return ir.ExprStmt(self.removed(items, key, node), Span.of(node)) if key is not None else None

    # ---- methods -----------------------------------------------------------

    def statement(self, node: ast.Call, name: str) -> ir.Stmt | None:
        """A method whose result is not used."""
        assert isinstance(node.func, ast.Attribute)
        span = Span.of(node)
        if name in ("get", "copy", "keys", "values", "items", "isdisjoint", *_OPERATORS, *_COMPARISONS):
            self.diag.error("SC0101", "this expression has no effect", node, hint="did you mean to assign it to a variable?")
            return None
        if name in ("pop", "popitem", "setdefault"):
            value = self.call(node, name)
            return ir.ExprStmt(value, span) if value is not None else None
        items = self.items_of(node)
        bound = self.arguments(node, name, items.type) if items is not None else None
        if items is None or bound is None:
            return None
        if name in _UPDATES:
            return self.update(items, name, bound["other"], node)
        if not self.checker.check_mutable(items, node.func.value):
            return None
        if name == "clear":
            self.replaced(items, node)
            self.checker.changed(items, in_list=True)
            return ir.Clear(items, span)
        assert isinstance(items.type, SetType)
        item = self.checker.expect(bound["item"], items.type.item)
        if item is None:
            return None
        if name == "remove":
            return ir.ExprStmt(self.removed(items, item, node), span)
        self.checker.changed(items, in_list=True)
        return ir.CollectionChange(name, items, [item], span)

    def update(self, items: ir.Expr, name: str, other: ast.expr, node: ast.Call) -> ir.Stmt | None:
        """``items.update(other)``. A set also takes a list."""
        assert isinstance(node.func, ast.Attribute)
        is_other = self.is_display(other) or self.type_at(other) is not None
        if is_other or isinstance(items.type, DictType):
            return self.change(items, _UPDATES[name], other, node.func.value, node)
        if name != "update":
            values: ast.expr = placed(ast.Call(ast.Name("set", ast.Load()), [other], []), other)
            return self.change(items, _UPDATES[name], values, node.func.value, node)
        item = self.idioms.temporary("item")
        add = ast.Expr(ast.Call(ast.Attribute(node.func.value, "add", ast.Load()), [ast.Name(item, ast.Load())], []))
        source, generators = other, []
        if isinstance(other, (ast.GeneratorExp, ast.ListComp)):
            add.value.args = [other.elt]  # type: ignore[attr-defined]  # it is the call above
            generators = list(self.idioms.with_own_names(other).generators)
        body: ast.stmt = add
        for generator in reversed(generators or [ast.comprehension(ast.Name(item, ast.Store()), source, [], 0)]):
            for condition in reversed(generator.ifs):
                body = ast.If(condition, [body], [])
            body = ast.For(generator.target, generator.iter, [body], [])
        errors = len(self.diag.items)
        steps = self.checker.block([placed(body, node)])
        span = Span.of(node)
        return ir.If(ir.BoolConst(True, span), steps, [], span) if len(self.diag.items) == errors else None

    def call(self, node: ast.Call, name: str) -> ir.Expr | None:
        """A method whose result is used."""
        assert isinstance(node.func, ast.Attribute)
        span, checker = Span.of(node), self.checker
        t = self.type_at(node.func.value)
        bound = self.arguments(node, name, t) if t is not None else None
        if t is None or bound is None:
            return None
        if name in ("keys", "values", "items"):
            self.diag.error("SC0102", f"`{ast.unparse(node)}` changes with the dict, so it cannot be a value here", node,
                            hint=f"loop over it, or make a list: `list({ast.unparse(node)})`")
            return None
        if name == "copy":
            return self.copy(node.func.value, None, node)
        if name in _OPERATORS:
            return self.combined(placed(ast.BinOp(node.func.value, _OPERATORS[name], bound["other"]), node), None)
        if name in _COMPARISONS:
            compared = checker.compare(placed(ast.Compare(node.func.value, [_COMPARISONS[name]], [bound["other"]]), node))
            return compared if isinstance(compared, ir.Expr) else None
        if name == "isdisjoint":
            items = self.items_of(node)
            before = len(checker.object_changes)
            other = self.display(bound["other"], t) if items is not None else None
            if items is None or other is None or not self.fits(other, t, bound["other"]) \
                    or not checker.check_operand_kept(items, before, node):
                return None
            return ir.CollectionCall("is_disjoint", items, [other], BOOL, span)
        if isinstance(t, SetType) and name == "pop":
            items = self.items_of(node)
            return self.removed(items, None, node) if items is not None and checker.check_mutable(items, node.func.value) else None
        if not isinstance(t, DictType):
            self.diag.error("SC0409", f"`{ast.unparse(node.func)}` does not return a value", node)
            return None
        if name in ("update", "clear"):
            self.diag.error("SC0409", f"`{ast.unparse(node.func)}` does not return a value", node)
            return None
        return self.lookup(node, name, t, bound)

    def lookup(self, node: ast.Call, name: str, t: DictType, bound: dict[str, ast.expr]) -> ir.Expr | None:
        """``get``, ``pop``, ``popitem`` and ``setdefault``"""
        assert isinstance(node.func, ast.Attribute)
        checker, span = self.checker, Span.of(node)
        is_single = (name == "get" and not is_mutable(t.value)) or (name == "pop" and "default" not in bound)
        items = self.items_of(node, is_twice=not is_single)
        if items is None or (name != "get" and not checker.check_mutable(items, node.func.value)):
            return None
        steps: list[ir.Stmt] = []
        if name == "popitem":
            key = self.kept("key", ir.CollectionCall("last_key", items, [], t.key, span, can_fail=True), steps)
            value = self.kept("value", self.removed(items, key, node), steps)
            pair = checker.fe.tuple_type((t.key, t.value))
            return ir.Compute(steps, ir.StructNew(pair, [key, value], span), pair, span)
        found_key = checker.expect(bound["key"], t.key)
        if found_key is None:
            return None
        if name == "pop" and "default" not in bound:
            return self.removed(items, found_key, node)
        is_none = self.has_no_default(node) and not isinstance(t.value, OptionType)
        default = checker.expect(bound["default"], t.value) if "default" in bound and not is_none else None
        if default is None and not is_none:
            if "default" in bound:
                return None
            assert isinstance(t.value, OptionType)
            default = ir.NoneConst(t.value, span)
        if is_single:
            if default is None:
                return ir.CollectionCall("get", items, [found_key], OptionType(t.value), span)
            return ir.CollectionCall("get_or", items, [found_key, default], t.value, span)
        key = self.kept("key", found_key, steps)
        other = self.kept("default", default, steps) if default is not None else None
        is_there = ir.Contains(key, items, span)
        place = ir.Index(items, key, t.value, span)
        if name == "setdefault":
            assert other is not None
            if not self.idioms.is_new(default or other, bound["default"]):
                return None
            put = self.put(items, key, other, node)
            steps.append(ir.If(ir.Not(is_there, span), [put], [], span))
            return ir.Compute(steps, place, t.value, span)
        result = self.removed(items, key, node) if name == "pop" else place
        if other is None:
            option = OptionType(t.value)
            choice = ir.IfExpr(is_there, ir.Some(result, option, span), ir.NoneConst(option, span), option, span)
            return ir.Compute(steps, choice, option, span)
        return ir.Compute(steps, ir.IfExpr(is_there, result, other, t.value, span), t.value, span)

    def kept(self, what: str, value: ir.Expr, steps: list[ir.Stmt]) -> ir.Local:
        """``value`` in a variable that one of ``steps`` defines."""
        name = self.idioms.temporary(what)
        steps.append(self.checker.new_variable(name, value))
        return ir.Local(name, value.type, value.span)

    # ---- loops -------------------------------------------------------------

    def loop(
        self, target: ast.Name, items: ir.Expr, kind: str, body: list[ast.stmt], counter: dict[str, Variable], span: Span, reads_before: int,
    ) -> ir.Stmt:
        """``for name in items``, and in ``items.values()`` or ``.items()``"""
        from .body import Origin, Variable, overlaps

        checker, t, name = self.checker, items.type, target.id
        path = checker.place_path(items)
        checker.iterated += [path] if path is not None else []
        before = len(checker.object_changes)
        key_name, value_name, value_type = name, None, None
        first: list[ir.Stmt] = []
        home: Home | None = None
        if isinstance(t, SetType):
            key_type, variable = t.item, Variable(t.item)
        else:
            assert isinstance(t, DictType)
            key_type, variable = t.key, Variable(t.key)
            places = [(*o.place, "*") for o in checker.origins(items) if not o.part] if is_mutable(t.value) else []
            if kind != "keys":
                key_name, value_name, value_type = self.idioms.temporary("key"), name, t.value
                variable = Variable(t.value, fresh=False, origins=[Origin((), place) for place in places])
                home = variable.home = checker.homes.of_item(items, t.value, key_name, t.key)
            if kind == "items":
                value_name = self.idioms.temporary("value")
                pair = checker.fe.tuple_type((t.key, t.value))
                variable = Variable(pair, fresh=False, origins=[Origin(("item_1",), place) for place in places])
                variable.part_homes = {"item_1": home} if home is not None else {}
                values: list[ir.Expr] = [ir.Local(key_name, t.key, span), ir.Local(value_name, t.value, span)]
                first = [ir.Let(name, pair, ir.StructNew(pair, values, span), span)]
        checked = checker.loop_body(body, {name: variable, **counter}, reads_before=reads_before)
        checker.iterated = checker.iterated[:-1] if path is not None else checker.iterated
        changes = [change for change, _ in checker.object_changes[before:]]
        can_change = path is not None and any(
            len(change.place) <= len(path) and overlaps(change.place, path) for change in changes)
        index = next(iter(counter), None)
        loop = ir.ForEach(key_name, items, key_type, [*first, *checked], span, index, False,
                          value_name if value_type is not None else None, can_change)
        if home is not None:
            checker.homes.pinned[id(loop)] = (loop, home)
        return loop
