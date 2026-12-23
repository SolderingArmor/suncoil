"""Damages programs at random, as people do while they write: a part is
missing, stands twice, or is somewhere else."""

from __future__ import annotations

import ast
import random
from collections.abc import Iterator
from copy import deepcopy

NAMES = ["self", "u8", "u64", "i64", "None", "True", "x", "Mut", "Init", "len", "str", "print", "range", "Address"]
VALUES: list[object] = [0, 1, -1, 2**64, 2**200, 1.5, "", "text", b"", b"data", None, True, ..., 3j]
WORDS = ["def", "class", "return", "if", "for", "in", "(", ")", "[", "]", ":", ",", "=", "==", "*", "**", "@", "lambda",
         "yield", "await", "async", "del", "global x", "import os", "\n", "    ", '"', "#", "0", "é", "\\"]


def damaged_text(source: str, rng: random.Random) -> str:
    """Changes characters and lines. Often it is no Python any more."""
    lines = source.splitlines(keepends=True)
    for _ in range(rng.randrange(start=1, stop=4)):
        place = rng.randrange(len(lines))
        match rng.randrange(6):
            case 0:
                del lines[place]
            case 1:
                lines.insert(place, rng.choice(lines))
            case 2:
                other = rng.randrange(len(lines))
                lines[place], lines[other] = lines[other], lines[place]
            case 3:
                lines[place] = lines[place][1:] if lines[place].startswith(" ") else "    " + lines[place]
            case 4:
                cut = rng.randrange(len(lines[place]) + 1)
                lines[place] = lines[place][:cut] + rng.choice(WORDS) + lines[place][cut:]
            case _:
                cut = rng.randrange(len(lines[place]) + 1)
                lines[place] = lines[place][:cut] + lines[place][cut + rng.randrange(start=1, stop=5):]
        if not lines:
            break
    return "".join(lines)


def damaged_tree(source: str, rng: random.Random) -> str | None:
    """Changes parts of the syntax tree. The result is Python, but rarely a
    good program. None if it cannot be written as text."""
    tree = ast.parse(source)
    for _ in range(rng.randrange(start=1, stop=4)):
        change(tree=tree, rng=rng)
    try:
        text = ast.unparse(tree)
        ast.parse(text)
    except (SyntaxError, ValueError, AttributeError, TypeError, IndexError, KeyError):
        return None
    return text


def places(tree: ast.AST) -> Iterator[tuple[ast.AST, str, int | None]]:
    """Every place of the tree where another node could be."""
    for node in ast.walk(tree):
        for name, value in ast.iter_fields(node):
            if isinstance(value, ast.AST):
                yield node, name, None
            elif isinstance(value, list):
                yield from ((node, name, i) for i, item in enumerate(value) if isinstance(item, ast.AST))


def change(tree: ast.AST, rng: random.Random) -> None:
    """One random change."""
    found = list(places(tree))
    node, name, index = rng.choice(found)
    old = getattr(node, name) if index is None else getattr(node, name)[index]
    kind = rng.randrange(6)
    if index is not None and kind == 0:
        del getattr(node, name)[index]
    elif index is not None and kind == 1:
        getattr(node, name).insert(index, deepcopy(old))
    elif index is not None and kind == 2:
        rng.shuffle(getattr(node, name))
    else:
        new = replacement(old=old, found=found, rng=rng)
        if new is None:
            return
        if index is None:
            setattr(node, name, new)
        else:
            getattr(node, name)[index] = new


def replacement(old: ast.AST, found: list[tuple[ast.AST, str, int | None]], rng: random.Random) -> ast.AST | None:
    """Another node of the same kind, from the same program or a new one."""
    if isinstance(old, ast.expr) and rng.random() < 0.4:
        inner = [part for part in ast.walk(old) if isinstance(part, ast.expr)]
        choices: list[ast.expr] = [
            ast.Constant(rng.choice(VALUES)), ast.Name(id=rng.choice(NAMES), ctx=ast.Load()),
            deepcopy(rng.choice(inner)),
            ast.Tuple(elts=[deepcopy(old), deepcopy(old)], ctx=ast.Load()),
            ast.List(elts=[deepcopy(old)], ctx=ast.Load()),
            ast.Call(func=deepcopy(old), args=[], keywords=[]),
            ast.Subscript(value=deepcopy(old), slice=ast.Constant(0), ctx=ast.Load()),
            ast.Attribute(value=deepcopy(old), attr="key", ctx=ast.Load()),
            ast.Starred(value=deepcopy(old), ctx=ast.Load()),
            ast.Lambda(args=ast.arguments(posonlyargs=[], args=[], vararg=None, kwonlyargs=[], kw_defaults=[],
                                          kwarg=None, defaults=[]), body=deepcopy(old)),
            ast.IfExp(test=deepcopy(old), body=deepcopy(old), orelse=ast.Constant(value=None)),
            ast.UnaryOp(op=ast.USub(), operand=deepcopy(old)),
        ]
        return rng.choice(choices)
    base = next((kind for kind in (ast.expr, ast.stmt, ast.operator, ast.cmpop, ast.unaryop, ast.boolop, ast.pattern)
                 if isinstance(old, kind)), type(old))
    same = [value for node, name, index in found
            if isinstance(value := getattr(node, name) if index is None else getattr(node, name)[index], base)]
    return deepcopy(rng.choice(same)) if same else None
