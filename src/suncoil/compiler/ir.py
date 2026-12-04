"""Typed intermediate representation: the contract between front and back end.

The front end produces a fully resolved and type-checked ``Program``. Every
expression carries its concrete type, every account parameter carries the
checks the back end must generate, and every node keeps its source span so
generated code and runtime errors can point back at the Python line.

Semantics the back end must preserve:
- Integer arithmetic is checked: overflow, underflow, division by zero and
  out-of-range conversions abort the transaction.
- ``//`` and ``%`` follow Python semantics (floor division; the remainder has
  the sign of the divisor), so compiled and plain-Python runs agree.
- ``and``/``or`` short-circuit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .diagnostics import Span
from .types import BOOL, AddressType, BoolType, IntType, ValueType

# ---- Program structure -----------------------------------------------------


@dataclass
class Field:
    name: str
    type: ValueType
    offset: int
    span: Span


@dataclass
class AccountDef:
    """Data layout of an ``@account`` class (Anchor-compatible: 8-byte
    discriminator ``sha256("account:<Name>")[:8]``, then Borsh fields)."""

    name: str
    fields: list[Field]
    span: Span

    DISCRIMINATOR_SIZE = 8

    @property
    def size(self) -> int:
        return self.DISCRIMINATOR_SIZE + sum(f.type.size for f in self.fields)

    def field(self, name: str) -> Field | None:
        return next((f for f in self.fields if f.name == name), None)


class AccountKind(Enum):
    SIGNER = "signer"  # a transaction signer, no data
    PROGRAM_ACCOUNT = "account"  # an account of one of this program's @account types
    SYSTEM_PROGRAM = "system_program"  # implicit, added for Init


@dataclass
class AccountParam:
    """An account the instruction receives. The flags are the checks the back
    end must generate before the body runs."""

    name: str
    kind: AccountKind
    account: AccountDef | None  # for PROGRAM_ACCOUNT
    signer: bool
    writable: bool
    init: bool  # created by this instruction (must be system-owned and empty)
    payer: bool  # pays rent for Init accounts
    implicit: bool  # added by the compiler, not written by the user
    span: Span


@dataclass
class DataParam:
    """An instruction argument, Borsh-decoded from instruction data."""

    name: str
    type: ValueType
    span: Span


@dataclass
class ErrorDef:
    """A user error from ``require``. Codes start at 6000 (Anchor's first
    user error code), in order of first appearance; equal messages share a
    code."""

    code: int
    message: str


@dataclass
class Instruction:
    """An ``@instruction`` function. Discriminator: ``sha256("global:<name>")[:8]``.
    ``accounts`` is in transaction order: the user's account parameters in
    source order, then implicit accounts."""

    name: str
    accounts: list[AccountParam]
    args: list[DataParam]
    body: list[Stmt]
    span: Span


@dataclass
class Program:
    name: str
    accounts: list[AccountDef]
    instructions: list[Instruction]
    errors: list[ErrorDef]


# ---- Expressions -----------------------------------------------------------


@dataclass
class IntConst:
    value: int
    type: IntType
    span: Span


@dataclass
class BoolConst:
    value: bool
    span: Span
    type: BoolType = BOOL


@dataclass
class Local:
    name: str
    type: ValueType
    span: Span


@dataclass
class Arg:
    """Reads an instruction argument."""

    param: DataParam
    span: Span

    @property
    def type(self) -> ValueType:
        return self.param.type


@dataclass
class FieldRef:
    """Reads ``account.field``."""

    account: AccountParam
    field: Field
    span: Span

    @property
    def type(self) -> ValueType:
        return self.field.type


@dataclass
class KeyRef:
    """Reads an account's address: ``signer.key``."""

    account: AccountParam
    span: Span
    type: AddressType = field(default_factory=AddressType)


class BinOpKind(Enum):
    ADD = "+"
    SUB = "-"
    MUL = "*"
    FLOORDIV = "//"
    MOD = "%"


@dataclass
class BinOp:
    op: BinOpKind
    left: Expr
    right: Expr
    type: IntType
    span: Span


@dataclass
class Neg:
    operand: Expr
    type: IntType
    span: Span


class CompareKind(Enum):
    EQ = "=="
    NE = "!="
    LT = "<"
    LE = "<="
    GT = ">"
    GE = ">="


@dataclass
class Compare:
    op: CompareKind
    left: Expr
    right: Expr
    span: Span
    type: BoolType = BOOL


@dataclass
class BoolOp:
    op: str  # "and" | "or"
    values: list[Expr]
    span: Span
    type: BoolType = BOOL


@dataclass
class Not:
    operand: Expr
    span: Span
    type: BoolType = BOOL


@dataclass
class Convert:
    """Checked integer conversion, e.g. ``u64(x)``."""

    operand: Expr
    type: IntType
    span: Span


@dataclass
class IfExpr:
    cond: Expr
    then: Expr
    else_: Expr
    type: ValueType
    span: Span


Expr = IntConst | BoolConst | Local | Arg | FieldRef | KeyRef | BinOp | Neg | Compare | BoolOp | Not | Convert | IfExpr


# ---- Statements ------------------------------------------------------------


@dataclass
class Let:
    """First assignment of a local variable."""

    name: str
    type: ValueType
    value: Expr
    span: Span


@dataclass
class AssignLocal:
    name: str
    value: Expr
    span: Span


@dataclass
class AssignField:
    account: AccountParam
    field: Field
    value: Expr
    span: Span


@dataclass
class Require:
    cond: Expr
    error: ErrorDef
    span: Span


@dataclass
class If:
    cond: Expr
    then: list[Stmt]
    else_: list[Stmt]
    span: Span


@dataclass
class Return:
    span: Span


Stmt = Let | AssignLocal | AssignField | Require | If | Return
