"""Compiler diagnostics: errors that point at the Python source.

Every diagnostic has a stable code (``SC0301``), a plain-English message, a
source span and, where possible, a hint that says how to fix it.

Code ranges:
    SC01xx  syntax and unsupported Python features
    SC02xx  names and imports
    SC03xx  types
    SC04xx  accounts and instructions
"""

from __future__ import annotations

import ast
from dataclasses import dataclass


@dataclass(frozen=True)
class Span:
    """A source range. Lines are 1-based, columns 0-based (as in ``ast``)."""

    line: int
    col: int
    end_line: int
    end_col: int

    @staticmethod
    def of(node: ast.AST) -> Span:
        line = getattr(node, "lineno", 1)
        col = getattr(node, "col_offset", 0)
        end_line = getattr(node, "end_lineno", None) or line
        end_col = getattr(node, "end_col_offset", None)
        if end_col is None:
            end_col = col + 1
        return Span(line, col, end_line, end_col)


@dataclass(frozen=True)
class Diagnostic:
    code: str
    message: str
    span: Span
    hint: str | None = None

    def render(self, path: str, source: str) -> str:
        """Render in the style of rustc: message, location, excerpt, hint."""
        lines = source.splitlines()
        s = self.span
        out = [f"error[{self.code}]: {self.message}", f"  --> {path}:{s.line}:{s.col + 1}"]
        if 1 <= s.line <= len(lines):
            text = lines[s.line - 1]
            gutter = " " * len(str(s.line))
            end = s.end_col if s.end_line == s.line else len(text)
            width = max(1, end - s.col)
            out += [
                f"{gutter} |",
                f"{s.line} | {text}",
                f"{gutter} | {' ' * s.col}{'^' * width}",
            ]
        if self.hint:
            out.append(f"  = help: {self.hint}")
        return "\n".join(out)


class CompileError(Exception):
    """Raised when a program has errors; carries every diagnostic found."""

    def __init__(self, diagnostics: list[Diagnostic]) -> None:
        super().__init__(f"{len(diagnostics)} error(s)")
        self.diagnostics = diagnostics


class Diagnostics:
    """Collects diagnostics so one run reports as many errors as possible."""

    def __init__(self) -> None:
        self.items: list[Diagnostic] = []

    def error(self, code: str, message: str, node: ast.AST | Span, hint: str | None = None) -> None:
        span = node if isinstance(node, Span) else Span.of(node)
        self.items.append(Diagnostic(code, message, span, hint))

    def __bool__(self) -> bool:
        return bool(self.items)
