"""Random programs that run twice: compiled, and as plain Python.

``Writer`` writes a program. ``run_in_python`` executes the same text with
integers that check their range like the compiled ones. Everything else is
Python itself, also what happens when two names mean the same list. So the
compiled program must do the same, or the compiler must reject it."""

from __future__ import annotations

import ast
import builtins
import random
from collections.abc import Callable, Iterable
from copy import deepcopy
from typing import Any

RANGES = {f"{sign}{bits}": (0, 2**bits - 1) if sign == "u" else (-(2 ** (bits - 1)), 2 ** (bits - 1) - 1)
          for sign in "ui" for bits in (8, 16, 32, 64, 128)}
TYPES = ["u8", "u16", "u64", "u128", "i8", "i32", "i64"]
LISTS = {"Numbers": ("u16", 5), "Signed": ("i32", 4)}
MAX_TEXT = 60
OPERATORS = ["+", "+", "-", "-", "*", "//", "%", "&", "|", "^"]

Expression = Callable[[], str]

HEADER = f'''
from copy import deepcopy
from typing import Annotated
from suncoil import Exactly, Init, Max, Mut, Payer, account, instruction, mul_div, mul_div_up, struct
from suncoil import {", ".join(RANGES)}

@struct
class Pair:
    a: u8
    b: i64

@struct
class Box:
    pair: Pair
    items: Annotated[list[u16], Max(5)]

@account
class State:
    count: u64
    small: i8
    flag: bool
    maybe: u32 | None
    pair: Pair
    box: Box
    numbers: Annotated[list[u16], Max(5)]
    signed: Annotated[list[i32], Max(4)]
    pairs: Annotated[list[Pair], Max(4)]
    text: Annotated[str, Max({MAX_TEXT})]

    def bump(self, by: u8) -> u64:
        self.count += u64(by)
        return self.count

    def first(self) -> Pair:
        return self.pairs[0]

TABLE: Annotated[list[u16], Exactly(5)] = [3, 65535, 0, 1, 7]
PAIRS: Annotated[list[Pair], Exactly(2)] = [Pair(1, -5), Pair(255, 9)]

@instruction
def create(payer: Payer, state: Init[State]) -> None:
    pass

@instruction
def fill(state: Mut[State], x: u64, y: i64, z: u8) -> i64:
    state.count = x % 1000
    state.small = 5
    state.flag = z > 100
    state.maybe = u32(z)
    state.pair = Pair(z, y % 100)
    state.box = Box(Pair(1, -1), [3, 1, 2])
    state.numbers = [7, u16(z), 7]
    state.signed = [-5, i32(y % 9)]
    state.pairs = [Pair(1, 2), Pair(z, 3)]
    state.text = "4"
    return 0

def change_pair(state: Mut[State], pair: Pair, by: i64) -> i64:
    state.pair.b += by
    return pair.b

def total(items: Annotated[list[u16], Max(5)]) -> u64:
    result: u64 = 0
    for item in items:
        result += u64(item)
    return result
'''


# ---- Writing programs ---------------------------------------------------


class Writer:
    """Writes random functions. ``scopes`` has the type of each variable."""

    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.scopes: list[dict[str, str]] = []
        self.lines: list[str] = []
        self.names = 0
        self.loops = 0

    def program(self, functions: int) -> str:
        return HEADER + "\n".join(self.function(i) for i in range(functions))

    def function(self, number: int) -> str:
        self.scopes, self.lines, self.names = [{"x": "u64", "y": "i64", "z": "u8"}], [], 0
        self.block(self.rng.randrange(4, 10), 1)
        result = self.number("i64", 2)
        head = f"\n@instruction\ndef run_{number}(state: Mut[State], x: u64, y: i64, z: u8) -> i64:\n"
        return head + "\n".join(self.lines) + f"\n    return {result}\n"

    def emit(self, depth: int, line: str) -> None:
        self.lines.append("    " * depth + line)

    def new_name(self, type_name: str) -> str:
        self.names += 1
        name = f"v{self.names}"
        self.scopes[-1][name] = type_name
        return name

    def variables(self, type_name: str) -> list[str]:
        return [name for scope in self.scopes for name, t in scope.items() if t == type_name]

    def block(self, count: int, depth: int) -> None:
        self.scopes.append({})
        for _ in range(count):
            self.statement(depth)
        self.scopes.pop()

    def statement(self, depth: int) -> None:
        choices: list[Callable[[int], None]] = [
            self.define, self.define, self.define_shared, self.define_shared, self.assign, self.assign, self.assign,
            self.change_list, self.change_list, self.change_pair, self.change_pair, self.set_text,
        ]
        if depth < 4:
            choices += [self.write_if, self.write_if, self.write_for, self.write_while]
        self.rng.choice(choices)(depth)

    def define(self, depth: int) -> None:
        t = self.rng.choice(TYPES)
        value = str(self.literal(t)) if self.rng.random() < 0.3 else self.number(t, 2)
        self.emit(depth, f"{self.new_name('?')}: {t} = {value}")
        self.scopes[-1][f"v{self.names}"] = t

    def define_shared(self, depth: int) -> None:
        """A name for a list or a struct that exists already, or for a new one."""
        t = self.rng.choice(["Pair", "Pair", "Numbers", "Numbers", "Signed", "Box"])
        value = self.shared(t)
        if value.startswith("["):
            item, size = LISTS[t]
            line = f": Annotated[list[{item}], Max({size})] = {value}"
        else:
            line = f" = {value}"
        self.emit(depth, self.new_name(t) + line)

    def shared(self, t: str) -> str:
        """An expression for a value that can be changed in place."""
        if self.rng.random() < 0.15:
            return f"deepcopy({self.place(t)})"
        if self.rng.random() < 0.7:
            return "state.first()" if t == "Pair" and self.rng.random() < 0.1 else self.place(t)
        if t == "Pair":
            return f"Pair({self.number('u8', 1)}, {self.number('i64', 1)})"
        if t == "Box":
            return f"Box({self.shared('Pair')}, {self.place('Numbers')})"
        return "[" + ", ".join(self.number(LISTS[t][0], 1) for _ in range(self.rng.randrange(1, 4))) + "]"

    def place(self, t: str) -> str:
        """Where such a value is stored already."""
        places = {"Pair": ["state.pair", "state.box.pair", "state.pairs[0]", "state.pairs[-1]"],
                  "Numbers": ["state.numbers", "state.box.items"], "Signed": ["state.signed"], "Box": ["state.box"]}[t]
        inside = {"Pair": "pair", "Numbers": "items"}.get(t)
        places = places + self.variables(t) * 2
        places += ["PAIRS[0]"] if t == "Pair" and self.rng.random() < 0.1 else []
        places += [f"{box}.{inside}" for box in self.variables("Box") if inside]
        return self.rng.choice(places)

    def number_place(self) -> tuple[str, str]:
        """Something with a number that can be assigned, and its type."""
        kind = self.rng.random()
        locals_ = [(name, t) for scope in self.scopes for name, t in scope.items() if t in RANGES and name.startswith("v")]
        if kind < 0.35 and locals_:
            return self.rng.choice(locals_)
        if kind < 0.5:
            return "state.count", "u64"
        if kind < 0.6:
            return "state.small", "i8"
        if kind < 0.85:
            field, t = self.rng.choice([("a", "u8"), ("b", "i64")])
            return f"{self.place('Pair')}.{field}", t
        name = self.rng.choice(["Numbers", "Signed"])
        return f"{self.place(name)}[{self.index()}]", LISTS[name][0]

    def assign(self, depth: int) -> None:
        place, t = self.number_place()
        action = self.rng.random()
        if action < 0.4:
            self.emit(depth, f"{place} = {self.number(t, 2)}")
        elif action < 0.8:
            self.emit(depth, f"{place} {self.rng.choice(['+=', '-=', '*=', '//=', '%=', '|=', '^='])} {self.number(t, 1)}")
        elif action < 0.9:
            self.emit(depth, f"{place} += 1 if {self.condition(1)} else 2")
        else:
            self.emit(depth, self.rng.choice([
                f"state.flag = {self.condition(2)}", "state.maybe = None", f"state.maybe = {self.number('u32', 1)}",
                f"state.bump({self.number('u8', 1)})",
            ]))

    def change_list(self, depth: int) -> None:
        t = self.rng.choice(["Numbers", "Numbers", "Signed"])
        item = LISTS[t][0]
        items, value, index = self.place(t), self.number(item, 1), self.index()
        self.emit(depth, self.rng.choice([
            f"{items}.append({value})", f"{items}.append({value})", f"{items}.insert({self.number('u64', 0)} % 4, {value})",
            f"{items}.pop()", f"{items}.pop({index})", f"del {items}[{index}]", f"{items}.remove({value})",
            f"{items}.extend({self.place(t)})", f"{items}.extend({self.part(t)})", f"{items} = {self.part(t)}", f"{items}.clear()", f"{items} = {self.shared(t)}" if "." in items else
            f"{items}.append({value})", f"{items}[{index}] = {value}",
        ]))

    def part(self, t: str) -> str:
        """A slice."""
        bounds = [self.rng.choice(["", "0", "1", "2", "4", "9", f"{self.number('u64', 0)} % 5"]) for _ in range(2)]
        return f"{self.place(t)}[{bounds[0]}:{bounds[1]}]"

    def change_pair(self, depth: int) -> None:
        pair = self.shared("Pair")
        self.emit(depth, self.rng.choice([
            f"state.pairs.append({pair})", f"state.pairs.append({pair})", f"state.pairs.insert(0, {pair})",
            f"state.pairs.pop({self.index()})", f"state.pairs[{self.index()}] = {pair}", f"state.pair = {pair}",
            f"state.box.pair = {pair}", f"state.box = {self.shared('Box')}",
            f"state.count = u64(abs(change_pair(state, {pair}, {self.number('i64', 1)}) % 1000))",
        ]))

    def set_text(self, depth: int) -> None:
        t = self.rng.choice(TYPES)
        parts = f"{{{self.number(t, 0)}}}-{{{self.condition(0)}}}"
        self.emit(depth, self.rng.choice([f'state.text = f"{parts}"', f'state.text += f"{parts}"', 'state.text = "é!"']))

    def write_if(self, depth: int) -> None:
        self.emit(depth, f"if {self.condition(2)}:")
        self.block(self.rng.randrange(1, 4), depth + 1)
        if self.rng.random() < 0.3:
            self.leave(depth + 1)
        if self.rng.random() < 0.5:
            self.emit(depth, "else:")
            self.block(self.rng.randrange(1, 3), depth + 1)

    def leave(self, depth: int) -> None:
        choices = [f"return {self.number('i64', 1)}", 'raise ValueError("stop")']
        self.emit(depth, self.rng.choice(choices + ["break", "continue", "break", "continue"] * bool(self.loops)))

    def write_for(self, depth: int) -> None:
        t = self.rng.choice(["Numbers", "Signed", "Pair", "range", "range"])
        self.scopes.append({})
        if t == "range":
            head = f"for {self.new_name('u64')} in range({self.rng.randrange(1, 5)}):"
        else:
            items = "state.pairs" if t == "Pair" else self.place(t)
            index = self.new_name("u64")
            name = self.new_name("Pair" if t == "Pair" else LISTS[t][0])
            if self.rng.random() < 0.5:
                head = f"for {index}, {name} in enumerate({items}):"
            else:
                head = f"for {name} in {items}:"
                del self.scopes[-1][index]
        self.emit(depth, head)
        self.body_of_loop(depth)
        self.scopes.pop()

    def write_while(self, depth: int) -> None:
        counter = self.new_name("?")  # nothing else changes it, so the loop ends
        self.emit(depth, f"{counter}: u8 = 0")
        self.emit(depth, f"while {counter} < {self.rng.randrange(1, 5)} and {self.condition(1)}:")
        self.emit(depth + 1, f"{counter} += 1")
        self.body_of_loop(depth)

    def body_of_loop(self, depth: int) -> None:
        self.loops += 1
        self.block(self.rng.randrange(1, 4), depth + 1)
        self.loops -= 1

    # ---- expressions ----

    def literal(self, t: str) -> int:
        low, high = RANGES[t]
        near = [low, high, low + 1, high - 1, 0, 1, 2, 3, 7, 10, self.rng.randrange(low, high + 1)]
        return self.rng.choice([n for n in near if low <= n <= high] + [1, 2, 3, 5] * 3)

    def index(self) -> str:
        return self.rng.choice(["0", "0", "1", "-1", "-1", "-2", f"({self.number('u64', 0)} % 3)"])

    def atom(self, t: str) -> str:
        found: list[Expression] = [lambda name=name: name for name in self.variables(t) * 2]  # type: ignore[misc]
        found += {
            "u64": [lambda: "state.count", lambda: "len(state.numbers)",
                    lambda: f"total({self.place('Numbers')})"],
            "i8": [lambda: "state.small"],
            "u8": [lambda: f"{self.place('Pair')}.a"],
            "i64": [lambda: f"{self.place('Pair')}.b", lambda: f"PAIRS[{self.rng.choice(['0', '-1', 'state.count % 3'])}].b"],
            "u16": [lambda: f"{self.place('Numbers')}[{self.index()}]", lambda: f"TABLE[{self.index()}]",
                    lambda: f"{self.part('Numbers')}[0]", lambda: f"TABLE[{self.rng.choice(['1:', ':3', '2:4'])}][-1]"],
            "i32": [lambda: f"{self.place('Signed')}[{self.index()}]"],
            "u32": [lambda: "(u32(7) if state.maybe is None else state.maybe)"],
        }.get(t, [])
        return self.rng.choice([*found, lambda: f"{t}({self.literal(t)})"])()

    def right_side(self, t: str, depth: int) -> str:
        """A bare number may stand next to something that has a type."""
        if self.rng.random() < 0.3:
            return str(self.rng.choice([1, 2, 3, 7, 100]))
        return self.number(t, depth)

    def number(self, t: str, depth: int) -> str:
        """An expression of this type."""
        if depth == 0:
            return self.atom(t)
        down = depth - 1
        choices: list[Expression] = [
            lambda: f"({self.number(t, down)} {self.rng.choice(OPERATORS)} {self.right_side(t, down)})",
            lambda: f"({self.number(t, down)} {self.rng.choice(OPERATORS)} {self.right_side(t, down)})",
            lambda: f"({self.number(t, down)} {self.rng.choice(['<<', '>>'])} "
                    f"{self.rng.choice(['1', '3', '9', self.atom('u8')])})",
            lambda: f"{self.rng.choice(['min', 'max'])}({self.number(t, down)}, {self.number(t, 0)})",
            lambda: f"({self.number(t, down)} if {self.condition(down)} else {self.number(t, 0)})",
            lambda: f"{t}({self.number(self.rng.choice(TYPES), down)})",
            lambda: self.atom(t),
        ]
        if t[0] == "u":
            choices.append(lambda: f"{self.rng.choice(['mul_div', 'mul_div_up'])}"
                                   f"({self.number(t, down)}, {self.atom(t)}, {self.atom(t)})")
        else:
            choices += [lambda: f"(-{self.number(t, down)})", lambda: f"(~{self.number(t, down)})"]
        return self.rng.choice(choices)()

    def compare(self, depth: int) -> str:
        t = self.rng.choice(TYPES)
        return f"({self.number(t, depth)} {self.rng.choice(['<', '<=', '>', '>=', '==', '!='])} {self.right_side(t, 0)})"

    def condition(self, depth: int) -> str:
        choices: list[Expression] = [
            lambda: self.compare(depth), lambda: self.compare(depth), lambda: self.compare(depth),
            lambda: "state.flag", lambda: "(state.maybe is None)", lambda: '(state.text < "5")',
            lambda: f"({self.number('u16', 0)} in {self.place('Numbers')})",
            lambda: f"({self.place('Pair')} == {self.place('Pair')})",
            lambda: f"({self.place('Signed')} != {self.place('Signed')})",
        ]
        if depth > 0:
            choices += [
                lambda: f"({self.condition(depth - 1)} {self.rng.choice(['and', 'or'])} {self.condition(depth - 1)})",
                lambda: f"(not {self.condition(depth - 1)})",
            ]
        return self.rng.choice(choices)()


# ---- Running them as Python ----------------------------------------------


class Stopped(Exception):
    """Where the compiled program fails."""


class Integer(int):
    """An integer with a range. Results of operators have the same range."""

    low: int
    high: int

    def __new__(cls, value: int) -> Integer:
        if not cls.low <= int(value) <= cls.high:
            raise Stopped(f"{int(value)} is not in {cls.__name__}")
        return super().__new__(cls, int(value))


def _operator(name: str) -> Callable[..., Integer]:
    function = getattr(int, name)

    def run(self: Integer, *others: int) -> Integer:
        for other in others:
            assert type(other) in (int, type(self)) or "shift" in name, "the program mixes types"
        return type(self)(function(int(self), *(int(other) for other in others)))
    return run


for _name in ("add", "sub", "mul", "floordiv", "mod", "and", "or", "xor"):
    setattr(Integer, f"__{_name}__", _operator(f"__{_name}__"))
    setattr(Integer, f"__r{_name}__", _operator(f"__r{_name}__"))
for _name in ("lshift", "rshift", "neg", "abs", "invert"):
    setattr(Integer, f"__{_name}__", _operator(f"__{_name}__"))

INTEGERS: dict[str, type[Integer]] = {
    name: type(name, (Integer,), {"low": low, "high": high}) for name, (low, high) in RANGES.items()}


class Items(list[Any]):
    """A list with a largest size, whose items have a type."""

    def __init__(self, item: Any, size: int, values: Iterable[Any] = ()) -> None:
        super().__init__(fit(item, value) for value in values)
        self.item, self.size = item, size
        self.check()

    def check(self) -> None:
        if len(self) > self.size:
            raise Stopped("the list is full")

    def append(self, value: Any) -> None:
        super().append(fit(self.item, value))
        self.check()

    def insert(self, index: Any, value: Any) -> None:
        super().insert(index, fit(self.item, value))
        self.check()

    def extend(self, values: Iterable[Any]) -> None:
        super().extend([fit(self.item, value) for value in values])
        self.check()


def fit(annotation: Any, value: Any) -> Any:
    """The value of a field or variable with this annotation."""
    if isinstance(annotation, type) and issubclass(annotation, Integer):
        return annotation(value)
    if isinstance(annotation, tuple):
        kind, item, size = annotation
        if kind == "optional":
            return None if value is None else fit(item, value)
        if kind == "text":
            if len(value.encode()) > size:
                raise Stopped("the text is too long")
            return value
        return value if isinstance(value, Items) else Items(item, size, value)
    return value


class Object:
    """Base of the structs: fields fit their types, and ``==`` compares them."""

    fields: dict[str, Any]

    def __init__(self, *values: Any) -> None:
        for name, value in zip(self.fields, values, strict=True):
            setattr(self, name, value)

    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name, fit(self.fields[name], value))

    def __eq__(self, other: object) -> bool:
        return plain(self) == plain(other)


class _Translate(ast.NodeTransformer):
    """Turns annotations into values, and checks where Python would not."""

    def annotation(self, node: ast.expr) -> ast.expr:
        text = ast.unparse(node)
        for name in ("Mut", "Init"):
            text = text.removeprefix(f"{name}[").removesuffix("]") if text.startswith(f"{name}[") else text
        if text.startswith("Annotated[list["):
            item, size = text.removeprefix("Annotated[list[").removesuffix(")]").replace("Exactly", "Max").split("], Max(")
            text = f"('list', {item}, {size})"
        elif text.startswith("Annotated[str"):
            text = f"('text', None, {text.removeprefix('Annotated[str, Max(').removesuffix(')]')})"
        elif text.endswith(" | None"):
            text = f"('optional', {text.removesuffix(' | None')}, 0)"
        return ast.parse(text, mode="eval").body

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.stmt:
        self.generic_visit(node)
        if node.value is None:
            node.annotation = self.annotation(node.annotation)
            return node
        value = ast.Call(ast.Name("fit", ast.Load()), [self.annotation(node.annotation), node.value], [])
        return ast.Assign([node.target], value)

    def visit_AugAssign(self, node: ast.AugAssign) -> ast.stmt:
        self.generic_visit(node)
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.stmt:
        self.generic_visit(node)
        node.returns = None
        for argument in node.args.args:
            argument.annotation = None
        return node


def _struct(cls: type) -> type:
    """``@struct`` and ``@account``"""
    methods = {name: value for name, value in vars(cls).items() if callable(value)}
    return type(cls.__name__, (Object,), {**methods, "fields": dict(cls.__annotations__)})


def _mul_div(a: Integer, b: int, divisor: int) -> Integer:
    return type(a)(int(a) * int(b) // int(divisor))


def _mul_div_up(a: Integer, b: int, divisor: int) -> Integer:
    return type(a)(-(-int(a) * int(b) // int(divisor)))


class Model:
    """The program as Python, with one ``State``."""

    def __init__(self, source: str) -> None:
        tree = ast.fix_missing_locations(_Translate().visit(ast.parse(source)))
        tree.body = [node for node in tree.body if not isinstance(node, ast.ImportFrom)]
        self.names: dict[str, Any] = {
            **INTEGERS, "fit": fit, "deepcopy": deepcopy, "struct": _struct, "account": _struct, "instruction": lambda function: function,
            "mul_div": _mul_div, "mul_div_up": _mul_div_up, "len": lambda value: INTEGERS["u64"](builtins.len(value)),
            "range": lambda stop: [INTEGERS["u64"](i) for i in builtins.range(stop)],
            "enumerate": lambda items: ((INTEGERS["u64"](i), item) for i, item in builtins.enumerate(items)),
        }
        exec(compile(tree, "program", "exec", dont_inherit=True), self.names)  # noqa: S102 - our own text
        pair, box = self.names["Pair"], self.names["Box"]
        self.state = self.names["State"](0, 0, False, None, pair(0, 0), box(pair(0, 0), []), [], [], [], "")

    def run(self, name: str, x: int, y: int, z: int) -> int | None:
        """The result, or None if the program fails; then nothing changes."""
        before = plain(self.state)
        try:
            result = self.names[name](self.state, INTEGERS["u64"](x), INTEGERS["i64"](y), INTEGERS["u8"](z))
            return int(fit(INTEGERS["i64"], result))
        except (Stopped, IndexError, ZeroDivisionError, ValueError):
            self.state = self.restore(before)
            return None

    def separate(self) -> None:
        """Between two transactions, an account is only bytes: nothing in it
        is the same object any more."""
        self.state = self.restore(plain(self.state))

    def restore(self, values: dict[str, Any]) -> Any:
        pair, box = self.names["Pair"], self.names["Box"]
        values = dict(values)
        values["pair"] = pair(*values["pair"].values())
        values["box"] = box(pair(*values["box"]["pair"].values()), values["box"]["items"])
        values["pairs"] = [pair(*item.values()) for item in values["pairs"]]
        return self.names["State"](*values.values())


def plain(value: Any) -> Any:
    """Copies without any classes, to compare."""
    if isinstance(value, Object):
        return {name: plain(getattr(value, name)) for name in value.fields}
    if isinstance(value, list):
        return [plain(item) for item in value]
    if isinstance(value, Integer):
        return int(value)
    return value
