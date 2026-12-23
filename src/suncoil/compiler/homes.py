"""Changing an object by another name: ``member = club.members[i]`` and then
``member.points += 1``. Python has one object with two names. The compiled
program has a copy, which it writes back to its home after each change. That
is right only while the home still holds the same object and both are equal;
whatever could break this makes the change an error."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from . import ir
from .idioms import ReturnValue
from .typed import is_mutable, is_temporary, shown_name
from .types import U64, DictType, OptionType, ValueType

if TYPE_CHECKING:
    from .body import BodyChecker, Change, Variable

LARGEST: int = 1024
"""Larger objects are not copied back and forth."""


@dataclass
class Home:
    """The place whose object a variable names."""

    place: ir.Place
    pins: list[ir.Let] = field(default_factory=list)  # indexes, as they were when the variable got its value
    is_used: bool = False


@dataclass
class Pending:
    """What a statement has changed so far, and what it may change."""

    written: list[tuple[str, ast.expr]]
    allowed: set[ast.expr]
    statement: ast.stmt | None


def is_moved(home: ir.PlacePath, change: Change) -> bool:
    """True if another object may be at ``home`` after the change."""
    from .body import overlaps

    is_same_list = change.in_list and len(change.place) >= len(home)
    return len(change.place) <= len(home) and overlaps(a=change.place, b=home) and not is_same_list


class Homes:
    """Finds homes, and writes changed copies back."""

    def __init__(self, checker: BodyChecker) -> None:
        self.checker = checker
        self.written: list[tuple[str, ast.expr]] = []  # variables that this statement changes
        self.allowed: set[ast.expr] = set()  # what this statement can change last, after it has read everything
        self.statement: ast.stmt | None = None  # the running one, if changed copies are written back right after it
        self.pinned: dict[int, tuple[ir.Stmt, Home]] = {}  # by the id of the statement that gives the value
        self.open_changes = 0
        self.count = 0
        self.writes: list[tuple[str, ast.expr]] = []  # all changes, to check them again for the next round of a loop

    # ---- where an object is ----

    def index_name(self) -> str:
        """A new variable for an index."""
        self.count += 1
        return f"{self.count}_home"

    def of(self, value: ir.Expr) -> Home | None:
        """The home of a variable that gets ``value``."""
        if not is_mutable(value.type) or isinstance(value.type, OptionType) or value.type.size > LARGEST:
            return None
        if isinstance(value, ir.StructField) and isinstance(value.base, ir.Local) and is_temporary(value.base.name):
            pair = self.checker.lookup(value.base.name)
            return pair.part_homes.get(value.name) if pair is not None else None
        pins: list[ir.Let] = []
        place = self.pin(place=value, pins=pins)
        return Home(place=place, pins=pins) if place is not None else None

    def of_item(self, items: ir.Expr, item_type: ValueType, index: str, index_type: ValueType = U64) -> Home | None:
        """The home of the item at ``index``, a variable that never changes."""
        if not is_mutable(item_type) or isinstance(item_type, OptionType) or item_type.size > LARGEST:
            return None
        pins: list[ir.Let] = []
        place = self.pin(place=items, pins=pins)
        if place is None:
            return None
        return Home(place=ir.Index(base=place, index=ir.Local(name=index, type=index_type, span=items.span),
                                   type=item_type, span=items.span), pins=pins)

    def pin(self, place: ir.Expr, pins: list[ir.Let]) -> ir.Place | None:
        """The same place, where all indexes are constants or new variables."""
        match place:
            case ir.Local() | ir.FieldRef():
                return place
            case ir.StructField():
                base = self.pin(place=place.base, pins=pins)
                return replace(place, base=base) if base is not None else None
            case ir.Index():
                base = self.pin(place=place.base, pins=pins)
                if base is None or isinstance(place.index, ir.IntConst):
                    return replace(place, base=base) if base is not None else None
                name = self.index_name()
                pins.append(ir.Let(name=name, type=place.index.type, value=place.index, span=place.index.span))
                return replace(place, base=base,
                               index=ir.Local(name=name, type=place.index.type, span=place.index.span))
        return None

    def declare(self, variable: Variable, statement: ir.Let) -> None:
        """``statement`` gives a new variable its value."""
        variable.home = self.of(statement.value)
        if variable.home is not None:
            self.pinned[id(statement)] = (statement, variable.home)

    def with_pins(self, body: list[ir.Stmt]) -> list[ir.Stmt]:
        """Adds the indexes that are needed before their statements."""
        out: list[ir.Stmt] = []
        for statement in body:
            _, home = self.pinned.pop(id(statement), (None, None))
            if home is not None and home.is_used:
                out += home.pins
                if isinstance(statement, ir.Let) and home.pins:
                    statement.value = home.place  # each index is computed once
            out.append(statement)
        return out

    # ---- changes ----

    def start(self, s: ast.stmt) -> Pending:
        """Finds what ``s`` may change by another name. Nothing in ``s`` may
        read the home between the change and the end of the statement. Returns
        what is still to do for the statement around ``s``: the value of an
        assignment can contain statements, for example those of a ``lambda``."""
        outer = Pending(written=self.written, allowed=self.allowed, statement=self.statement)
        is_simple = isinstance(s, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Expr, ReturnValue))
        self.statement = s if is_simple else None
        self.written = []
        self.allowed = set()
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        match s:
            case ast.Assign():
                targets, value = s.targets, s.value
            case ast.AugAssign():
                targets = [s.target]
            case ast.Delete():
                targets = s.targets
            case ast.AnnAssign():
                targets, value = [s.target], s.value
            case ast.Expr():
                value = s.value
        for target in targets:
            self.allow(target)
        is_kept = all(isinstance(target, ast.Name) for target in targets)
        if is_kept and isinstance(value, ast.Call):
            self.allowed |= {*value.args, *(keyword.value for keyword in value.keywords)}
            self.allow(value.func)
        return outer

    def allow(self, node: ast.expr) -> None:
        self.allowed.add(node)
        while isinstance(node, (ast.Attribute, ast.Subscript)):
            node = node.value
            self.allowed.add(node)

    def change(self, name: str, variable: Variable, is_part: bool, node: ast.expr) -> bool:
        """True if the change of the copy ``name`` can be written back."""
        if variable.home is None or (is_part and variable.has_shared_parts):
            return False
        if (node not in self.allowed
            and (self.statement is None or self.reads_home(node=self.statement, name=name, variable=variable))):
            return False
        self.written.append((name, node))
        self.open_changes += 1
        return True

    def reads_home(self, node: ast.AST, name: str, variable: Variable) -> bool:
        """True if ``node`` may read the object of ``name`` in another way
        than by this name. It would find the state before the change."""
        from .body import overlaps, path_of

        checker = self.checker
        if isinstance(node, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.NamedExpr)):
            return True
        root: ast.AST = node
        inner: list[ast.AST] = []
        while isinstance(root, (ast.Attribute, ast.Subscript)):
            if isinstance(root, ast.Subscript):
                inner.append(root.slice)
            root = root.value
        if not isinstance(root, ast.Name):
            return any(self.reads_home(node=child, name=name, variable=variable)
                       for child in ast.iter_child_nodes(node))
        if any(self.reads_home(node=index, name=name, variable=variable) for index in inner):
            return True
        if root.id == name:
            return False
        other = checker.lookup(root.id)
        if other is not None and (other.function is not None or not other.fresh or other.has_shared_parts):
            return True
        is_object = root.id in checker.accounts or (other is not None and is_mutable(other.type))
        if other is None and not is_object:
            return root.id in checker.args and is_mutable(checker.args[root.id].type)
        if not is_object:
            return False
        place = checker.quiet_value(node) if isinstance(node, ast.expr) else None
        path = path_of(place) if place is not None else None
        return path is None or any(overlaps(a=path, b=home) for home in self.all_homes(variable))

    def all_homes(self, variable: Variable | None) -> list[ir.PlacePath]:
        """Where the object is, and where the object around it is."""
        from .body import path_of

        homes: list[ir.PlacePath] = []
        while variable is not None and variable.home is not None:
            path = path_of(variable.home.place)
            assert path is not None
            homes.append(path)
            root = ir.root(variable.home.place)
            variable = self.checker.lookup(root.name) if isinstance(root, ir.Local) else None
        return homes

    def changes_inside(self, node: ast.expr | None) -> bool:
        """True if ``node`` contains a call like ``robot.stack.pop()`` that
        may change an object by another name."""
        for call in ast.walk(node) if node is not None else ():
            if isinstance(call, ast.Call) and any(self.has_home(value) for value in (call.func, *call.args)):
                info = self.checker.called_function(call)
                if info is not None and info.state == "new":
                    self.checker.fe.check_function(info)
                params = info.function.params if info is not None else []
                is_changing = isinstance(call.func, ast.Attribute) and call.func.attr in ("pop", "popitem", "setdefault")
                if is_changing or any(isinstance(p, ir.DataParam) and p.is_changed for p in params):
                    return True
        return False

    def has_home(self, node: ast.expr) -> bool:
        """True for ``robot`` and its parts, if ``robot`` names an item."""
        while isinstance(node, (ast.Attribute, ast.Subscript)):
            node = node.value
        variable = self.checker.lookup(node.id) if isinstance(node, ast.Name) else None
        return variable is not None and variable.home is not None

    def is_twin(self, name: str, variable: Variable) -> bool:
        """True after ``name = first``, where ``first`` was a new object that
        nothing else had, and while both are still the same object."""
        if not variable.fresh or variable.has_shared_parts or variable.home is None:
            return False
        flow = self.checker.flow
        is_current = name not in flow.moved and all(entry[0] != name for entry in flow.stale)
        return isinstance(variable.home.place, ir.Local) and is_current

    def check_complete(self) -> None:
        """A change that is not written back would be lost without a word."""
        assert self.open_changes == 0 and not self.written, "a changed copy was not written back"

    def write_back(
        self, outer: Pending, changes_before: int, stale_before: frozenset[tuple[str, ir.PlacePath]],
    ) -> list[ir.Stmt]:
        """Statements that store the changed copies at their homes."""
        written, self.written, self.allowed = self.written, outer.written, outer.allowed
        self.statement = outer.statement
        self.open_changes -= len(written)
        out: list[ir.Stmt] = []
        for name, node in dict(written).items():
            out += self.store(name=name, node=node, changes_before=changes_before, stale_before=stale_before)
        return out

    def store(
        self, name: str, node: ast.expr, changes_before: int, stale_before: frozenset[tuple[str, ir.PlacePath]],
    ) -> list[ir.Stmt]:
        from .body import path_of

        checker = self.checker
        changes = [change for change, _ in checker.object_changes[changes_before:]]
        names, out = [name], list[ir.Stmt]()
        variable = checker.lookup(name)
        # Then only `name` may change the object, not the names before it.
        is_twin = variable is not None and self.is_twin(name=name, variable=variable)
        while variable is not None and variable.home is not None:
            home = variable.home
            path = path_of(home.place)
            assert path is not None
            is_twin = is_twin and isinstance(home.place, ir.Local)
            if (not self.can_store(name=name, variable=variable, node=node, changes=changes, names=names,
                                   stale_before=stale_before)
                or not is_twin and not checker.check_mutable(place=home.place, node=node, is_home=True)):
                return []
            home.is_used = True
            self.writes.append((name, node))
            checker.copy_reads.append((name, (), node))
            out.append(ir.Assign(target=home.place, value=ir.Local(name=name, type=variable.type, span=home.place.span),
                                 span=home.place.span))
            own = ("", name)
            inner = [replace(change, place=(*path, *change.place[2:])) for change in changes if change.place[:2] == own]
            root = ir.root(home.place)
            if isinstance(root, ir.Local):
                names.append(root.name)
            stale = checker.flow.stale
            for change in inner:
                checker.apply_change(change)
            kept = {entry for entry in checker.flow.stale if entry in stale or entry[0] not in names}
            checker.flow = replace(checker.flow, stale=frozenset(kept))
            if not isinstance(root, ir.Local):
                break
            changes, name = inner, root.name
            variable = checker.lookup(name)
        # All these names see the change.
        kept = {entry for entry in checker.flow.stale if entry in stale_before or entry[0] not in names}
        checker.flow = replace(checker.flow, stale=frozenset(kept))
        return out

    def can_store(
        self, name: str, variable: Variable, node: ast.expr, changes: list[Change], names: list[str],
        stale_before: frozenset[tuple[str, ir.PlacePath]],
    ) -> bool:
        """The whole object is written back, so all of it must be up to date."""
        checker = self.checker
        assert variable.home is not None
        if variable.has_shared_parts:
            checker.changes_copy(node)
            return False
        others = [change for change in changes if change.place[0] != "" or change.place[1] not in names]
        is_changed = any(origin.after_change(change) is not None for origin in variable.origins for change in others)
        if is_changed or any(entry[0] == name for entry in stale_before):
            checker.out_of_date(name=name, node=node)
            return False
        if name in checker.flow.moved:
            self.moved(name=name, node=node)
            return False
        return True

    def moved(self, name: str, node: ast.expr) -> None:
        from .body import describe_path, path_of

        variable = self.checker.lookup(name)
        assert variable is not None and variable.home is not None
        path = path_of(variable.home.place)
        assert path is not None
        self.checker.diag.error(
            code="SC0411",
            message=f"`{shown_name(name)}` may not be at `{describe_path(path)}` any more, "
                    "so it cannot be changed here",
            node=node,
            hint="change it before the list gets, loses or moves items, or before the variable gets another value")

    def check_next_round(self, before: int, names_outside: set[str], moved_before: frozenset[str]) -> None:
        """What a round of a loop moves is moved in the next round."""
        for name, node in self.writes[before:]:
            if name in names_outside and name in self.checker.flow.moved and name not in moved_before:
                self.moved(name=name, node=node)
