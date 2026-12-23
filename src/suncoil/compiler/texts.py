"""Text as Python sees it: characters, methods and formats."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import ir
from .diagnostics import Span
from .idioms import is_simple, placed
from .typed import Literal, without_none
from .types import BOOL, I64, U64, ArrayType, BoolType, IntType, ListType, TextType, ValueType

if TYPE_CHECKING:
    from .body import BodyChecker

CHARACTER = TextType(4)
"""One character has at most four bytes."""
MAX_TEXT = 1024
"""Bytes of a text or list whose size only follows from other sizes."""
MAX_WIDTH = 200
_SPEC = re.compile(pattern=r"(?:(.)?([<>=^]))?([-+ ])?(#)?(0)?(\d+)?([,_])?(?:\.(\d+))?([a-zA-Z%])?", flags=re.DOTALL)
_BASES = {"b": 2, "o": 8, "d": 10, "x": 16, "X": 16}
_METHODS: dict[str, tuple[list[str], list[str]]] = {
    "upper": ([], []), "lower": ([], []), "strip": ([], ["chars"]), "lstrip": ([], ["chars"]), "rstrip": ([], ["chars"]),
    "removeprefix": (["prefix"], []), "removesuffix": (["suffix"], []), "replace": (["old", "new"], []),
    "count": (["sub"], []), "find": (["sub"], []), "index": (["sub"], []), "split": ([], ["sep", "maxsplit"]),
    "join": (["iterable"], []), "isdigit": ([], []), "isalpha": ([], []), "isalnum": ([], []), "isspace": ([], []),
    "islower": ([], []), "isupper": ([], []),
}
"""Methods of text: parameters that are needed, and others."""
_TESTS = {"isdigit": "is_digit", "isalpha": "is_alpha", "isalnum": "is_alnum", "isspace": "is_blank", "islower": "is_lower",
          "isupper": "is_upper"}
"""Methods that are True or False, and their functions in the runtime."""
_POSITIONAL = {"strip", "lstrip", "rstrip", "removeprefix", "removesuffix", "replace", "count", "find", "index", "join"}
"""Python does not accept the parameters of these methods by name."""


@dataclass
class Layout:
    """What follows ``:`` in an f-string."""

    fill: str
    align: str
    is_zero_padded: bool
    sign: str
    has_prefix: bool
    width: int
    separator: str
    precision: int | None
    kind: str


class Texts:
    """The text of one body."""

    def __init__(self, checker: BodyChecker) -> None:
        self.checker = checker
        self.diag = checker.diag

    # ---- methods -----------------------------------------------------------

    def method(self, node: ast.expr) -> str | None:
        """The name of the method if ``node`` calls one of text."""
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr not in _METHODS:
            return None
        return node.func.attr if isinstance(without_none(self.checker.type_of(node.func.value)), TextType) else None

    def type_of(self, node: ast.Call, name: str) -> ValueType | None:
        """The type of the result of a method. For text, only its kind counts."""
        assert isinstance(node.func, ast.Attribute)
        t = without_none(self.checker.type_of(node.func.value))
        if name in ("count", "index"):
            return U64
        if name == "find":
            return I64
        if name in _TESTS:
            return BOOL
        return t if name != "split" else None

    def call(self, node: ast.Call, name: str, t: ValueType | None = None, count: int | None = None) -> ir.Expr | None:
        """``text.upper()``. ``t``: the type that is needed, if it is known.
        ``count``: how many parts of ``split`` are needed."""
        assert isinstance(node.func, ast.Attribute)
        checker, span = self.checker, Span.of(node)
        given = checker.value(node.func.value)
        required, optional = _METHODS[name]
        if name in _POSITIONAL and node.keywords:
            self.diag.error(code="SC0409", message=f"`{name}` takes its arguments without a name",
                            node=node.keywords[0])
            return None
        bound = checker.bind(call=node, what=name, params=required, optional=optional)
        if given is None or bound is None:
            return None
        text = self.plain_text(given)
        assert text is not None
        if name == "split":
            return self.split(text=text, bound=bound, t=t, count=count, span=span)
        if name == "join":
            return self.join(text=text, parts=bound["iterable"], span=span)
        parts = [self.argument(part) for part in bound.values()]
        checked = [part for part in parts if part is not None]
        if len(checked) != len(parts):
            return None
        if name in _TESTS:
            return ir.ViewCall(name=_TESTS[name], args=[text], type=BOOL, span=span, can_fail=True, is_text=True)
        size = self.size_of(text)
        if name in ("count", "find", "index"):
            function, result = {"count": ("count_text", U64), "find": ("find", I64), "index": ("index_of", U64)}[name]
            return ir.ViewCall(name=function, args=[text, *checked], type=result, span=span, can_fail=name == "index",
                               is_text=True)
        if name == "replace":
            size = self.size_after_replace(text=text, old=checked[0], new=checked[1])
        function, generics = name, str(size)
        if name.endswith("strip"):
            function = "strip_all" if checked else "strip"
            generics = f"{size}, {str(name != 'rstrip').lower()}, {str(name != 'lstrip').lower()}"
        function = "replace_text" if name == "replace" else function
        return ir.ViewCall(name=function, args=[text, *checked], type=TextType(size), span=span, generics=generics,
                           can_fail=True, is_text=True)

    def plain_text(self, value: ir.Expr) -> ir.Expr | None:
        plain = self.checker.plain(value)
        return plain if not isinstance(plain, Literal) and isinstance(plain.type, TextType) else None

    def argument(self, node: ast.expr) -> ir.Expr | None:
        """An argument that must be text."""
        value = self.checker.expr(node)
        text = self.plain_text(value) if value is not None and not isinstance(value, Literal) else None
        if value is not None and text is None:
            found = "an integer" if isinstance(value, Literal) else str(value.type)
            self.diag.error(code="SC0305", message=f"expected text, found {found}", node=node)
        return text

    @staticmethod
    def size_of(text: ir.Expr) -> int:
        assert isinstance(text.type, TextType)
        return max(text.type.max, 1)

    def size_after_replace(self, text: ir.Expr, old: ir.Expr, new: ir.Expr) -> int:
        """The most bytes that ``text.replace(old, new)`` can have."""
        size, added = self.size_of(text), self.size_of(new)
        least = len(old.value.encode()) if isinstance(old, ir.TextConst) else 0
        if least == 0:
            return min(max(size, size + (size + 1) * added), max(size, MAX_TEXT))
        return min(max(size, size // least * added + size % least), max(size, MAX_TEXT))

    def split(
        self, text: ir.Expr, bound: dict[str, ast.expr], t: ValueType | None, count: int | None, span: Span,
    ) -> ir.Expr | None:
        """``text.split(",")``: its list has room for all parts there can be."""
        size, separator, limit = self.size_of(text), bound.get("sep"), None
        if isinstance(separator, ast.Constant) and separator.value is None:
            separator = None
        if "maxsplit" in bound:
            limit = self.checker.constant_number(bound["maxsplit"])
            if limit is None or separator is None:
                self.diag.error(code="SC0409", message="`maxsplit` must be a constant, and needs a separator",
                                node=bound["maxsplit"],
                                hint='for example: text.split(":", 1)')
                return None
            limit = None if limit < 0 else limit
        by = self.argument(separator) if separator is not None else None
        if separator is not None and by is None:
            return None
        if isinstance(by, ir.TextConst) and not by.value and separator is not None:
            self.diag.error(code="SC0306", message="the separator is empty", node=separator,
                            hint="`list(text)` gives the characters")
            return None
        least = len(by.value.encode()) if isinstance(by, ir.TextConst) else 1
        most = size // least + 1 if by is not None else (size + 1) // 2
        most = min(most, limit + 1) if limit is not None else most
        if not (isinstance(t, ListType) and isinstance(t.item, TextType)):
            t = ListType(item=TextType(size), max=min(most, count) if count is not None else most)
            if t.size > MAX_TEXT and count is None:
                self.diag.error(code="SC0307",
                                message=f"up to {most} parts with {size} bytes each need too much memory", node=span,
                                hint="say how many there can be, and how long they are: "
                                     "`parts: Annotated[list[Annotated[str, Max(16)]], Max(4)] = text.split(\",\")`")
                return None
        assert isinstance(t.item, TextType)
        if by is None:
            return ir.ViewCall(name="split_words", args=[text], type=t, span=span, generics=f"{t.max}, {t.item.max}",
                               can_fail=True, is_text=True)
        splits = str(limit) if limit is not None else "{ usize::MAX }"
        return ir.ViewCall(name="split", args=[text, by], type=t, span=span,
                           generics=f"{t.max}, {t.item.max}, {splits}", can_fail=True, is_text=True)

    def join(self, text: ir.Expr, parts: ast.expr, span: Span) -> ir.Expr | None:
        """``", ".join(parts)``"""
        if isinstance(parts, ast.GeneratorExp):
            parts = placed(new=ast.ListComp(elt=parts.elt, generators=parts.generators), like=parts)
        if isinstance(parts, (ast.List, ast.Tuple)):
            return self.join_values(text=text, parts=parts, span=span)
        items = self.checker.value(self.checker.dicts.as_list(parts))
        if items is None:
            return None
        if isinstance(items.type, TextType):
            items = self.checker.value(placed(new=ast.Call(func=ast.Name(id="list", ctx=ast.Load()), args=[parts],
                                                           keywords=[]), like=parts))
        if items is None or not isinstance(items.type, (ListType, ArrayType)) or not isinstance(items.type.item, TextType):
            found = items.type if items is not None else ""
            self.diag.error(code="SC0305", message=f"join(...) needs a list of text, not {found}", node=parts,
                            hint='for example: ", ".join(str(n) for n in numbers)')
            return None
        count = items.type.max if isinstance(items.type, ListType) else items.type.count
        size = min(count * items.type.item.max + max(count - 1, 0) * self.size_of(text), MAX_TEXT)
        return ir.Join(separator=text, parts=items, type=TextType(max(size, 1)), span=span)

    def join_values(self, text: ir.Expr, parts: ast.List | ast.Tuple, span: Span) -> ir.Expr | None:
        """``"-".join([a, b])``, whose values may have different sizes."""
        found = [self.argument(part) for part in parts.elts]
        checked = [part for part in found if part is not None]
        if len(checked) != len(found):
            return None
        if not checked:
            return ir.TextConst(value="", type=TextType(0), span=span)
        most = max(self.size_of(part) for part in checked)
        items = [part if self.size_of(part) == most else ir.Format(parts=[part], type=TextType(most), span=part.span)
                 for part in checked]
        size = min(len(items) * (most + self.size_of(text)), MAX_TEXT)
        return ir.Join(separator=text,
                       parts=ir.ListNew(type=ArrayType(item=TextType(most), count=len(items)), items=items, span=span),
                       type=TextType(size), span=span)

    # ---- characters --------------------------------------------------------

    def subscript(self, text: ir.Expr, node: ast.Subscript) -> ir.Expr | None:
        """``text[0]`` and ``text[1:3]``"""
        span, checker = Span.of(node), self.checker
        if not isinstance(node.slice, ast.Slice):
            index = checker.expr(node.slice)
            if isinstance(index, Literal):
                index = checker.coerce(typed=index, t=I64, node=node.slice)
            if index is None:
                return None
            index = checker.plain(index)
            assert not isinstance(index, Literal)
            if not isinstance(index.type, IntType):
                self.diag.error(code="SC0305", message=f"an index must be an integer, not {index.type}",
                                node=node.slice)
                return None
            return ir.ViewCall(name="character_at", args=[text], type=CHARACTER, span=span, can_fail=True, is_text=True,
                               numbers=[index])
        step = checker.constant_number(node.slice.step) if node.slice.step is not None else 1
        if not step:
            self.diag.error(code="SC0102", message="the step of a slice must be a constant, and not 0", node=node)
            return None
        bounds = checker.slice_bounds(node.slice)
        if bounds is None:
            return None
        size = self.size_of(text)
        constants = [bound.value if isinstance(bound, ir.IntConst) else None for bound in bounds]
        is_known = all(bound is None or isinstance(bound, ir.IntConst) for bound in bounds)
        if is_known and all(constant is None or constant >= 0 for constant in constants) and step > 0:
            count = len(range(size)[constants[0]:constants[1]:step])
            size = max(min(size, 4 * count), 1)
        return ir.Slice(value=text, start=bounds[0], stop=bounds[1], type=TextType(size), span=span, step=step)

    def character_call(self, node: ast.Call, name: str) -> ir.Expr | None:
        """``ord(text)`` and ``chr(number)``"""
        bound = self.checker.bind(call=node, what=name, params=["c" if name == "ord" else "i"])
        if bound is None:
            return None
        argument = next(iter(bound.values()))
        if name == "ord":
            text = self.argument(argument)
            return (ir.ViewCall(name="ord", args=[text], type=U64, span=Span.of(node), can_fail=True, is_text=True)
                    if text is not None else None)
        number = self.checker.expr(argument)
        if isinstance(number, Literal):
            number = self.checker.coerce(typed=number, t=I64, node=argument)
        if number is None:
            return None
        if not isinstance(number.type, IntType):
            self.diag.error(code="SC0305", message=f"chr(...) needs an integer, not {number.type}", node=argument)
            return None
        return ir.ViewCall(name="chr", args=[], type=CHARACTER, span=Span.of(node), can_fail=True, is_text=True,
                           numbers=[number])

    def repeated(self, node: ast.BinOp) -> ir.Expr | None:
        """``"-" * 20``"""
        checker = self.checker
        text_node, count_node = node.left, node.right
        if not isinstance(checker.type_of(text_node), TextType):
            text_node, count_node = count_node, text_node
        times, text = checker.constant_number(count_node), checker.value(text_node)
        if text is None:
            return None
        if times is None:
            self.diag.error(code="SC0302", message="text can only be repeated a constant number of times", node=node,
                            hint="use a loop with `text += ...`")
            return None
        if is_simple(text_node):
            return checker.joined_text(parts=[text] * max(times, 0), node=node)
        name = checker.idioms.temporary("text")
        result = checker.joined_text(parts=[ir.Local(name=name, type=text.type, span=text.span)] * max(times, 0),
                                     node=node)
        return (ir.Compute(stmts=[ir.Let(name=name, type=text.type, value=text, span=text.span)], result=result,
                           type=result.type, span=result.span) if result is not None else None)

    # ---- formats -----------------------------------------------------------

    def formatted(self, piece: ast.FormattedValue) -> str | ir.Expr | None:
        """``{value:>10}`` in an f-string."""
        spec = self.layout_text(piece.format_spec)
        value = self.checker.expr(piece.value)
        if spec is None or value is None:
            return None
        if isinstance(value, Literal):
            try:
                return format(value.value, spec)
            except ValueError:
                self.bad_layout(spec=spec, what="numbers", node=piece)
                return None
        plain = self.checker.plain(value)
        assert not isinstance(plain, Literal)
        layout = self.layout(spec)
        if isinstance(plain.type, IntType):
            is_fine = layout is not None and layout.kind in _BASES and layout.precision is None \
                and not (layout.separator == "," and layout.kind != "d")
            if layout is not None and is_fine:
                return self.number(value=plain, layout=layout, node=piece)
            self.bad_layout(spec=spec, what="integers", node=piece)
            return None
        if isinstance(plain.type, TextType):
            is_fine = layout is not None and layout.kind in ("s", "d") and not layout.separator and not layout.has_prefix \
                and not layout.sign and layout.align != "=" and not spec.endswith("d")
            if layout is not None and is_fine:
                return self.text(value=plain, layout=layout, node=piece)
            self.bad_layout(spec=spec, what="text", node=piece)
            return None
        self.diag.error(code="SC0305", message=f"a format needs a number or text, not {plain.type}", node=piece,
                        hint=f"write `{{str({ast.unparse(piece.value)}):{spec}}}`" if not isinstance(plain.type, BoolType)
                        else "in Python, a bool with a format is 0 or 1; write `str(...)` around it for its name")
        return None

    def bad_layout(self, spec: str, what: str, node: ast.AST) -> None:
        self.diag.error(code="SC0102", message=f"the format `{spec}` does not work with {what}", node=node,
                        hint="for example: `{x:>8}`, `{x:08}`, `{x:,}`, `{x:#x}`, `{x:+}`" if what != "text" else
                        "for example: `{name:<10}`, `{name:^10}`, `{name:.3}`")

    def layout_text(self, spec: ast.expr | None) -> str | None:
        """The text after ``:``. Constants in it are known."""
        text = ""
        for part in spec.values if isinstance(spec, ast.JoinedStr) else []:
            if isinstance(part, ast.Constant):
                text += str(part.value)
                continue
            number = self.checker.constant_number(part.value) if isinstance(part, ast.FormattedValue) else None
            if number is None:
                self.diag.error(code="SC0102", message="a format must be a constant", node=part)
                return None
            text += str(number)
        return text

    @staticmethod
    def layout(spec: str) -> Layout | None:
        """The parts of a format. None if Python has no such format, or a
        width is too large."""
        match = _SPEC.fullmatch(spec)
        if match is None:
            return None
        fill, align, sign, prefix, zero, width, separator, precision, kind = match.groups()
        if int(width or 0) > MAX_WIDTH:
            return None
        fill = fill or ("0" if zero else " ")
        return Layout(fill=fill, align=align or "", is_zero_padded=zero is not None, sign=sign or "",
                      has_prefix=prefix is not None, width=int(width or 0),
                      separator=separator or "", precision=int(precision) if precision is not None else None,
                      kind=kind or "d")

    def number(self, value: ir.Expr, layout: Layout, node: ast.AST) -> ir.Expr | None:
        """An integer with a format."""
        assert isinstance(value.type, IntType)
        base = _BASES[layout.kind]
        most = max(abs(value.type.min), value.type.max)
        digits = 0
        while most:
            digits, most = digits + 1, most // base
        digits += digits // (3 if base == 10 else 4) if layout.separator else 0
        prefix = f"0{layout.kind}" if layout.has_prefix and base != 10 else ""
        size = max(digits + 1 + len(prefix), layout.width + 1) * (len(layout.fill.encode()) if layout.width else 1)
        parts = [
            f"fill: {_character(layout.fill)}", f"align: {_byte(layout.align or ('=' if layout.is_zero_padded else '>'))}", f"sign: {_byte(layout.sign or '-')}",
            f"base: {base}", f"is_upper: {str(layout.kind == 'X').lower()}", f'prefix: "{prefix}"', f"width: {layout.width}",
            f"separator: {_byte(layout.separator) if layout.separator else 0}"]
        return ir.Padded(name="format_number", value=value, options=f"&rt::Layout {{ {', '.join(parts)} }}",
                         type=TextType(size), span=Span.of(node))

    def text(self, value: ir.Expr, layout: Layout, node: ast.AST) -> ir.Expr | None:
        """Text with a format."""
        width = layout.width * len(layout.fill.encode())
        most = str(layout.precision) if layout.precision is not None else "usize::MAX"
        options = f"{_character(layout.fill)}, {_byte(layout.align or '<')}, {layout.width}, {most}"
        return ir.Padded(name="format_text", value=value, options=options, type=TextType(self.size_of(value) + width),
                         span=Span.of(node))


def _character(text: str) -> str:
    """A character in Rust."""
    return f"'\\u{{{ord(text):x}}}'" if text in "\\'" or not text.isprintable() else f"'{text}'"


def _byte(text: str) -> str:
    return f"b'{text}'"
