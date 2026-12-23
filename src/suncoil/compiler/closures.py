"""Functions inside of functions.

A lambda is written out where it is called. A nested function becomes a
function of the program; what it uses from around it is passed on each call,
so it sees the current values, like in Python. ``with`` writes out a function
with ``@contextmanager`` around its body."""

from __future__ import annotations

import ast
from collections.abc import Iterator, Mapping, Sequence
from copy import copy, deepcopy
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from . import ir
from .diagnostics import Span
from .idioms import ReturnValue, is_simple, names_in, placed
from .typed import Literal, Typed, is_mutable
from .types import ValueType

if TYPE_CHECKING:
    from .body import BodyChecker
    from .frontend import FunctionInfo


@dataclass
class LocalFunction:
    """A variable whose value is a lambda or a nested function."""

    node: ast.Lambda | ast.FunctionDef
    parameters: list[ValueType] | None = None  # of `f: Callable[[u64], u64] = lambda ...`
    result: ValueType | None = None
    info: FunctionInfo | None = None
    captured: dict[str, ir.AccountParam | ir.DataParam] = field(default_factory=dict)


class _Replaced(ast.NodeTransformer):
    """Puts expressions in the place of names."""

    def __init__(self, values: dict[str, ast.expr]) -> None:
        self.values = values

    def visit_Name(self, node: ast.Name) -> ast.expr:
        value = self.values.get(node.id)
        if value is None:
            return node
        if isinstance(node.ctx, ast.Load):
            return deepcopy(value)
        return placed(new=ast.Name(id=value.id, ctx=node.ctx), like=node) if isinstance(value, ast.Name) else node

    def without(self, names: set[str]) -> _Replaced:
        """The same inside of a function that has these names itself."""
        return _Replaced({name: value for name, value in self.values.items() if name not in names})

    def visit_Lambda(self, node: ast.Lambda) -> ast.expr:
        node.body = self.without({arg.arg for arg in node.args.args}).visit(node.body)
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.stmt:
        name = self.values.get(node.name)
        inner = self.without(own_names(node))
        node.body = [inner.visit(stmt) for stmt in node.body]
        node.name = name.id if isinstance(name, ast.Name) else node.name
        return node


class _With(ast.With):
    """A ``with`` inside of others. Where its body is left, their parts after
    ``yield`` run, too."""

    before_return: Sequence[ast.stmt] = ()
    before_break: Sequence[ast.stmt] = ()


class _AfterBody(ast.NodeTransformer):
    """The body of ``with``, which runs ``before_return`` where it is left
    with ``return``, and ``before_break`` where it is left with ``break`` or
    ``continue`` of a loop around it."""

    def __init__(self, before_return: Sequence[ast.stmt], before_break: Sequence[ast.stmt], result: str) -> None:
        self.before_return = before_return
        self.before_break = before_break
        self.result = result

    def visit_With(self, node: ast.With) -> ast.stmt:
        """Its own part after ``yield`` comes first, so it has to add ours."""
        inner = placed(new=_With(items=node.items, body=node.body), like=node)
        old = node if isinstance(node, _With) else _With(items=[], body=[])
        inner.before_return = [*old.before_return, *self.before_return]
        inner.before_break = [*old.before_break, *self.before_break]
        return inner

    def visit_Return(self, node: ast.Return) -> list[ast.stmt]:
        after = [deepcopy(stmt) for stmt in self.before_return]
        if node.value is None or isinstance(node.value, ast.Constant):
            return [*after, node]
        kept = placed(new=ReturnValue(name=self.result, value=node.value), like=node)
        return [kept, *after, placed(new=ast.Return(ast.Name(id=self.result, ctx=ast.Load())), like=node)]

    def visit_Break(self, node: ast.Break) -> list[ast.stmt]:
        return [*(deepcopy(stmt) for stmt in self.before_break), node]

    def visit_Continue(self, node: ast.Continue) -> list[ast.stmt]:
        return [*(deepcopy(stmt) for stmt in self.before_break), node]

    def visit_For(self, node: ast.For) -> ast.stmt:
        return self.loop(node)

    def visit_While(self, node: ast.While) -> ast.stmt:
        return self.loop(node)

    def loop(self, node: ast.For | ast.While) -> ast.stmt:
        """``break`` in a loop inside of the body stays in the body."""
        inner = _AfterBody(before_return=self.before_return, before_break=(), result=self.result)
        node.body = [new for stmt in node.body for new in _statements(inner.visit(stmt))]
        node.orelse = [new for stmt in node.orelse for new in _statements(self.visit(stmt))]
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.stmt:
        return node


def _statements(found: ast.stmt | list[ast.stmt]) -> list[ast.stmt]:
    return found if isinstance(found, list) else [found]


def own_names(node: ast.FunctionDef) -> set[str]:
    """The parameters and variables of a function."""
    args = node.args
    names = {arg.arg for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]}
    names |= {args.vararg.arg} if args.vararg is not None else set()
    parts = [part for stmt in node.body for part in ast.walk(stmt)]
    names |= {part.name for part in parts if isinstance(part, ast.FunctionDef)}
    return names | {part.id for part in parts if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store)}


def free_names(node: ast.Lambda | ast.FunctionDef) -> set[str]:
    """The names that a function reads and does not define."""
    args = node.args
    own = {arg.arg for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]}
    own |= {args.vararg.arg} if args.vararg is not None else set()
    body: list[ast.AST] = [*node.body] if isinstance(node, ast.FunctionDef) else [node.body]
    read: set[str] = set()
    while body:
        part = body.pop()
        if isinstance(part, ast.Name):
            (read if isinstance(part.ctx, ast.Load) else own).add(part.id)
        elif isinstance(part, (ast.FunctionDef, ast.Lambda)):
            read |= free_names(part)
            own |= {part.name} if isinstance(part, ast.FunctionDef) else set()
        elif isinstance(part, (ast.ListComp, ast.GeneratorExp, ast.SetComp, ast.DictComp)):
            targets = {name for generator in part.generators for name in names_in(generator.target)}
            read |= names_in(part) - targets
        else:
            body += ast.iter_child_nodes(part)
    return read - own


class Closures:
    """The functions inside of one body."""

    def __init__(self, checker: BodyChecker) -> None:
        self.checker = checker
        self.diag = checker.diag
        self.active: list[ast.AST] = []  # lambdas and `with` functions that are being written out

    # ---- lambdas -----------------------------------------------------------

    def lambda_of(self, node: ast.expr) -> LocalFunction | None:
        """The lambda that ``node`` is, or that is the value of this name."""
        if isinstance(node, ast.Lambda):
            return LocalFunction(node)
        variable = self.checker.lookup(node.id) if isinstance(node, ast.Name) else None
        function = variable.function if variable is not None else None
        return function if function is not None and isinstance(function.node, ast.Lambda) else None

    def define_lambda(self, node: ast.Lambda, annotation: ast.expr | None) -> LocalFunction | None:
        """The value of ``f = lambda a: a + 1``. None after an error."""
        args = node.args
        if args.vararg or args.kwarg or args.kwonlyargs or args.posonlyargs:
            self.diag.error(code="SC0405", message="a lambda can only have plain parameters", node=node,
                            hint="write a function")
            return None
        changing = next((n for n in ast.walk(node.body) if isinstance(n, ast.NamedExpr)), None)
        not_constant = next((d for d in args.defaults if not self.checker.is_fixed_value(d)), None)
        if changing is not None:
            self.diag.error(code="SC0102", message="`:=` does not work in a lambda", node=changing,
                            hint="write a function")
            return None
        if not_constant is not None:
            self.diag.error(code="SC0404", message="the default value of a parameter must be a constant",
                            node=not_constant,
                            hint="a lambda can use the variables around it directly")
            return None
        if annotation is None:
            return LocalFunction(node)
        fe = self.checker.fe
        parts = annotation.slice.elts if isinstance(annotation, ast.Subscript) and isinstance(annotation.slice, ast.Tuple) \
            and fe.resolve(annotation.value) == "Callable" else []
        if len(parts) != 2 or not isinstance(parts[0], ast.List) or len(parts[0].elts) != len(args.args):
            self.diag.error(code="SC0301", message="this is not the type of the lambda", node=annotation,
                            hint="for example: Callable[[u64], u64], from typing")
            return None
        found = [fe.value_type(part) for part in [*parts[0].elts, parts[1]]]
        types = [t for t in found if t is not None]
        return LocalFunction(node=node, parameters=types[:-1], result=types[-1]) if len(types) == len(found) else None

    def apply(self, function: ast.expr, args: list[ast.expr], node: ast.expr) -> Typed | None:
        """``function(*args)``, for ``key=...`` and calls of lambdas."""
        local = self.lambda_of(function)
        call = placed(new=ast.Call(func=function, args=args, keywords=[]), like=node)
        return self.checker.expr(call) if local is None else self.call_lambda(function=local, call=call)

    def call_lambda(self, function: LocalFunction, call: ast.Call) -> Typed | None:
        """The value of the lambda, with the arguments in the place of its
        parameters."""
        node = function.node
        assert isinstance(node, ast.Lambda)
        if node in self.active:
            self.diag.error(code="SC0419", message=f"`{ast.unparse(call.func)}` calls itself", node=call,
                            hint="recursion is not supported, because Solana's call stack is small; use a loop")
            return None
        names = [arg.arg for arg in node.args.args]
        first_default = len(names) - len(node.args.defaults)
        what = ast.unparse(call.func) if isinstance(call.func, ast.Name) else "lambda"
        bound = self.checker.bind(call=call, what=what, params=names[:first_default], optional=names[first_default:])
        if bound is None:
            return None
        bound = dict(zip(names[first_default:], node.args.defaults)) | bound
        steps: list[ir.Stmt] = []
        values: dict[str, ast.expr] = {}
        for i, name in enumerate(names):
            argument = bound[name]
            t = function.parameters[i] if function.parameters is not None else None
            if t is None and self.can_replace(name=name, argument=argument, body=node.body, args=list(bound.values())):
                values[name] = argument
                continue
            variable = self.checker.idioms.temporary(name)
            step = self.checker.assign(target=placed(new=ast.Name(id=variable, ctx=ast.Store()), like=argument),
                                       value=argument, ann=t, span=Span.of(argument))
            if step is None:
                return None
            steps.append(step)
            values[name] = placed(new=ast.Name(id=variable, ctx=ast.Load()), like=argument)
        body = _Replaced(values).visit(deepcopy(node.body))
        self.active.append(node)
        result = (self.checker.expect(node=body, t=function.result) if function.result is not None
                  else self.checker.expr(body))
        self.active.pop()
        if result is None or not steps:
            return result
        if isinstance(result, Literal):
            return self.checker.value(body)  # it needs a type, which the error says
        if is_mutable(result.type) and not self.checker.is_fresh(result):
            self.diag.error(code="SC0411", message=f"`{what}` returns an object that is also stored elsewhere",
                            node=call,
                            hint=f"return a copy: `deepcopy({ast.unparse(node.body)})`")
            return None
        return ir.Compute(stmts=steps, result=result, type=result.type, span=Span.of(call))

    def can_replace(self, name: str, argument: ast.expr, body: ast.expr, args: list[ast.expr]) -> bool:
        """True if ``argument`` can stand in the body for ``name``, where it
        is computed later, or many times, or never."""
        targets = {n.id for n in ast.walk(body) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        targets |= {arg.arg for n in ast.walk(body) if isinstance(n, ast.Lambda) for arg in n.args.args}
        if targets & {name, *names_in(argument)}:
            return False
        if self.checker.idioms.is_constant(argument):
            return True
        if isinstance(argument, ast.Attribute) and is_simple(argument):
            calls = [n for n in ast.walk(body) if isinstance(n, ast.Call)]
            t = self.checker.type_of(argument)  # a list that no function can put another one in the place of
            return t is not None and is_mutable(t) and not any(self.checker.called_function(call) for call in calls)
        if not isinstance(argument, ast.Name) or any(isinstance(n, ast.NamedExpr) for arg in args for n in ast.walk(arg)):
            return False
        # An account, list or struct is the same object wherever it is named.
        t = self.checker.type_of(argument)
        return argument.id in self.checker.accounts or is_simple(body) or (t is not None and is_mutable(t))

    # ---- nested functions --------------------------------------------------

    def define(self, node: ast.FunctionDef) -> None:
        """``def`` inside of a function."""
        from .body import Variable
        if node.decorator_list:
            self.diag.error(code="SC0402", message="a nested function takes no decorator", node=node.decorator_list[0])
        if self.checker.check_new_name(name=node.name, target=node):
            unused = self.checker.placeholder
            self.checker.scopes[-1][node.name] = Variable(type=unused, function=LocalFunction(node))

    def info_of(self, function: LocalFunction, call: ast.AST) -> FunctionInfo | None:
        """The nested function as a function of the program."""
        node = function.node
        assert isinstance(node, ast.FunctionDef)
        fe = self.checker.fe
        captured: dict[str, ir.AccountParam | ir.DataParam] = {}
        functions: dict[str, LocalFunction] = {}
        if not self.capture(node=node, call=call, captured=captured, functions=functions):
            return None
        types = {name: p.type if isinstance(p, ir.DataParam) else p.account or p.kind for name, p in captured.items()}
        known = {name: p.type if isinstance(p, ir.DataParam) else p.account or p.kind for name, p in function.captured.items()}
        if function.info is None:
            info = fe.signature(fn=node, owner=None, outer=self.checker.title)
            function.info, function.captured = info, captured
            info.function.params += captured.values()
            info.captured = tuple(captured)
            info.functions = functions
            fe.local_functions.append(info)
        elif types != known:
            self.diag.error(code="SC0305",
                            message=f"`{node.name}` uses variables that have other types here than in an earlier call",
                            node=call,
                            hint="pass them as arguments")
            return None
        return function.info

    def capture(
        self, node: ast.Lambda | ast.FunctionDef, call: ast.AST, captured: dict[str, ir.AccountParam | ir.DataParam],
        functions: dict[str, LocalFunction],
    ) -> bool:
        """Collects what a nested function uses from the function around it."""
        checker = self.checker
        for name in sorted(free_names(node)):
            variable = checker.lookup(name)
            account = checker.accounts.get(name)
            problem = None
            if name in captured or name in functions:
                continue
            if variable is not None and variable.function is not None:
                functions[name] = variable.function
                if (variable.function.node is not node
                    and not self.capture(node=variable.function.node, call=call, captured=captured,
                                         functions=functions)):
                    return False
            elif variable is not None and variable.transaction is not None:
                problem = "an instruction of the transaction"
            elif variable is not None:
                captured[name] = ir.DataParam(name=name, type=variable.type, span=Span.of(node))
            elif name in checker.args:
                captured[name] = replace(checker.args[name])
            elif account is not None and account.is_self:
                problem = "`self` of an account"
            elif account is not None:
                captured[name] = replace(account, init=False, may_exist=False)
            elif checker.rest is not None and name == checker.rest.name:
                problem = "a list of accounts"
            if problem is not None:
                self.diag.error(code="SC0102", message=f"a nested function cannot use {problem} from outside: `{name}`",
                                node=call,
                                hint="write a function of the program, or a method, and pass what it needs")
                return False
        return True

    def check_unused(self, scope: Mapping[str, object]) -> None:
        """Errors in a nested function that nobody calls are errors, too."""
        from .body import Variable
        for variable in list(scope.values()):
            function = variable.function if isinstance(variable, Variable) else None
            if function is not None and isinstance(function.node, ast.FunctionDef) and function.info is None:
                info = self.info_of(function=function, call=function.node)
                if info is not None:
                    self.checker.fe.check_all(info)

    # ---- with --------------------------------------------------------------

    def with_statement(self, s: ast.With) -> Iterator[ast.stmt]:
        """``with guard(vault) as name: ...``"""
        item, *others = s.items
        body = s.body
        if others:
            body = [placed(new=ast.With(items=others, body=body), like=s)]  # what leaves it is added below
        call = item.context_expr
        name = call.func.id if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) else ""
        fe = self.checker.fe
        node = fe.context_managers.get(name) if fe.visible(name) else None
        if node is None or not isinstance(call, ast.Call):
            self.diag.error(code="SC0102",
                            message="`with` works with the program's own functions that have `@contextmanager`", node=s,
                            hint="there are no files or locks to clean up; a failure undoes the whole transaction")
            return
        if node in self.active:
            self.diag.error(code="SC0419", message=f"`{name}` uses itself", node=call)
            return
        parts = self.around_yield(node)
        if parts is None or Span.of(node).file != Span.of(s).file:
            if parts is not None:
                self.diag.error(code="SC0102", message=f"`{name}` is defined in another file", node=call,
                                hint="`with` needs its function in the same file")
            return
        before, yielded, after = parts
        args = node.args.args
        first_default = len(args) - len(node.args.defaults)
        names = [arg.arg for arg in args]
        bound = self.checker.bind(call=call, what=name, params=names[:first_default], optional=names[first_default:])
        if bound is None:
            return
        bound = dict(zip(names[first_default:], node.args.defaults)) | bound
        values: dict[str, ast.expr] = {}
        for local in sorted(own_names(without_functions(node)) - set(names)):
            values[local] = ast.Name(id=self.checker.idioms.temporary(local), ctx=ast.Load())
        for arg in args:
            argument = bound[arg.arg]
            if isinstance(argument, ast.Name) and argument.id in self.checker.accounts:
                values[arg.arg] = argument
                continue
            with_type = ast.AnnAssign(target=ast.Name(id=self.checker.idioms.temporary(arg.arg), ctx=ast.Store()),
                                      annotation=arg.annotation or ast.Constant(value=None), value=argument, simple=1)
            assert isinstance(with_type.target, ast.Name)
            yield placed(new=with_type, like=argument)
            values[arg.arg] = ast.Name(id=with_type.target.id, ctx=ast.Load())
        renamed = _Replaced({name: placed(new=value, like=call) for name, value in values.items()})
        self.active.append(node)
        for stmt in before:
            yield from self.checker.idioms.statements(renamed.visit(deepcopy(stmt)))
        after = [renamed.visit(deepcopy(stmt)) for stmt in after]
        if item.optional_vars is not None:
            if yielded is None:
                self.diag.error(code="SC0409", message=f"`{name}` yields no value", node=item.optional_vars,
                                hint=f"write `with {ast.unparse(call)}:`")
                return
            value = renamed.visit(deepcopy(yielded))
            yield from self.checker.idioms.statements(placed(new=ast.Assign(targets=[item.optional_vars], value=value),
                                                             like=s))
        outer = s if isinstance(s, _With) else _With(items=[], body=[])
        leaving = _AfterBody(before_return=[*after, *outer.before_return], before_break=[*after, *outer.before_break],
                             result=self.checker.idioms.temporary("result"))
        self.active.pop()
        for stmt in body:
            for new in _statements(leaving.visit(deepcopy(stmt))):
                yield from self.checker.idioms.statements(new)
        if not self.never_ends(body):
            self.active.append(node)
            for stmt in after:
                yield from self.checker.idioms.statements(stmt)
            self.active.pop()

    @staticmethod
    def never_ends(body: Sequence[ast.stmt]) -> bool:
        return isinstance(body[-1], (ast.Return, ast.Raise, ast.Break, ast.Continue))

    def around_yield(self, node: ast.FunctionDef) -> tuple[list[ast.stmt], ast.expr | None, list[ast.stmt]] | None:
        """What a ``@contextmanager`` does before and after its ``yield``."""
        body = list(node.body)
        before: list[ast.stmt] = []
        while body:
            stmt = body.pop(0)
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Yield):
                if not any(isinstance(n, (ast.Yield, ast.YieldFrom, ast.Return)) for n in own_parts([*before, *body])):
                    return before, stmt.value.value, body
                break
            if isinstance(stmt, ast.Try) and not stmt.handlers and not stmt.orelse and not body:
                body = [*stmt.body, *stmt.finalbody]  # a failure undoes everything, so `finally` is what comes next
                continue
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and not before:
                continue  # the docstring
            before.append(stmt)
        self.diag.error(code="SC0102", message=f"`{node.name}` needs exactly one `yield`, as a statement of its own",
                        node=node,
                        hint="the part before `yield` runs before the body of `with`, and the part after it, after")
        return None


def own_parts(stmts: Sequence[ast.stmt]) -> Iterator[ast.AST]:
    """All parts of ``stmts`` that are not in a function inside of them."""
    for part in stmts:
        if not isinstance(part, ast.FunctionDef):
            yield from _parts_of(part)


def _parts_of(node: ast.AST) -> Iterator[ast.AST]:
    yield node
    for child in ast.iter_child_nodes(node):
        if not isinstance(child, (ast.FunctionDef, ast.Lambda)):
            yield from _parts_of(child)


def without_functions(fn: ast.FunctionDef) -> ast.FunctionDef:
    """``fn`` with only the names of its nested functions."""
    new = deepcopy(fn)
    for part in ast.walk(new):
        if isinstance(part, ast.FunctionDef) and part is not new:
            part.args, part.body = (ast.arguments(posonlyargs=[], args=[], vararg=None, kwonlyargs=[], kw_defaults=[],
                                                  kwarg=None, defaults=[]), [])
    return new


def without_star(fn: ast.FunctionDef) -> ast.FunctionDef:
    """``fn`` without its ``*args``."""
    new = copy(fn)
    new.args = copy(fn.args)
    new.args.vararg = None
    return new
