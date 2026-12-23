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
        generator = ast.comprehension(target=ast.Name(id=name, ctx=ast.Store()), iter=node, ifs=[], is_async=0)
        return placed(new=ast.ListComp(elt=ast.Name(id=name, ctx=ast.Load()), generators=[generator]), like=node)

    # ---- new ones ----------------------------------------------------------

    def new(self, node: ast.expr, t: Collection) -> ir.Expr | bool | None:
        """A literal, comprehension, ``set(...)`` or operator as a ``t``. None
        if ``node`` is something else, False after an error."""
        is_dict = isinstance(t, DictType)
        match node:
            case ast.Dict() if is_dict:
                return self.dict_new(node=node, t=t) or False
            case ast.Set() if not is_dict:
                return self.set_new(items=node.elts, t=t, node=node) or False
            case ast.DictComp() if is_dict:
                return self.comprehension(node=node, t=t) or False
            case ast.SetComp() if not is_dict:
                return self.comprehension(node=node, t=t) or False
            case ast.BinOp() if type(node.op) in _CHANGES:
                return self.combined(node=node, t=t) or False
            case ast.Call() if self.idioms.is_call(node=node, name="dict" if is_dict else "set"):
                return self.converted(node=node, t=t) or False
        return None

    def is_display(self, node: ast.expr) -> bool:
        """True for a new dict or set that does not say its type."""
        return isinstance(node, (ast.Set, ast.Dict, ast.SetComp, ast.DictComp)) \
            or self.idioms.is_call(node=node, name="set") or self.idioms.is_call(node=node, name="dict")

    def display(self, node: ast.expr, like: Collection) -> ir.Expr | None:
        """Another operand: ``{1, 2}`` gets the type of ``like``, with room
        for its own items."""
        size = len(node.elts) if isinstance(node, ast.Set) else len(node.keys) if isinstance(node, ast.Dict) else None
        if size is not None:
            has_more = isinstance(node, ast.Dict) and None in node.keys
            return self.checker.expect(node=node, t=replace(like, max=like.max if has_more else size))
        if self.is_display(node):
            has_own_type = isinstance(node, ast.Call) and len(node.args) == 1 and self.type_at(node.args[0]) is not None
            return self.checker.known(node) if has_own_type else self.checker.expect(node=node, t=like)
        if isinstance(node, (ast.List, ast.ListComp, ast.Tuple)):
            hint = f"write `set({ast.unparse(node)})`" if isinstance(like, SetType) else "write it as `{key: value}`"
            self.diag.error(code="SC0305", message=f"expected {like}, found a list", node=node, hint=hint)
            return None
        return self.checker.known(node)

    def dict_new(self, node: ast.Dict, t: ValueType) -> ir.Expr | None:
        """``{key: value, **others}``"""
        assert isinstance(t, DictType)
        span = Span.of(node)
        if None not in node.keys and len(node.keys) > t.max:
            self.diag.error(code="SC0306", message=f"{len(node.keys)} keys do not fit {t}", node=node)
            return None
        keys: list[ir.Expr] = []
        values: list[ir.Expr] = []
        target = ir.Local(name=self.idioms.temporary("dict"), type=t, span=span)
        steps: list[ir.Stmt] = [ir.Let(name=target.name, type=t,
                                       value=ir.CollectionNew(type=t, keys=[], values=[], span=span), span=span)]
        for key_node, value_node in zip(node.keys, node.values):
            if key_node is None:
                others = self.display(node=value_node, like=t)
                if (others is None or not self.fits(value=others, t=t, node=value_node)
                    or not self.can_share(t=t, node=value_node)):
                    return None
                steps.append(ir.CollectionChange(name="update", items=target, args=[others], span=span))
                continue
            key = self.checker.expect(node=key_node, t=t.key)
            value = self.checker.expect(node=value_node, t=t.value)
            if key is None or value is None or not self.idioms.is_new(value=value, node=value_node):
                return None
            keys.append(key)
            values.append(value)
            steps.append(ir.CollectionChange(name="put", items=target, args=[key, value], span=span))
        if None in node.keys:
            return ir.Compute(stmts=steps, result=target, type=t, span=span)
        return ir.CollectionNew(type=t, keys=keys, values=values, span=span)

    def set_new(self, items: list[ast.expr], t: ValueType, node: ast.expr) -> ir.Expr | None:
        assert isinstance(t, SetType)
        if len(items) > t.max:
            self.diag.error(code="SC0306", message=f"{len(items)} items do not fit {t}", node=node)
            return None
        checked = [self.checker.expect(node=item, t=t.item) for item in items]
        found = [item for item in checked if item is not None]
        return (ir.CollectionNew(type=t, keys=found, values=[], span=Span.of(node)) if len(found) == len(checked)
                else None)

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
            values = [checker.expect(node=part, t=known[i]) if known else checker.value(part) for i,
                      part in enumerate(parts)]
            args = [value for value in values if value is not None]
            is_shared = len(args) == 2 and not is_filter and not self.idioms.is_new(value=args[1], node=parts[1])
            if len(args) < len(parts) or is_shared:
                return None
            if not found:
                if not is_hashable(args[0].type):
                    self.diag.error(code="SC0301", message=f"{args[0].type} cannot be a key", node=parts[0])
                    return None
                found.append(DictType(key=args[0].type, value=args[1].type, max=limit) if len(args) == 2
                             else SetType(item=args[0].type, max=limit))
            method = "put" if len(args) == 2 else "add"
            return ir.CollectionChange(name=method, items=ir.Local(name=name, type=found[0], span=span), args=args,
                                       span=span)

        item = ast.Tuple(elts=[node.key, node.value], ctx=ast.Load()) if isinstance(node, ast.DictComp) else node.elt
        steps = self.idioms.looped(source=placed(new=ast.GeneratorExp(elt=item, generators=node.generators), like=node),
                                   step=add)
        if steps is None or not found:
            return None
        result = found[0]
        return ir.Compute(stmts=[ir.Let(name=name, type=result,
                                        value=ir.CollectionNew(type=result, keys=[], values=[], span=span), span=span),
                                 *steps],
                          result=ir.Local(name=name, type=result, span=span), type=result, span=span)

    def small_set(self, node: ast.Set) -> ir.Expr | None:
        """``{a, b, c}`` that no variable keeps: its values give the type."""
        values = self.idioms.display(placed(new=ast.List(elts=node.elts, ctx=ast.Load()), like=node))
        if values is None:
            return None
        assert isinstance(values.type, ArrayType)
        return self.set_new(items=node.elts, t=SetType(item=values.type.item, max=values.type.count), node=node)

    def cannot_infer(self, node: ast.expr) -> None:
        is_dict = isinstance(node, (ast.Dict, ast.DictComp)) or self.idioms.is_call(node=node, name="dict")
        kind, example = ("dict", "dict[u8, u64]") if is_dict else ("set", "set[u64]")
        self.diag.error(code="SC0307", message=f"cannot infer the type of this {kind}", node=node,
                        hint=f"annotate the variable, e.g. `items: Annotated[{example}, Max(10)] = ...`")

    def converted(self, node: ast.Call, t: Collection | None) -> ir.Expr | None:
        """``set(items)`` and ``dict(items)``"""
        is_dict = self.idioms.is_call(node=node, name="dict")
        if len(node.args) > 1 or node.keywords:
            self.diag.error(code="SC0409", message=f"{'dict' if is_dict else 'set'}(...) takes one value to copy",
                            node=node,
                            hint="write the keys and values in braces: `{key: value}`" if is_dict else None)
            return None
        if not node.args:
            if t is None:
                self.cannot_infer(node)
                return None
            return ir.CollectionNew(type=t, keys=[], values=[], span=Span.of(node))
        source = node.args[0]
        if self.type_at(source) is not None and isinstance(self.type_at(source), DictType) == is_dict:
            return self.copy(source=source, t=t, node=node)
        item: ast.expr
        if isinstance(source, (ast.GeneratorExp, ast.ListComp)):
            item, generators = source.elt, source.generators
        elif is_dict:
            names = [self.idioms.temporary(what) for what in ("key", "value")]
            target = ast.Tuple(elts=[ast.Name(id=name, ctx=ast.Store()) for name in names], ctx=ast.Store())
            item = ast.Tuple(elts=[ast.Name(id=name, ctx=ast.Load()) for name in names], ctx=ast.Load())
            generators = [ast.comprehension(target=target, iter=source, ifs=[], is_async=0)]
        else:
            name = self.idioms.temporary("item")
            item = ast.Name(id=name, ctx=ast.Load())
            generators = [ast.comprehension(target=ast.Name(id=name, ctx=ast.Store()), iter=source, ifs=[], is_async=0)]
        if not is_dict:
            return self.comprehension(node=placed(new=ast.SetComp(elt=item, generators=generators), like=node), t=t)
        if not isinstance(item, ast.Tuple) or len(item.elts) != 2:
            self.diag.error(code="SC0409", message="dict(...) takes pairs of a key and a value", node=node,
                            hint="for example: {item.key: item.value for item in items}")
            return None
        return self.comprehension(node=placed(new=ast.DictComp(key=item.elts[0], value=item.elts[1],
                                                               generators=generators), like=node), t=t)

    def copy(self, source: ast.expr, t: Collection | None, node: ast.AST) -> ir.Expr | None:
        """``items.copy()``, as a ``t`` if that is needed"""
        items = self.checker.known(source)
        if items is None:
            return None
        assert isinstance(items.type, (DictType, SetType))
        if not self.can_share(t=items.type, node=node):
            return None
        copied = ir.Copied(value=items, type=items.type, span=Span.of(node))
        return self.with_room(value=copied, t=t) if t is not None and same_content(a=items.type, b=t) else copied

    def can_share(self, t: ValueType, node: ast.AST) -> bool:
        """An error if a copy would have the same lists or structs."""
        if not isinstance(t, DictType) or not is_mutable(t.value):
            return True
        self.diag.error(code="SC0411", message=f"each {t.value} would be the same object in two dicts", node=node,
                        hint="copy them, too: `deepcopy(items)`")
        return False

    @staticmethod
    def with_room(value: ir.Expr, t: Collection) -> ir.Expr:
        """``value`` as a ``t``, which fails if there is no room."""
        if value.type == t:
            return value
        target = ir.Local(name="1_fitted", type=t, span=value.span)
        return ir.Compute(stmts=[ir.Let(name=target.name, type=t,
                                        value=ir.CollectionNew(type=t, keys=[], values=[], span=value.span),
                                        span=value.span),
                                 ir.CollectionChange(name="update", items=target, args=[value], span=value.span)],
                          result=target, type=t, span=value.span)

    def fits(self, value: ir.Expr, t: ValueType, node: ast.AST) -> bool:
        """An error if ``value`` has other keys or values than ``t``."""
        if same_content(a=value.type, b=t):
            return True
        self.diag.error(code="SC0305", message=f"expected {t}, found {value.type}", node=node)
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
            left = self.display(node=node.left, like=like)
        before = len(self.checker.object_changes)
        right = self.display(node=node.right, like=like) if left is not None else None
        if left is None or right is None or not self.checker.check_operand_kept(value=left, before=before, node=node):
            return None
        op = self.operation(op=node.op, t=left.type, node=node)
        if (op is None or not self.fits(value=right, t=left.type, node=node.right)
            or (t is not None and not self.fits(value=left, t=t, node=node.left))):
            return None
        assert isinstance(left.type, (DictType, SetType)) and isinstance(right.type, (DictType, SetType))
        if not self.can_share(t=left.type, node=node):
            return None
        grows = op in ("update", "toggle")
        room = (t or replace(left.type, max=left.type.max + right.type.max)) if grows else left.type
        target = ir.Local(name=self.idioms.temporary("dict"), type=room, span=span)
        steps: list[ir.Stmt] = [ir.Let(name=target.name, type=room, value=self.with_room(value=left, t=room),
                                       span=span),
                                ir.CollectionChange(name=op, items=target, args=[right], span=span)]
        result = ir.Compute(stmts=steps, result=target, type=room, span=span)
        return result if t is None else self.with_room(value=result, t=t)

    def operation(self, op: ast.operator, t: ValueType, node: ast.AST) -> str | None:
        """The method of the runtime for an operator, or None after an error."""
        method = _CHANGES.get(type(op))
        if method is None or (isinstance(t, DictType) and method != "update"):
            self.diag.error(code="SC0302", message=f"this operator does not work with {t}", node=node,
                            hint="dicts have `|`; sets have `|`, `&`, `-` and `^`")
            return None
        return method

    def assigned(self, items: ir.Expr, op: ast.operator, value: ast.expr, node: ast.AugAssign) -> ir.Stmt | None:
        """``items |= value``"""
        method = self.operation(op=op, t=items.type, node=node)
        return (self.change(items=items, method=method, value=value, target=node.target, node=node)
                if method is not None else None)

    def change(self, items: ir.Expr, method: str, value: ast.expr, target: ast.expr, node: ast.AST) -> ir.Stmt | None:
        """Changes ``items`` by another dict or set."""
        assert isinstance(items.type, (DictType, SetType))
        others = self.display(node=value, like=items.type)
        if (others is None or not self.fits(value=others, t=items.type, node=value)
            or not self.can_share(t=items.type, node=value)
            or not self.checker.check_mutable(place=items, node=target)):
            return None
        self.checker.changed(place=items, in_list=True)
        return ir.CollectionChange(name=method, items=items, args=[others], span=Span.of(node))

    def compared(self, op: ir.CompareKind, left: ir.Expr, right: ir.Expr, node: ast.Compare) -> ir.Expr | None:
        """``==`` does not depend on the order; ``<=`` is "is a subset of"."""
        span = Span.of(node)
        if op in (ir.CompareKind.EQ, ir.CompareKind.NE):
            return ir.Compare(op=op, left=left, right=right, span=span)
        if isinstance(left.type, DictType):
            self.diag.error(code="SC0302", message=f"{left.type} values can only be compared with == and !=", node=node)
            return None
        method, is_swapped = _SUBSET[op]
        items, other = (right, left) if is_swapped else (left, right)
        return ir.CollectionCall(name=method, items=items, args=[other], type=BOOL, span=span)

    # ---- items -------------------------------------------------------------

    def items_of(self, node: ast.Call, is_twice: bool = False) -> ir.Expr | None:
        """The dict or set whose method is called. ``is_twice``: the compiled
        program evaluates it more than once."""
        assert isinstance(node.func, ast.Attribute)
        value = node.func.value
        if is_twice and any(isinstance(part, (ast.Call, ast.NamedExpr)) for part in ast.walk(value)):
            self.diag.error(code="SC0102", message=f"`{node.func.attr}` needs a dict whose place is a simple value",
                            node=value,
                            hint="assign the index or key to a variable first")
            return None
        self.checker.bases.add(value)
        return self.checker.known(value)

    def arguments(self, node: ast.Call, name: str, t: ValueType) -> dict[str, ast.expr] | None:
        needed, others = (_DICT_METHODS if isinstance(t, DictType) else _SET_METHODS)[name]
        if node.keywords:
            self.diag.error(code="SC0409", message=f"`{name}` takes its arguments without a name",
                            node=node.keywords[0])
            return None
        return self.checker.bind(call=node, what=name, params=needed, optional=others)

    def put(self, items: ir.Expr, key: ir.Expr, value: ir.Expr, node: ast.AST) -> ir.Stmt:
        """``items[key] = value``"""
        assert isinstance(items.type, DictType)
        checker, place = self.checker, ir.Index(base=items, index=key, type=items.type.value, span=Span.of(node))
        checker.store_part(place=place, value=value)
        self.replaced(items=items, node=node)
        checker.changed(place)
        checker.changed(place=items, in_list=True)
        return ir.Assign(target=place, value=value, span=Span.of(node))

    def replaced(self, items: ir.Expr, node: ast.AST) -> None:
        """Another object may be at a key now."""
        path = self.checker.place_path(items)
        if path is not None and isinstance(items.type, DictType) and is_mutable(items.type.value):
            self.checker.check_replaced(path=(*path, "*"), node=node)

    def removed(self, items: ir.Expr, key: ir.Expr | None, node: ast.AST) -> ir.Pop:
        """Removes a key. Values of other keys stay where they are."""
        assert isinstance(items.type, (DictType, SetType))
        self.replaced(items=items, node=node)
        self.checker.changed(place=items, in_list=True)
        t = items.type.value if isinstance(items.type, DictType) else items.type.item
        return ir.Pop(items=items, type=t, span=Span.of(node), index=key)

    def delete(self, target: ast.Subscript, node: ast.Delete) -> ir.Stmt | None:
        """``del items[key]``"""
        self.checker.bases.add(target.value)
        items = self.checker.known(target.value)
        if items is None or not self.checker.check_mutable(place=items, node=target.value):
            return None
        if not isinstance(items.type, DictType):
            self.diag.error(code="SC0303", message=f"{items.type} has no items with a key", node=target,
                            hint="use `items.discard(value)`")
            return None
        key = self.checker.expect(node=target.slice, t=items.type.key)
        return (ir.ExprStmt(value=self.removed(items=items, key=key, node=node), span=Span.of(node)) if key is not None
                else None)

    # ---- methods -----------------------------------------------------------

    def statement(self, node: ast.Call, name: str) -> ir.Stmt | None:
        """A method whose result is not used."""
        assert isinstance(node.func, ast.Attribute)
        span = Span.of(node)
        if name in ("get", "copy", "keys", "values", "items", "isdisjoint", *_OPERATORS, *_COMPARISONS):
            self.diag.error(code="SC0101", message="this expression has no effect", node=node,
                            hint="did you mean to assign it to a variable?")
            return None
        if name in ("pop", "popitem", "setdefault"):
            value = self.call(node=node, name=name)
            return ir.ExprStmt(value=value, span=span) if value is not None else None
        items = self.items_of(node)
        bound = self.arguments(node=node, name=name, t=items.type) if items is not None else None
        if items is None or bound is None:
            return None
        if name in _UPDATES:
            return self.update(items=items, name=name, other=bound["other"], node=node)
        if not self.checker.check_mutable(place=items, node=node.func.value):
            return None
        if name == "clear":
            self.replaced(items=items, node=node)
            self.checker.changed(place=items, in_list=True)
            return ir.Clear(items=items, span=span)
        assert isinstance(items.type, SetType)
        item = self.checker.expect(node=bound["item"], t=items.type.item)
        if item is None:
            return None
        if name == "remove":
            return ir.ExprStmt(value=self.removed(items=items, key=item, node=node), span=span)
        self.checker.changed(place=items, in_list=True)
        return ir.CollectionChange(name=name, items=items, args=[item], span=span)

    def update(self, items: ir.Expr, name: str, other: ast.expr, node: ast.Call) -> ir.Stmt | None:
        """``items.update(other)``. A set also takes a list."""
        assert isinstance(node.func, ast.Attribute)
        is_other = self.is_display(other) or self.type_at(other) is not None
        if is_other or isinstance(items.type, DictType):
            return self.change(items=items, method=_UPDATES[name], value=other, target=node.func.value, node=node)
        if name != "update":
            values: ast.expr = placed(new=ast.Call(func=ast.Name(id="set", ctx=ast.Load()), args=[other], keywords=[]),
                                      like=other)
            return self.change(items=items, method=_UPDATES[name], value=values, target=node.func.value, node=node)
        item = self.idioms.temporary("item")
        add = ast.Expr(ast.Call(func=ast.Attribute(value=node.func.value, attr="add", ctx=ast.Load()),
                                args=[ast.Name(id=item, ctx=ast.Load())], keywords=[]))
        source, generators = other, []
        if isinstance(other, (ast.GeneratorExp, ast.ListComp)):
            add.value.args = [other.elt]  # type: ignore[attr-defined]  # it is the call above
            generators = list(self.idioms.with_own_names(other).generators)
        body: ast.stmt = add
        for generator in reversed(generators
                                  or [ast.comprehension(target=ast.Name(id=item, ctx=ast.Store()), iter=source, ifs=[],
                                                        is_async=0)]):
            for condition in reversed(generator.ifs):
                body = ast.If(test=condition, body=[body], orelse=[])
            body = ast.For(target=generator.target, iter=generator.iter, body=[body], orelse=[])
        errors = len(self.diag.items)
        steps = self.checker.block([placed(new=body, like=node)])
        span = Span.of(node)
        return (ir.If(cond=ir.BoolConst(value=True, span=span), then=steps, else_=[], span=span)
                if len(self.diag.items) == errors else None)

    def call(self, node: ast.Call, name: str) -> ir.Expr | None:
        """A method whose result is used."""
        assert isinstance(node.func, ast.Attribute)
        span, checker = Span.of(node), self.checker
        t = self.type_at(node.func.value)
        bound = self.arguments(node=node, name=name, t=t) if t is not None else None
        if t is None or bound is None:
            return None
        if name in ("keys", "values", "items"):
            self.diag.error(code="SC0102",
                            message=f"`{ast.unparse(node)}` changes with the dict, so it cannot be a value here",
                            node=node,
                            hint=f"loop over it, or make a list: `list({ast.unparse(node)})`")
            return None
        if name == "copy":
            return self.copy(source=node.func.value, t=None, node=node)
        if name in _OPERATORS:
            return self.combined(node=placed(new=ast.BinOp(left=node.func.value, op=_OPERATORS[name],
                                                           right=bound["other"]), like=node), t=None)
        if name in _COMPARISONS:
            compared = checker.compare(placed(new=ast.Compare(left=node.func.value, ops=[_COMPARISONS[name]],
                                                              comparators=[bound["other"]]), like=node))
            return compared if isinstance(compared, ir.Expr) else None
        if name == "isdisjoint":
            items = self.items_of(node)
            before = len(checker.object_changes)
            other = self.display(node=bound["other"], like=t) if items is not None else None
            if items is None or other is None or not self.fits(value=other, t=t, node=bound["other"]) \
                    or not checker.check_operand_kept(value=items, before=before, node=node):
                return None
            return ir.CollectionCall(name="is_disjoint", items=items, args=[other], type=BOOL, span=span)
        if isinstance(t, SetType) and name == "pop":
            items = self.items_of(node)
            return (self.removed(items=items, key=None, node=node) if items is not None
                    and checker.check_mutable(place=items, node=node.func.value) else None)
        if not isinstance(t, DictType):
            self.diag.error(code="SC0409", message=f"`{ast.unparse(node.func)}` does not return a value", node=node)
            return None
        if name in ("update", "clear"):
            self.diag.error(code="SC0409", message=f"`{ast.unparse(node.func)}` does not return a value", node=node)
            return None
        return self.lookup(node=node, name=name, t=t, bound=bound)

    def lookup(self, node: ast.Call, name: str, t: DictType, bound: dict[str, ast.expr]) -> ir.Expr | None:
        """``get``, ``pop``, ``popitem`` and ``setdefault``"""
        assert isinstance(node.func, ast.Attribute)
        checker, span = self.checker, Span.of(node)
        is_single = (name == "get" and not is_mutable(t.value)) or (name == "pop" and "default" not in bound)
        items = self.items_of(node=node, is_twice=not is_single)
        if items is None or (name != "get" and not checker.check_mutable(place=items, node=node.func.value)):
            return None
        steps: list[ir.Stmt] = []
        if name == "popitem":
            key = self.kept(
                what="key",
                value=ir.CollectionCall(name="last_key", items=items, args=[], type=t.key, span=span, can_fail=True),
                steps=steps)
            value = self.kept(what="value", value=self.removed(items=items, key=key, node=node), steps=steps)
            pair = checker.fe.tuple_type((t.key, t.value))
            return ir.Compute(stmts=steps, result=ir.StructNew(type=pair, values=[key, value], span=span), type=pair,
                              span=span)
        found_key = checker.expect(node=bound["key"], t=t.key)
        if found_key is None:
            return None
        if name == "pop" and "default" not in bound:
            return self.removed(items=items, key=found_key, node=node)
        is_none = self.has_no_default(node) and not isinstance(t.value, OptionType)
        default = checker.expect(node=bound["default"], t=t.value) if "default" in bound and not is_none else None
        if default is None and not is_none:
            if "default" in bound:
                return None
            assert isinstance(t.value, OptionType)
            default = ir.NoneConst(type=t.value, span=span)
        if is_single:
            if default is None:
                return ir.CollectionCall(name="get", items=items, args=[found_key], type=OptionType(t.value), span=span)
            return ir.CollectionCall(name="get_or", items=items, args=[found_key, default], type=t.value, span=span)
        key = self.kept(what="key", value=found_key, steps=steps)
        other = self.kept(what="default", value=default, steps=steps) if default is not None else None
        is_there = ir.Contains(item=key, items=items, span=span)
        place = ir.Index(base=items, index=key, type=t.value, span=span)
        if name == "setdefault":
            assert other is not None
            if not self.idioms.is_new(value=default or other, node=bound["default"]):
                return None
            put = self.put(items=items, key=key, value=other, node=node)
            steps.append(ir.If(cond=ir.Not(operand=is_there, span=span), then=[put], else_=[], span=span))
            return ir.Compute(stmts=steps, result=place, type=t.value, span=span)
        result = self.removed(items=items, key=key, node=node) if name == "pop" else place
        if other is None:
            option = OptionType(t.value)
            choice = ir.IfExpr(cond=is_there, then=ir.Some(value=result, type=option, span=span),
                               else_=ir.NoneConst(type=option, span=span), type=option, span=span)
            return ir.Compute(stmts=steps, result=choice, type=option, span=span)
        return ir.Compute(stmts=steps,
                          result=ir.IfExpr(cond=is_there, then=result, else_=other, type=t.value, span=span),
                          type=t.value, span=span)

    def kept(self, what: str, value: ir.Expr, steps: list[ir.Stmt]) -> ir.Local:
        """``value`` in a variable that one of ``steps`` defines."""
        name = self.idioms.temporary(what)
        steps.append(self.checker.new_variable(name=name, value=value))
        return ir.Local(name=name, type=value.type, span=value.span)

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
                variable = Variable(type=t.value, fresh=False,
                                    origins=[Origin(part=(), place=place) for place in places])
                home = variable.home = checker.homes.of_item(items=items, item_type=t.value, index=key_name,
                                                             index_type=t.key)
            if kind == "items":
                value_name = self.idioms.temporary("value")
                pair = checker.fe.tuple_type((t.key, t.value))
                variable = Variable(type=pair, fresh=False,
                                    origins=[Origin(part=("item_1",), place=place) for place in places])
                variable.part_homes = {"item_1": home} if home is not None else {}
                values: list[ir.Expr] = [ir.Local(name=key_name, type=t.key, span=span),
                                         ir.Local(name=value_name, type=t.value, span=span)]
                first = [ir.Let(name=name, type=pair, value=ir.StructNew(type=pair, values=values, span=span),
                                span=span)]
        checked = checker.loop_body(stmts=body, variables={name: variable, **counter}, reads_before=reads_before)
        checker.iterated = checker.iterated[:-1] if path is not None else checker.iterated
        changes = [change for change, _ in checker.object_changes[before:]]
        can_change = path is not None and any(
            len(change.place) <= len(path) and overlaps(a=change.place, b=path) for change in changes)
        index = next(iter(counter), None)
        loop = ir.ForEach(name=key_name, items=items, type=key_type, body=[*first, *checked], span=span, index=index,
                          is_reversed=False,
                          value_name=value_name if value_type is not None else None, can_change=can_change)
        if home is not None:
            checker.homes.pinned[id(loop)] = (loop, home)
        return loop
