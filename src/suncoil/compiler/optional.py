"""``referrer: Profile | None``: accounts that a transaction can leave out.

Every use has to come after a check, as type checkers for Python want it, too.
So a missing account is an error of the compiler, and not one that a user of
the program meets.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterable

from .diagnostics import Diagnostics

Names = frozenset[str]


class Presence:
    """Finds uses of optional accounts that may be missing. ``Names`` are the
    accounts that are known to be there."""

    def __init__(self, optional: Iterable[str], diag: Diagnostics, is_require: Callable[[ast.expr], bool]) -> None:
        self.optional = frozenset(optional)
        self.diag = diag
        self.is_require = is_require

    # ---- statements --------------------------------------------------------

    def block(self, statements: Iterable[ast.stmt], known: Names) -> Names | None:
        """What is known at the end; None if the end is never reached."""
        now: Names | None = known
        for s in statements:
            now = self.statement(s=s, known=now if now is not None else known)
            if now is None:
                return None
        return now

    def statement(self, s: ast.stmt, known: Names) -> Names | None:
        match s:
            case ast.If():
                self.expression(node=s.test, known=known)
                ends = [self.block(statements=s.body, known=known | self.facts(test=s.test, outcome=True)),
                        self.block(statements=s.orelse, known=known | self.facts(test=s.test, outcome=False))]
                reached = [end for end in ends if end is not None]
                return frozenset.intersection(*reached) if reached else None
            case ast.While():
                self.expression(node=s.test, known=known)
                self.block(statements=s.body, known=known | self.facts(test=s.test, outcome=True))
                self.block(statements=s.orelse, known=known)
                return known
            case ast.For():
                self.expression(node=s.iter, known=known)
                self.block(statements=s.body, known=known)
                self.block(statements=s.orelse, known=known)
                return known
            case ast.With():
                for item in s.items:
                    self.expression(node=item.context_expr, known=known)
                return self.block(statements=s.body, known=known)
            case ast.Match():
                self.expression(node=s.subject, known=known)
                for case in s.cases:
                    guard = case.guard
                    self.children(node=case.pattern, known=known)
                    if guard is not None:
                        self.expression(node=guard, known=known)
                    self.block(statements=case.body,
                               known=known | self.facts(test=guard, outcome=True) if guard is not None else known)
                return known
            case ast.FunctionDef():
                self.block(statements=s.body, known=known)  # an account parameter never changes
                return known
            case ast.Assert():
                self.expression(node=s.test, known=known)
                return known | self.facts(test=s.test, outcome=True)
            case ast.Expr(value=ast.Call() as call) if call.args and self.is_require(call.func):
                self.children(node=call, known=known)
                return known | self.facts(test=call.args[0], outcome=True)
        self.children(node=s, known=known)
        return None if isinstance(s, (ast.Return, ast.Raise, ast.Break, ast.Continue)) else known

    # ---- expressions -------------------------------------------------------

    def children(self, node: ast.AST, known: Names) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                self.expression(node=child, known=known)
            elif isinstance(child, ast.stmt):
                self.statement(s=child, known=known)
            else:
                self.children(node=child, known=known)

    def expression(self, node: ast.expr, known: Names) -> None:
        match node:
            case ast.Name():
                if node.id in self.optional and node.id not in known:
                    self.missing(node)
            case ast.Compare() if self.tested(node) is not None:
                pass
            case ast.BoolOp():
                for value in node.values:
                    self.expression(node=value, known=known)
                    known |= self.facts(test=value, outcome=isinstance(node.op, ast.And))
            case ast.IfExp():
                self.expression(node=node.test, known=known)
                self.expression(node=node.body, known=known | self.facts(test=node.test, outcome=True))
                self.expression(node=node.orelse, known=known | self.facts(test=node.test, outcome=False))
            case ast.ListComp() | ast.SetComp() | ast.GeneratorExp():
                self.expression(node=node.elt, known=self.generators(generators=node.generators, known=known))
            case ast.DictComp():
                inside = self.generators(generators=node.generators, known=known)
                self.expression(node=node.key, known=inside)
                self.expression(node=node.value, known=inside)
            case _:
                self.children(node=node, known=known)

    def generators(self, generators: list[ast.comprehension], known: Names) -> Names:
        """What is known about the accounts where an item is made."""
        for generator in generators:
            self.expression(node=generator.iter, known=known)
            for test in generator.ifs:
                self.expression(node=test, known=known)
                known |= self.facts(test=test, outcome=True)
        return known

    def missing(self, node: ast.Name) -> None:
        self.diag.error(code="SC0423", message=f"the account `{node.id}` may be missing here", node=node,
                        hint=f"use it inside of `if {node.id} is not None:`, or after `require({node.id} is not None, \"...\")`")

    # ---- tests -------------------------------------------------------------

    def tested(self, node: ast.expr) -> tuple[str, bool] | None:
        """The account in ``account is None``, and False; or in ``account is
        not None``, and True."""
        if not isinstance(node, ast.Compare) or len(node.ops) != 1 or not isinstance(node.ops[0], (ast.Is, ast.IsNot)):
            return None
        left, right = node.left, node.comparators[0]
        is_none = isinstance(right, ast.Constant) and right.value is None
        if not is_none or not isinstance(left, ast.Name) or left.id not in self.optional:
            return None
        return left.id, isinstance(node.ops[0], ast.IsNot)

    def facts(self, test: ast.expr, outcome: bool) -> Names:
        """The accounts that are there if ``test`` is ``outcome``."""
        found = self.tested(test)
        if found is not None:
            name, is_there_if = found
            return frozenset([name]) if is_there_if == outcome else frozenset()
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            return self.facts(test=test.operand, outcome=not outcome)
        if isinstance(test, ast.BoolOp):
            parts = [self.facts(test=value, outcome=outcome) for value in test.values]
            # `a and b` is true if both are, but false if only one is.
            is_all = isinstance(test.op, ast.And) == outcome
            return frozenset.union(*parts) if is_all else frozenset.intersection(*parts)
        return frozenset()
