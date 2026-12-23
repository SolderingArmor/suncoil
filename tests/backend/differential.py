"""Random programs that run twice: compiled, and as plain Python.

``Writer`` writes a program. ``run_in_python`` executes the same text with
integers that check their range like the compiled ones. Everything else is
Python itself, also what happens when two names mean the same list. So the
compiled program must do the same, or the compiler must reject it."""

from __future__ import annotations

import ast
import builtins
import math
import random
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from enum import Enum, auto
from typing import Any

from suncoil.client import Record

RANGES = {f"{sign}{bits}": (0, 2**bits - 1) if sign == "u" else (-(2 ** (bits - 1)), 2 ** (bits - 1) - 1)
          for sign in "ui" for bits in (8, 16, 32, 64, 128)}
TYPES = ["u8", "u16", "u64", "u128", "i8", "i32", "i64"]
LISTS = {"Numbers": ("u16", 5), "Signed": ("i32", 4)}
MAX_TEXT = 60
OPERATORS = ["+", "+", "-", "-", "*", "//", "%", "&", "|", "^"]

Expression = Callable[[], str]

HEADER = f'''
from copy import deepcopy
from typing import Annotated, ClassVar
from suncoil import Exactly, Init, Max, Mut, Payer, account, instruction, mul_div, mul_div_up, struct
from suncoil import {", ".join(RANGES)}

@struct
class Pair:
    a: u8
    b: i64 = -7

    def is_small(self, limit: i64 = 50) -> bool:
        return self.b < limit

@struct
class Box:
    pair: Pair
    items: Annotated[list[u16], Max(5)]

@account
class State:
    LIMIT: ClassVar[u64] = 1000
    STEPS = (LIMIT + 24) // 256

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
    votes: Annotated[dict[u8, u16], Max(4)]
    groups: Annotated[dict[u16, Annotated[list[u16], Max(3)]], Max(3)]
    tags: Annotated[set[u16], Max(5)]

    @property
    def rest(self) -> u64:
        return self.LIMIT - self.count % self.LIMIT

    @staticmethod
    def limited(value: u64) -> u64:
        return min(value, State.LIMIT)

    def bump(self, by: u8) -> u64:
        self.count += u64(by)
        return self.count

    def raised(self, *by: u64) -> u64:
        self.count += sum(by)
        return self.count + u64(len(by))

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
    state.votes = {{z: 3, 2: 5}}
    state.groups = {{7: [1, 2], u16(z): []}}
    state.tags = {{4, 9, u16(z)}}
    return 0

def change_pair(state: Mut[State], pair: Pair, by: i64) -> i64:
    state.pair.b += by
    return pair.b

def split(x: u64, by: u64 = 7) -> tuple[u64, bool]:
    return x // by, x % by == 0

def push_to(items: Annotated[list[u16], Max(5)], value: u16, *more: u16) -> u64:
    items.append(value)
    for each in more:
        items[0] ^= each
    return u64(len(items))

def vote(votes: Annotated[dict[u8, u16], Max(4)], key: u8, by: u16 = 1) -> u16:
    votes[key] = votes.get(key, 0) + by
    return votes[key]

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
        self.scopes, self.lines, self.names = [{"x": "u64", "y": "i64", "z": "u8"}], ["    seen: i64 = 0"], 0
        self.block(count=self.rng.randrange(start=4, stop=10), depth=1)
        result = self.number(t="i64", depth=2)
        head = f"\n@instruction\ndef run_{number}(state: Mut[State], x: u64, y: i64, z: u8) -> i64:\n"
        return head + "\n".join(self.lines) + f"\n    return seen ^ {result}\n"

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
            choices += [self.write_if, self.write_if, self.write_for, self.write_while, self.write_match]
        choices += [self.change_dict, self.change_dict, self.change_groups, self.change_set, self.change_part, self.name_value]
        choices += [self.unpack, self.reorder, self.define_in_branches, self.filter, self.share_name]
        choices += [self.change_item, self.change_item, self.rebind]
        self.rng.choice(choices)(depth)

    def define(self, depth: int) -> None:
        t = self.rng.choice(TYPES)
        value = str(self.literal(t)) if self.rng.random() < 0.3 else self.number(t=t, depth=2)
        self.emit(depth=depth, line=f"{self.new_name('?')}: {t} = {value}")
        self.scopes[-1][f"v{self.names}"] = t

    def filter(self, depth: int) -> None:
        """Takes items out of a list, or makes a list without giving its type."""
        if self.rng.random() < 0.6:
            test = self.rng.choice(["pair.is_small()", f"pair.a != {self.number(t='u8', depth=0)}",
                                    f"pair.b > {self.number(t='i64', depth=0)}"])
            self.emit(depth=depth, line=f"state.pairs = [pair for pair in state.pairs if {test}]")
            return
        value = f"[item for item in {self.place('Numbers')} if item > {self.number(t='u16', depth=0)}]"
        name = f"v{self.names + 1}"
        self.names += 1
        self.emit(depth=depth, line=f"{name} = {value}")
        self.scopes[-1][name] = "Numbers"

    def define_in_branches(self, depth: int) -> None:
        """A variable that is new in both branches exists after them."""
        t = self.rng.choice([*TYPES, "Pair", "Numbers"])
        name = f"v{self.names + 1}"
        self.names += 1
        for head in (f"if {self.condition(1)}:", "else:"):
            self.emit(depth=depth, line=head)
            leaves = head == "else:" and self.rng.random() < 0.2
            value = self.place(t) if t in ("Pair", "Numbers") else self.number(t=t, depth=1)
            self.emit(depth=depth + 1, line='raise ValueError("stop")' if leaves else f"{name} = {value}")
        self.scopes[-1][name] = t

    def define_shared(self, depth: int) -> None:
        """A name for a list or a struct that exists already, or for a new one."""
        t = self.rng.choice(["Pair", "Pair", "Numbers", "Numbers", "Signed", "Box"])
        value = self.shared(t)
        if value.startswith("["):
            item, size = LISTS[t]
            line = f": Annotated[list[{item}], Max({size})] = {value}"
        else:
            line = f" = {value}"
        self.emit(depth=depth, line=self.new_name(t) + line)

    def share_name(self, depth: int) -> None:
        """Two names for one new object. A change by one of them shows in the
        other, also in the next round of a loop."""
        t = self.rng.choice(["Pair", "Numbers"])
        new = (f"Pair({self.number(t='u8', depth=1)}, {self.number(t='i64', depth=1)})" if t == "Pair"
               else f"deepcopy({self.place(t)})")
        first, second = self.new_name(t), self.new_name(t)
        changes = ([f"{second}.b += {self.number(t='i64', depth=0)}", f"{second}.a = {self.number(t='u8', depth=0)}"]
                   if t == "Pair" else [
                       f"{second}.append({self.number(t='u16', depth=0)})",
                       f"{second}[0] = {self.number(t='u16', depth=0)}", f"push_to({second}, 3)"])
        read = f"{self.rng.choice([first, second])}.b" if t == "Pair" else f"i64(sum({self.rng.choice([first, second])}))"
        self.emit(depth=depth, line=f"{first} = {new}")
        self.emit(depth=depth, line=f"{second} = {first}")
        steps = [self.rng.choice(changes), f"seen = seen % 1000000 * 7 + {read} % 1000000"]
        self.rng.shuffle(steps)
        inner = depth
        if self.rng.random() < 0.5:
            loop = f"for _ in {first}:" if t == "Numbers" and self.rng.random() < 0.5 else "for _ in range(2):"
            self.emit(depth=depth, line=loop)
            inner += 1
        for step in steps:
            self.emit(depth=inner, line=step)

    def change_item(self, depth: int) -> None:
        """Names something that is stored elsewhere, and changes it by its
        name, also after other statements, which may move it."""
        kind = self.rng.random()
        index = self.index()
        if kind < 0.3:
            name = self.new_name("Pair")
            self.emit(depth=depth, line=f"{name} = state.pairs[{index}]")
        elif kind < 0.5:
            self.scopes.append({})
            name = self.new_name("Pair")
            self.emit(depth=depth, line=self.rng.choice([
                f"for {name} in state.pairs:", f"for i{name}, {name} in enumerate(state.pairs):",
                f"for {name}, i{name} in zip(state.pairs, state.numbers):"]))
            for _ in range(self.rng.randrange(start=1, stop=3)):
                self.emit(depth=depth + 1, line=self.item_change(name=name, t="Pair"))
            self.body_of_loop(depth)
            self.scopes.pop()
            return
        elif kind < 0.65:
            name = self.new_name("Numbers")
            self.emit(depth=depth, line=f"{name} = state.box.items")
        elif kind < 0.8:
            box, name = self.new_name("Box"), self.new_name("Pair")
            self.emit(depth=depth, line=f"{box} = state.box")
            self.emit(depth=depth, line=f"{name} = {box}.pair")
        else:
            name = f"group{self.names}"
            self.names += 1
            self.emit(depth=depth, line=self.rng.choice([
                f"for {name} in state.groups.values():", f"for key, {name} in state.groups.items():"]))
            change = self.item_change(name=name, t="Numbers")
            self.emit(depth=depth + 1, line=change if "push_to" not in change else f"{name}.reverse()")
            self.emit(depth=depth + 1, line=f"seen = seen % 1000000 * 3 + i64(len({name}))")
            return
        t = next(scope[name] for scope in reversed(self.scopes) if name in scope)
        if self.rng.random() < 0.4:
            self.statement(depth)
        self.emit(depth=depth, line=self.item_change(name=name, t=t))
        if self.rng.random() < 0.4:
            self.statement(depth)
            self.emit(depth=depth, line=self.item_change(name=name, t=t))

    def item_change(self, name: str, t: str) -> str:
        if t == "Pair":
            return self.rng.choice([
                f"{name}.a = {self.number(t='u8', depth=1)}", f"{name}.b = {self.number(t='i64', depth=1)}",
                f"{name}.b ^= {self.number(t='i64', depth=0)}",
                f"{name}.a, {name}.b = {self.number(t='u8', depth=0)}, {self.number(t='i64', depth=0)}"])
        value = self.number(t="u16", depth=1)
        if self.rng.random() < 0.4:  # changes inside a larger expression
            return self.rng.choice([
                f"{name}.append({name}.pop())", f"seen = seen % 1000 + i64({name}.pop()) * 3 - i64({name}.pop())",
                f"if {name}.pop() > {value}: seen = seen % 1000 + 1",
                f"state.count = u64({name}.pop()) + {self.number(t='u64', depth=0)}",
                f"{name}[{name}.pop() % 2] = {name}.pop()", f"seen = seen % 1000 + (i64({name}.pop()) if {self.condition(0)} else 7)"])
        return self.rng.choice([f"{name}.append({value})", f"{name}[{self.index()}] = {value}", f"{name}.sort()", f"{name}.pop()",
                                f"{name}.insert(0, {value})", f"{name} += [{value}]", f"push_to({name}, {value})"])

    def rebind(self, depth: int) -> None:
        """Assigns to a parameter, or uses what needs types from its place."""
        x, z = self.number(t="u64", depth=1), self.number(t="u8", depth=1)
        self.emit(depth=depth, line=self.rng.choice([
            f"x = {x}", f"z = {z}", f"y = {self.number(t='i64', depth=1)}", f"x += {x}", "z //= 2", f"x, z = {x}, {z}",
            f"state.count = x & (1 << {z} % 64)", f"state.flag = {x} < {z}",
            f"state.flag = {self.number(t='i64', depth=0)} != {z}",
            f"state.count = max((u64(n), x) for n in {self.place('Numbers')})[1]",
            f"state.count = sum(u64(n) * m for n in {self.place('Numbers')} for m in range(3))",
            f"state.flag = any(n == m for n in {self.place('Numbers')} for m in state.tags)",
            f"{self.place('Numbers')}.sort(reverse={self.condition(0)})",
        ]))

    def shared(self, t: str) -> str:
        """An expression for a value that can be changed in place."""
        if self.rng.random() < 0.15:
            return f"deepcopy({self.place(t)})"
        if self.rng.random() < 0.7:
            return "state.first()" if t == "Pair" and self.rng.random() < 0.1 else self.place(t)
        if t == "Pair":
            return f"Pair({self.number(t='u8', depth=1)}, {self.number(t='i64', depth=1)})"
        if t == "Box":
            return f"Box({self.shared('Pair')}, {self.place('Numbers')})"
        return ("["
                + ", ".join(self.number(t=LISTS[t][0], depth=1) for _ in range(self.rng.randrange(start=1, stop=4)))
                + "]")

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
            self.emit(depth=depth, line=f"{place} = {self.number(t=t, depth=2)}")
        elif action < 0.8:
            self.emit(
                depth=depth,
                line=f"{place} {self.rng.choice(['+=', '-=', '*=', '//=', '%=', '|=', '^='])} "
                     f"{self.number(t=t, depth=1)}")
        elif action < 0.9:
            self.emit(depth=depth, line=f"{place} += 1 if {self.condition(1)} else 2")
        else:
            self.emit(depth=depth, line=self.rng.choice([
                f"state.flag = {self.condition(2)}", "state.maybe = None",
                f"state.maybe = {self.number(t='u32', depth=1)}",
                f"state.bump({self.number(t='u8', depth=1)})",
            ]))

    def change_list(self, depth: int) -> None:
        t = self.rng.choice(["Numbers", "Numbers", "Signed"])
        item = LISTS[t][0]
        items, value, index = self.place(t), self.number(t=item, depth=1), self.index()
        self.emit(depth=depth, line=self.rng.choice([
            f"{items}.append({value})", f"{items}.append({value})",
            f"{items}.insert({self.number(t='u64', depth=0)} % 4, {value})",
            f"{items}.pop()", f"{items}.pop({index})", f"del {items}[{index}]", f"{items}.remove({value})",
            f"{items}.extend({self.place(t)})", f"{items}.extend({self.part(t)})", f"{items} = {self.part(t)}", f"{items}.clear()", f"{items} = {self.shared(t)}" if "." in items else
            f"{items}.append({value})", f"{items}[{index}] = {value}",
        ]))

    def key(self) -> str:
        """A key of ``state.votes``: often one that is there."""
        return self.rng.choice(["2", "2", "z", "z", "1", self.number(t="u8", depth=0)])

    def votes(self) -> str:
        return self.rng.choice(["state.votes", "state.votes", *self.variables("Votes") * 2])

    def tag(self) -> str:
        return self.rng.choice(["4", "9", "u16(z)", self.number(t="u16", depth=0)])

    def tags(self) -> str:
        """A set that has no other name."""
        return self.rng.choice([f"{{{self.tag()}}}", f"{{{self.tag()}, {self.tag()}}}", f"{{t // 2 for t in {self.place('Numbers')}}}"])

    def change_dict(self, depth: int) -> None:
        votes, key, value = self.votes(), self.key(), self.number(t="u16", depth=1)
        fresh = [f"{{{key}: {value}}}",
                 f"{{k: v for k, v in state.votes.items() if v > {self.number(t='u16', depth=0)}}}",
                 f"{{u8(n % 9): n for n in {self.place('Numbers')}}}"]
        if self.rng.random() < 0.15:
            name = self.new_name("Votes")
            self.emit(depth=depth, line=f"{name}: Annotated[dict[u8, u16], Max(4)] = {self.rng.choice(fresh)}")
            return
        self.emit(depth=depth, line=self.rng.choice([
            f"{votes}[{key}] = {value}", f"{votes}[{key}] = {value}", f"{votes}[{key}] {self.rng.choice(['+=', '^='])} {value}",
            f"del {votes}[{key}]", f"{votes}.pop({key}, {value})", f"{votes}.setdefault({key}, {value})", f"{votes}.popitem()",
            f"{votes}.update({{{key}: {value}, {self.key()}: 5}})", f"{votes} |= {fresh[0]}", f"vote({votes}, {key})",
            f"vote({votes}, {key}, by={value})", f"{votes}.clear()", f"state.votes = {self.rng.choice(fresh)}",
            f"state.votes = state.votes | {fresh[0]}", f"{votes}.update({self.votes()})",
        ]))

    def change_groups(self, depth: int) -> None:
        """Lists in a dict."""
        key, value = self.rng.choice(["7", "7", "u16(z)", self.number(t="u16", depth=0)]), self.number(t="u16", depth=1)
        items = f"state.groups[{key}]"
        self.emit(depth=depth, line=self.rng.choice([
            f"state.groups.setdefault({key}, []).append({value})", f"{items}.append({value})", f"{items} = [{value}]",
            f"{items}[{self.index()}] = {value}", f"{items}.sort()", f"{items} += [{value}]", f"{items}.extend({self.part('Numbers')})",
            f"state.groups.pop({key}, None)", f"del {items}", f"{items} = sorted({items})", f"{items}.pop()",
            f"{items}[0], state.count = {value}, state.count + 1",
        ]))

    def change_set(self, depth: int) -> None:
        self.emit(depth=depth, line=self.rng.choice([
            f"state.tags.add({self.tag()})", f"state.tags.add({self.tag()})", f"state.tags.discard({self.tag()})",
            f"state.tags.remove({self.tag()})", f"state.tags.update({self.place('Numbers')})",
            f"state.tags {self.rng.choice(['|=', '&=', '-=', '^='])} {self.tags()}",
            f"state.tags = state.tags {self.rng.choice('|&-^')} {self.tags()}", f"state.tags = {self.tags()}",
            f"state.tags = {{t for t in state.tags if t != {self.tag()}}}", "state.tags.clear()",
        ]))

    def change_part(self, depth: int) -> None:
        """Assigns or deletes a slice, or has a function change a list."""
        items, value = self.place("Numbers"), self.number(t="u16", depth=1)
        low, high = self.rng.randrange(start=0, stop=4), self.rng.randrange(start=0, stop=6)
        self.emit(depth=depth, line=self.rng.choice([
            f"{items}[{low}:{high}] = [{value}]", f"{items}[{low}:{high}] = [{value}, 5]", f"del {items}[{low}:{high}]",
            f"push_to({items}, {value})", f"push_to({items}, {value}, 3, {self.number(t='u16', depth=0)})",
            f"state.numbers = {items}[::{self.rng.choice(['2', '-1', '3', '-2'])}]",
            f"state.pairs.sort(key=lambda pair: {self.rng.choice(['pair.b', '-pair.b', 'pair.a', 'pair.a % 3'])})",
        ]))

    def name_value(self, depth: int) -> None:
        """``if (name := value) > other:``"""
        t = self.rng.choice(TYPES)
        value = self.number(t=t, depth=1)
        name = self.new_name(t)
        self.emit(depth=depth,
                  line=f"if ({name} := {t}({value})) {self.rng.choice(['<', '>', '=='])} {self.number(t=t, depth=0)}:")
        self.block(count=1, depth=depth + 1)

    def unpack(self, depth: int) -> None:
        """Assignments to more than one place."""
        (first, t), (second, other) = self.number_place(), self.number_place()
        kind = self.rng.random()
        if kind < 0.4 and t == other:
            self.emit(depth=depth, line=f"{first}, {second} = {second}, {first}")
        elif kind < 0.6:
            self.emit(depth=depth,
                      line=f"{first}, {second} = {self.number(t=t, depth=1)}, {self.number(t=other, depth=1)}")
        elif kind < 0.7 and t == other:
            self.emit(depth=depth, line=f"{first} = {second} = {self.number(t=t, depth=1)}")
        else:
            source = self.rng.choice([f"split({self.number(t='u64', depth=1)})",
                                      f"split({self.number(t='u64', depth=0)}, 3)"])
            names = [f"v{self.names + 1}", f"v{self.names + 2}"]
            if self.rng.random() < 0.5:
                source = f"divmod({self.number(t='u64', depth=1)}, {self.number(t='u64', depth=0)})"
            self.names += 2
            self.emit(depth=depth, line=f"{names[0]}, {names[1]} = {source}")
            self.scopes[-1][names[0]] = "u64"

    def reorder(self, depth: int) -> None:
        t = self.rng.choice(["Numbers", "Numbers", "Signed"])
        item, _ = LISTS[t]
        items, place = self.place(t), self.place(t)
        fitting = f"i for i in {place} if {self.condition(0)}"
        self.emit(depth=depth, line=self.rng.choice([
            f"{items}.sort()", f"{items}.sort(reverse=True)", f"{items}.reverse()", "state.pairs.reverse()",
            f"{items} = sorted({place})", f"{items} = {place} + [{self.number(t=item, depth=1)}]",
            f"{items} = {place} + {self.part(t)}",
            f"{items} = [{fitting}]", f"{items} = [{self.number(t=item, depth=1)} for i in {place}]",
        ] if "." in items else [f"{items}.sort()", f"{items}.reverse()"]))

    def write_match(self, depth: int) -> None:
        t = self.rng.choice(TYPES)
        self.emit(depth=depth, line=f"match {self.number(t=t, depth=1)}:")
        for pattern in self.rng.sample(population=["1", "2 | 3", "7", "0"], k=2):
            guard = f" if {self.condition(0)}" if self.rng.random() < 0.3 else ""
            self.emit(depth=depth + 1, line=f"case {pattern}{guard}:")
            self.block(count=self.rng.randrange(start=1, stop=3), depth=depth + 2)
        if self.rng.random() < 0.6:
            self.emit(depth=depth + 1, line="case _:")
            self.block(count=1, depth=depth + 2)

    def part(self, t: str) -> str:
        """A slice."""
        bounds = [self.rng.choice(["", "0", "1", "2", "4", "9", f"{self.number(t='u64', depth=0)} % 5"])
                  for _ in range(2)]
        return f"{self.place(t)}[{bounds[0]}:{bounds[1]}]"

    def change_pair(self, depth: int) -> None:
        pair = self.shared("Pair")
        self.emit(depth=depth, line=self.rng.choice([
            f"state.pairs.append({pair})", f"state.pairs.append({pair})", f"state.pairs.insert(0, {pair})",
            f"state.pairs.pop({self.index()})", f"state.pairs[{self.index()}] = {pair}", f"state.pair = {pair}",
            f"state.box.pair = {pair}", f"state.box = {self.shared('Box')}",
            f"state.count = u64(abs(change_pair(state, {pair}, {self.number(t='i64', depth=1)}) % 1000))",
        ]))

    def set_text(self, depth: int) -> None:
        t = self.rng.choice(TYPES)
        parts = f"{{{self.number(t=t, depth=0)}}}-{{{self.condition(0)}}}"
        size = self.rng.choice([">6", "<5", "^7", "06", "+", ","])
        self.emit(depth=depth, line=self.rng.choice([
            f'state.text = f"{parts}"', f'state.text += f"{parts}"', 'state.text = "é!"',
            f'state.text = f"{{{self.number(t=t, depth=0)}:{size}}}"',
            "state.text = state.text[1:]", "state.text = state.text[::-1]",
            "state.text = state.text.replace('1', '-')[:9]", "state.text = state.text.strip()[:9]",
            'state.text = "".join(state.text.split("-", 2))[:9]',
        ]))

    def write_if(self, depth: int) -> None:
        self.emit(depth=depth, line=f"if {self.condition(2)}:")
        self.block(count=self.rng.randrange(start=1, stop=4), depth=depth + 1)
        if self.rng.random() < 0.3:
            self.leave(depth + 1)
        if self.rng.random() < 0.5:
            self.emit(depth=depth, line="else:")
            self.block(count=self.rng.randrange(start=1, stop=3), depth=depth + 1)

    def leave(self, depth: int) -> None:
        choices = [f"return {self.number(t='i64', depth=1)}", 'raise ValueError("stop")']
        self.emit(depth=depth,
                  line=self.rng.choice(choices + ["break", "continue", "break", "continue"] * bool(self.loops)))

    def write_for(self, depth: int) -> None:
        t = self.rng.choice(["Numbers", "Signed", "Pair", "range", "range", "zip", "dict", "dict"])
        self.scopes.append({})
        if t == "range":
            low, high = self.rng.randrange(start=0, stop=4), self.rng.randrange(start=2, stop=7)
            numbers = self.rng.choice([
                f"range({high})", f"range({low}, {high})", f"reversed(range({low}, {high}))", f"range({high}, {low}, -1)",
                f"range({low}, {high}, 2)", f"range({high}, -1, -3)",
                f"range({self.number(t='u64', depth=0)} % 6, -1, -1)",
                f"range({self.number(t='u64', depth=0)} % 6, {low}, -2)", f"({low}, {high}, {high})",
            ])
            head = f"for {self.new_name('u64')} in {numbers}:"
        elif t == "dict":
            votes = self.votes()
            key, value = self.new_name("u8"), self.new_name("u16")
            head = self.rng.choice([f"for {key}, {value} in {votes}.items():", f"for {key}, {value} in zip({votes}, state.numbers):",
                                    f"for {key}, {value} in zip(sorted({votes}), sorted(state.tags)):"])
        elif t == "zip":
            first, second = self.place("Numbers"), self.place("Signed")
            head = f"for {self.new_name('u16')}, {self.new_name('i32')} in zip({first}, {second}):"
        else:
            items = "state.pairs" if t == "Pair" else self.place(t)
            start = self.rng.choice(["", "", ", 1", f", {self.number(t='u64', depth=0)}"])
            index = self.new_name("u64")
            name = self.new_name("Pair" if t == "Pair" else LISTS[t][0])
            items = f"reversed({items})" if self.rng.random() < 0.3 else items
            if self.rng.random() < 0.5:
                head = f"for {index}, {name} in enumerate({items}{start}):"
            else:
                head = f"for {name} in {items}:"
                del self.scopes[-1][index]
        self.emit(depth=depth, line=head)
        self.body_of_loop(depth)
        self.scopes.pop()
        if self.rng.random() < 0.2:
            self.emit(depth=depth, line="else:")
            self.block(count=1, depth=depth + 1)

    def write_while(self, depth: int) -> None:
        counter = self.new_name("?")  # nothing else changes it, so the loop ends
        self.emit(depth=depth, line=f"{counter}: u8 = 0")
        self.emit(depth=depth, line=f"while {counter} < {self.rng.randrange(start=1, stop=5)} and {self.condition(1)}:")
        self.emit(depth=depth + 1, line=f"{counter} += 1")
        self.body_of_loop(depth)

    def body_of_loop(self, depth: int) -> None:
        self.loops += 1
        self.block(count=self.rng.randrange(start=1, stop=4), depth=depth + 1)
        self.loops -= 1

    # ---- expressions ----

    def literal(self, t: str) -> int:
        low, high = RANGES[t]
        near = [low, high, low + 1, high - 1, 0, 1, 2, 3, 7, 10, self.rng.randrange(start=low, stop=high + 1)]
        return self.rng.choice([n for n in near if low <= n <= high] + [1, 2, 3, 5] * 3)

    def index(self) -> str:
        return self.rng.choice(["0", "0", "1", "-1", "-1", "-2", f"({self.number(t='u64', depth=0)} % 3)"])

    def atom(self, t: str) -> str:
        found: list[Expression] = [lambda name=name: name for name in self.variables(t) * 2]  # type: ignore[misc]
        found += {
            "u64": [lambda: "state.count", lambda: "len(state.numbers)",
                    lambda: f"total({self.place('Numbers')})",
                    lambda: f"u64(sum(i > {self.number(t='u16', depth=0)} for i in {self.place('Numbers')}))",
                    lambda: f"u64({self.place('Numbers')}.count({self.rng.choice(['0', '7', '65535'])}))",
                    lambda: f"u64(len({self.votes()}))", lambda: f"u64(len(state.tags {self.rng.choice('|&-^')} {self.tags()}))",
                    lambda: f"u64(len(state.groups.get({self.tag()}, [1])))", lambda: "u64(len(state.text))", lambda: "state.rest",
                    lambda: f"State.limited({self.atom('u16').join(['u64(', ')'])})", lambda: "state.raised(1, 2)",
                    lambda: f"push_to({self.place('Numbers')}, {self.number(t='u16', depth=0)})"],
            "i8": [lambda: "state.small", lambda: f"i8({self.condition(0)})"],
            "u8": [lambda: f"{self.place('Pair')}.a", lambda: f"max({self.votes()})", lambda: f"min({self.votes()}, default=3)",
                   lambda: f"max({self.votes()}, key=lambda k: {self.rng.choice(['k % 5', 'state.votes.get(k, 0)'])})",
                   lambda: f"list({self.votes()})[{self.index()}]"],
            "i64": [lambda: f"{self.place('Pair')}.b", lambda: f"PAIRS[{self.rng.choice(['0', '-1', 'state.count % 3'])}].b"],
            "u16": [lambda: f"{self.place('Numbers')}[{self.index()}]", lambda: f"TABLE[{self.index()}]",
                    lambda: f"sum({self.place('Numbers')})", lambda: f"min({self.place('Numbers')}, default=3)",
                    lambda: f"max({self.place('Numbers')})", lambda: f"max(i ^ 5 for i in {self.place('Numbers')})",
                    lambda: f"sorted({self.place('Numbers')})[{self.index()}]",
                    lambda: f"{self.votes()}[{self.key()}]", lambda: f"{self.votes()}.get({self.key()}, {self.rng.choice([0, 9])})",
                    lambda: f"sum({self.votes()}.values())", lambda: f"max({self.votes()}.values())",
                    lambda: f"state.votes.pop({self.key()}, 8)", lambda: f"vote({self.votes()}, {self.key()})",
                    lambda: f"state.groups[{self.rng.choice(['7', 'u16(z)'])}][{self.index()}]", lambda: "max(state.tags)",
                    lambda: f"sorted(state.tags)[{self.index()}]", lambda: "sum(state.tags)",
                    lambda: f"next((i for i in {self.place('Numbers')} if i > {self.number(t='u16', depth=0)}), 6)",
                    lambda: f"{self.part('Numbers')}[0]", lambda: f"TABLE[{self.rng.choice(['1:', ':3', '2:4'])}][-1]"],
            "i32": [lambda: f"{self.place('Signed')}[{self.index()}]", lambda: f"min({self.place('Signed')})",
                    lambda: f"sum(-i for i in {self.place('Signed')})"],
            "u32": [lambda: "(u32(7) if state.maybe is None else state.maybe)"],
        }.get(t, [])
        return self.rng.choice([*found, lambda: f"{t}({self.literal(t)})"])()

    def right_side(self, t: str, depth: int) -> str:
        """A bare number may stand next to something that has a type."""
        if self.rng.random() < 0.3:
            return str(self.rng.choice([1, 2, 3, 7, 100]))
        return self.number(t=t, depth=depth)

    def number(self, t: str, depth: int) -> str:
        """An expression of this type."""
        if depth == 0:
            return self.atom(t)
        down = depth - 1
        choices: list[Expression] = [
            lambda: f"({self.number(t=t, depth=down)} {self.rng.choice(OPERATORS)} {self.right_side(t=t, depth=down)})",
            lambda: f"({self.number(t=t, depth=down)} {self.rng.choice(OPERATORS)} {self.right_side(t=t, depth=down)})",
            lambda: f"({self.number(t=t, depth=down)} {self.rng.choice(['<<', '>>'])} "
                    f"{self.rng.choice(['1', '3', '9', self.atom('u8')])})",
            lambda: f"{self.rng.choice(['min', 'max'])}({self.number(t=t, depth=down)}, {self.number(t=t, depth=0)})",
            lambda: f"{self.rng.choice(['min', 'max'])}"
                    f"({self.number(t=t, depth=0)}, {self.number(t=t, depth=0)}, {self.number(t=t, depth=0)})",
            lambda: f"({self.number(t=t, depth=down)} if {self.condition(down)} else {self.number(t=t, depth=0)})",
            lambda: f"{t}({self.number(t=self.rng.choice(TYPES), depth=down)})",
            lambda: self.atom(t),
        ]
        if t[0] == "u":
            choices.append(lambda: f"{self.rng.choice(['mul_div', 'mul_div_up'])}"
                                   f"({self.number(t=t, depth=down)}, {self.atom(t)}, {self.atom(t)})")
        else:
            choices += [lambda: f"(-{self.number(t=t, depth=down)})", lambda: f"(~{self.number(t=t, depth=down)})"]
        return self.rng.choice(choices)()

    def compare(self, depth: int) -> str:
        t = self.rng.choice(TYPES)
        return (f"({self.number(t=t, depth=depth)} {self.rng.choice(['<', '<=', '>', '>=', '==', '!='])} "
                f"{self.right_side(t=t, depth=0)})")

    def condition(self, depth: int) -> str:
        choices: list[Expression] = [
            lambda: self.compare(depth), lambda: self.compare(depth), lambda: self.compare(depth),
            lambda: "state.flag", lambda: "(state.maybe is None)", lambda: '(state.text < "5")',
            lambda: f"({self.number(t='u16', depth=0)} in {self.place('Numbers')})",
            lambda: f"({self.place('Pair')} == {self.place('Pair')})",
            lambda: f"({self.place('Signed')} != {self.place('Signed')})",
            lambda: f"({self.key()} {self.rng.choice(['in', 'not in'])} {self.votes()})", lambda: f"({self.tag()} in state.tags)",
            lambda: f"(state.tags {self.rng.choice(['<=', '<', '>=', '>', '==', '!='])} {self.tags()})",
            lambda: f"({self.votes()} == {self.votes()})", lambda: f"state.tags.isdisjoint({self.tags()})",
            lambda: "bool(state.votes)",
            lambda: f"any(v > {self.number(t='u16', depth=0)} for v in {self.votes()}.values())",
            lambda: 'all("0" <= c <= "9" for c in state.text)', lambda: "(state.text.upper() == state.text)", lambda: '(state.text[-1:] == "e")',
            lambda: "(state.text.split('-', 1)[0] < state.text[::-1])", lambda: '(state.text.find("-") > 0)',
            lambda: f"(not {self.place('Numbers')})", lambda: '("1" in state.text)', lambda: 'state.text.startswith("1")',
            lambda: f"{self.rng.choice(['any', 'all'])}"
                    f"(i > {self.number(t='i32', depth=0)} for i in {self.place('Signed')})",
            lambda: f"any({self.number(t='u16', depth=0)} // i > 1 for i in {self.place('Numbers')})",
            lambda: f"({self.place('Numbers')} == [7, {self.number(t='u16', depth=0)}])",
            lambda: f"({self.number(t='u64', depth=0)} < state.bump(1) <= {self.number(t='u64', depth=0)})",
            lambda: f"{self.rng.choice(['state.pair', 'state.box.pair', 'state.pairs[0]'])}.is_small()",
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
            assert type(other) in (int, type(self)) or "shift" in name or "pow" in name, "the program mixes types"
        return type(self)(function(int(self), *(int(other) for other in others)))
    return run


for _name in ("add", "sub", "mul", "floordiv", "mod", "and", "or", "xor"):
    setattr(Integer, f"__{_name}__", _operator(f"__{_name}__"))
    setattr(Integer, f"__r{_name}__", _operator(f"__r{_name}__"))
for _name in ("lshift", "rshift", "pow", "neg", "abs", "invert"):
    setattr(Integer, f"__{_name}__", _operator(f"__{_name}__"))



def _divmod(self: Integer, other: Integer) -> tuple[Integer, Integer]:
    return self // other, self % other


Integer.__divmod__ = _divmod  # type: ignore[assignment,method-assign]

INTEGERS: dict[str, type[Integer]] = {
    name: type(name, (Integer,), {"low": low, "high": high}) for name, (low, high) in RANGES.items()}


class Items(list[Any]):
    """A list with a largest size, whose items have a type."""

    def __init__(self, item: Any, size: int, values: Iterable[Any] = ()) -> None:
        super().__init__(fit(annotation=item, value=value) for value in values)
        self.item, self.size = item, size
        self.check()

    def check(self) -> None:
        if len(self) > self.size:
            raise Stopped("the list is full")

    def append(self, value: Any) -> None:
        super().append(fit(annotation=self.item, value=value))
        self.check()

    def __setitem__(self, index: Any, value: Any) -> None:
        super().__setitem__(
            index,
            [fit(annotation=self.item, value=each) for each in value] if isinstance(index, slice)
            else fit(annotation=self.item, value=value))
        self.check()

    def insert(self, index: Any, value: Any) -> None:
        super().insert(index, fit(annotation=self.item, value=value))
        self.check()

    def __iadd__(self, values: Iterable[Any]) -> Items:  # type: ignore[override,misc]
        self.extend(values)
        return self

    def extend(self, values: Iterable[Any]) -> None:
        super().extend([fit(annotation=self.item, value=value) for value in values])
        self.check()


class Entries(dict[Any, Any]):
    """A dict with a largest size, whose keys and values have a type."""

    def __init__(self, types: tuple[Any, Any], size: int, values: Any = ()) -> None:
        super().__init__()
        self.types, self.size = types, size
        self.update(values)

    def __setitem__(self, key: Any, value: Any) -> None:
        super().__setitem__(fit(annotation=self.types[0], value=key), fit(annotation=self.types[1], value=value))
        if len(self) > self.size:
            raise Stopped("the dict is full")

    def checked(self, values: Callable[[], Iterable[Any]]) -> Iterator[Any]:
        """A loop fails if the dict got or lost a key. Python only notices a
        different number of keys, and promises nothing for other changes."""
        before = list(super().keys())
        for position in range(len(before)):
            yield list(values())[position]
            after = list(super().keys())
            if len(after) != len(before) or after[-1:] != before[-1:]:
                raise Stopped("the dict changed in a loop")

    def __iter__(self) -> Iterator[Any]:
        return self.checked(super().keys)

    def values(self) -> Any:
        return self.checked(super().values)

    def items(self) -> Any:
        return self.checked(super().items)

    def copy(self) -> Entries:
        return Entries(types=self.types, size=self.size, values=self)

    def setdefault(self, key: Any, default: Any = None) -> Any:
        if key not in self:
            self[key] = default
        return self[key]

    def update(self, others: Any = ()) -> None:  # type: ignore[override]  # only one way to call it
        for key, value in dict(others).items():
            self[key] = value

    def __ior__(self, others: Any) -> Entries:  # type: ignore[override,misc]
        self.update(others)
        return self


class Members(set[Any]):
    """A set with a largest size, whose items have a type."""

    def __init__(self, item: Any, size: int, values: Iterable[Any] = ()) -> None:
        super().__init__(fit(annotation=item, value=value) for value in values)
        self.item, self.size = item, size
        self.check()

    def __reduce__(self) -> tuple[Any, ...]:
        return Members, (self.item, self.size, [*self])

    def check(self) -> None:
        if len(self) > self.size:
            raise Stopped("the set is full")

    def add(self, value: Any) -> None:
        super().add(fit(annotation=self.item, value=value))
        self.check()

    def update(self, *others: Iterable[Any]) -> None:
        super().update(*others)
        self.check()

    def symmetric_difference_update(self, other: Iterable[Any]) -> None:
        super().symmetric_difference_update(other)
        self.check()

    def __ior__(self, other: Any) -> Members:  # type: ignore[override,misc]
        self.update(other)
        return self

    def __ixor__(self, other: Any) -> Members:  # type: ignore[override,misc]
        self.symmetric_difference_update(other)
        return self


def fit(annotation: Any, value: Any) -> Any:
    """The value of a field or variable with this annotation."""
    if isinstance(annotation, type) and issubclass(annotation, Integer):
        return annotation(value)
    if isinstance(annotation, tuple):
        kind, item, size = annotation
        if kind == "optional":
            return None if value is None else fit(annotation=item, value=value)
        if kind == "text":
            if len(value.encode()) > size:
                raise Stopped("the text is too long")
            return value
        if kind == "dict":
            return value if isinstance(value, Entries) else Entries(types=item, size=size, values=value)
        if kind == "set":
            return value if isinstance(value, Members) else Members(item=item, size=size, values=value)
        return value if isinstance(value, Items) else Items(item=item, size=size, values=value)
    return value


class Object:
    """Base of the structs: fields fit their types, and ``==`` compares them."""

    fields: dict[str, Any]
    defaults: dict[str, Any]

    def __init__(self, *values: Any, **named: Any) -> None:
        given = dict(zip(self.fields, values)) | named
        for name in self.fields:
            setattr(self, name, given[name] if name in given else self.defaults[name])

    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name, fit(annotation=self.fields[name], value=value))

    def __eq__(self, other: object) -> bool:
        return plain(self) == plain(other)


def _described(kind: str, item: ast.expr, size: ast.expr) -> ast.expr:
    return ast.Tuple(elts=[ast.Constant(kind), item, size], ctx=ast.Load())


class _Translate(ast.NodeTransformer):
    """Turns annotations into values, and checks where Python would not."""

    def __init__(self) -> None:
        self.fields: set[ast.stmt] = set()

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.stmt:
        self.fields |= set(node.body)
        self.generic_visit(node)
        return node

    def annotation(self, node: ast.expr) -> ast.expr:
        """The type as a value that ``fit`` knows."""
        if isinstance(node, ast.BinOp):  # T | None
            return _described(kind="optional", item=self.annotation(node.left), size=ast.Constant(0))
        if not isinstance(node, ast.Subscript):
            return node
        if ast.unparse(node.value) in ("Mut", "Init"):
            return self.annotation(node.slice)
        if ast.unparse(node.value) != "Annotated" or not isinstance(node.slice, ast.Tuple):
            return node
        kind, limit = node.slice.elts
        assert isinstance(limit, ast.Call)
        if isinstance(kind, ast.Subscript) and isinstance(kind.slice, ast.Tuple):
            types = ast.Tuple(elts=[self.annotation(part) for part in kind.slice.elts], ctx=ast.Load())
            return _described(kind="dict", item=types, size=limit.args[0])
        if isinstance(kind, ast.Subscript):
            return _described(kind=ast.unparse(kind.value), item=self.annotation(kind.slice), size=limit.args[0])
        return _described(kind="text", item=ast.Constant(value=None), size=limit.args[0])

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.stmt:
        self.generic_visit(node)
        if ast.unparse(node.annotation).startswith("ClassVar["):
            return ast.Assign(targets=[node.target], value=node.value or ast.Constant(value=None))
        if node.value is None or node in self.fields:
            node.annotation = self.annotation(node.annotation)
            return node
        value = ast.Call(func=ast.Name(id="fit", ctx=ast.Load()), args=[self.annotation(node.annotation), node.value],
                         keywords=[])
        return ast.Assign(targets=[node.target], value=value)

    def visit_Assign(self, node: ast.Assign) -> ast.stmt:
        self.generic_visit(node)
        if isinstance(node.value, ast.ListComp) and isinstance(node.targets[0], ast.Name):
            source = node.value.generators[0].iter
            node.value = ast.Call(func=ast.Name(id="like", ctx=ast.Load()), args=[source, node.value], keywords=[])
        return node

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
    fields: dict[str, Any] = {}
    defaults: dict[str, Any] = {}
    for base in reversed(cls.__mro__):
        fields |= vars(base).get("own_fields", {})
        defaults |= vars(base).get("own_defaults", {})
    own = vars(cls).get("__annotations__", {})
    own_defaults = {name: value for name, value in vars(cls).items() if name in own}
    bases = (cls,) if issubclass(cls, Object) else (cls, Object)
    return type(cls.__name__, bases, {"own_fields": own, "own_defaults": own_defaults, "fields": fields | own,
                                      "defaults": defaults | own_defaults})


def _like(source: Any, values: list[Any]) -> list[Any]:
    """``x = [... for item in source]``: there is room for as many items."""
    return Items(item=source.item, size=source.size, values=values) if isinstance(source, Items) else values


def _numbers(*bounds: int) -> list[Integer]:
    """``range``: the type is that of its bounds, or u64."""
    kind = next((type(b) for b in bounds if isinstance(b, Integer)), INTEGERS["u64"])
    return [kind(i) for i in builtins.range(*bounds)]


def _mul_div(a: Integer, b: int, divisor: int) -> Integer:
    return type(a)(int(a) * int(b) // int(divisor))


def _mul_div_up(a: Integer, b: int, divisor: int) -> Integer:
    return type(a)(-(-int(a) * int(b) // int(divisor)))


class Model:
    """The program as Python, with one ``State``."""

    def __init__(self, source: str) -> None:
        tree = ast.fix_missing_locations(_Translate().visit(ast.parse(source)))
        tree.body = [node for node in tree.body if not isinstance(node, (ast.Import, ast.ImportFrom))]
        self.names: dict[str, Any] = {
            **INTEGERS, "fit": fit, "like": _like, "deepcopy": deepcopy, "struct": _struct, "account": _struct, "instruction": lambda function: function,
            "mul_div": _mul_div, "mul_div_up": _mul_div_up, "len": lambda value: INTEGERS["u64"](builtins.len(value)),
            "range": _numbers, "Enum": Enum, "auto": auto, "math": math, "Callable": Callable, "contextmanager": contextmanager,
            "list": lambda items: [*items], "ord": lambda text: INTEGERS["u64"](builtins.ord(text)),
            "enumerate": lambda items, start=0: (
                (INTEGERS["u64"](i), item) for i, item in builtins.enumerate(items, start=start)),
        }
        exec(compile(source=tree, filename="program", mode="exec", dont_inherit=True),
             self.names)  # noqa: S102 - our own text
        pair, box = self.names["Pair"], self.names["Box"]
        self.state = self.names["State"](0, 0, False, None, pair(0, 0), box(pair(0, 0), []), [], [], [], "", {}, {}, set())

    def run(self, name: str, x: int, y: int, z: int) -> int | None:
        """The result, or None if the program fails; then nothing changes."""
        before = plain(self.state)
        try:
            result = self.names[name](self.state, INTEGERS["u64"](x), INTEGERS["i64"](y), INTEGERS["u8"](z))
            return int(fit(annotation=INTEGERS["i64"], value=result))
        except (Stopped, StopIteration, LookupError, RuntimeError, ZeroDivisionError, OverflowError, TypeError, ValueError, self.names.get("TooLarge", ValueError)):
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
        values["votes"], values["groups"] = dict(values["votes"]), dict(values["groups"])
        return self.names["State"](*values.values())


def plain(value: Any) -> Any:
    """Copies without any classes, to compare. A dict becomes a list, because
    its order counts, too."""
    if isinstance(value, Record):
        return {name: plain(field) for name, field in dict.items(value)}
    if isinstance(value, dict):
        return [(plain(key), plain(item)) for key, item in value.items()]
    if isinstance(value, set):
        return {plain(item) for item in value}
    if isinstance(value, Object):
        return {name: plain(getattr(value, name)) for name in value.fields}
    if isinstance(value, list):
        return [plain(item) for item in value]
    if isinstance(value, Integer):
        return int(value)
    return value
