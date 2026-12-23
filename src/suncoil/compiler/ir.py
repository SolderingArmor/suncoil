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
- ``and``/``or`` short-circuit; operands are evaluated left to right.
- Values are copied on assignment.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .diagnostics import Span
from .types import (
    ADDRESS, BOOL, HASH, U8, U64, AddressType, ArrayType, BoolType, DictType, EnumType, IntType, ListType, OptionType, SetType, StructType,
    TextType, TupleType, ValueType, has_fixed_size,
)

# ---- Program structure -----------------------------------------------------

DISCRIMINATOR_SIZE = 8


@dataclass
class Field:
    name: str
    type: ValueType
    span: Span
    implicit: bool = False  # added by the compiler (the PDA bump)


@dataclass
class SeedBytes:
    """A constant seed: a string or bytes literal, or a typed integer
    constant such as ``u8(1)`` (little-endian)."""

    value: bytes
    span: Span


@dataclass
class SeedField:
    """A seed read from a field of the account itself: ``self.owner``.
    Addresses give 32 bytes, integers their little-endian bytes, bools and
    enums 1 byte, text and bytes their content without the length."""

    field: Field
    span: Span


Seed = SeedBytes | SeedField

MAX_SEEDS = 15  # Solana allows 16 seeds; the bump is the 16th
MAX_SEED_LEN = 32


def seed_size(t: ValueType) -> int | None:
    """The largest seed a value gives, or None if the type cannot be a seed."""
    match t:
        case IntType() | BoolType() | AddressType() | EnumType():
            return t.size
        case TextType():
            return t.max
        case ListType():
            return t.max if t.item.size == 1 else None
        case ArrayType():
            return t.count if t.item.size == 1 else None
        case OptionType() | StructType() | DictType() | SetType():
            return None


@dataclass
class AccountDef:
    """Data layout of an ``@account`` class (Anchor-compatible: 8-byte
    discriminator ``sha256("account:<Name>")[:8]``, then Borsh fields).

    A class with a ``seeds()`` method is a PDA type (ADR 0003): every account
    of the type lives at the canonical PDA of its seeds, and the canonical
    bump is stored in an implicit trailing ``bump: u8`` field."""

    name: str
    fields: list[Field]
    span: Span
    seeds: list[Seed] | None = None
    methods: list[Function] = field(default_factory=list)

    BUMP = "bump"

    @property
    def pda(self) -> bool:
        return self.seeds is not None

    @property
    def size(self) -> int:
        """The space of the account: room for the largest value of each field."""
        return DISCRIMINATOR_SIZE + sum(f.type.size for f in self.fields)

    def field(self, name: str) -> Field | None:
        return next((f for f in self.fields if f.name == name), None)

    def offsets(self) -> dict[str, int]:
        """Byte offsets of the fields that always are at the same place."""
        offsets: dict[str, int] = {}
        offset = DISCRIMINATOR_SIZE
        for f in self.fields:
            offsets[f.name] = offset
            if not has_fixed_size(f.type):
                break
            offset += f.type.size
        return offsets

    def seed_fields(self) -> set[str]:
        return {s.field.name for s in self.seeds or [] if isinstance(s, SeedField)}


@dataclass
class EventDef:
    """An ``@event`` class. Logged as an Anchor event: 8-byte discriminator
    ``sha256("event:<Name>")[:8]``, then the Borsh fields."""

    name: str
    fields: list[DataParam]
    span: Span


class AccountKind(Enum):
    SIGNER = "signer"  # a transaction signer, no data (``Signer`` or ``Payer``)
    PROGRAM_ACCOUNT = "account"  # an account of one of this program's @account types
    WALLET = "wallet"  # any system-owned account (``Wallet``)
    TOKEN_ACCOUNT = "token_account"  # SPL Token or Token-2022 account
    MINT = "mint"  # SPL Token or Token-2022 mint
    PROGRAM = "program"  # any executable account (``Program``)
    TRANSACTION = "transaction"  # the Instructions sysvar (``Transaction``); ``address`` is set
    ANY = "any"  # no checks (``AnyAccount``)
    SYSTEM_PROGRAM = "system_program"  # implicit, for Init and transfers from signers
    TOKEN_PROGRAM = "token_program"  # implicit, for token calls
    TOKEN_2022_PROGRAM = "token_2022_program"  # implicit, together with the one above
    ASSOCIATED_TOKEN_PROGRAM = "associated_token_program"  # implicit, for create_token_account


@dataclass
class AccountParam:
    """An account the instruction receives. The flags are the checks the back
    end must generate before the body runs."""

    name: str
    kind: AccountKind
    account: AccountDef | None  # for PROGRAM_ACCOUNT
    span: Span
    signer: bool = False  # keypair Init accounts sign their creation; PDA Init accounts do not
    writable: bool = False
    init: bool = False  # created by this instruction (must be system-owned and empty)
    may_exist: bool = False  # with ``init``: used as it is if it exists (``InitIfNeeded``)
    payer: bool = False  # a ``Payer``: a writable signer that pays rent for Init accounts
    implicit: bool = False  # added by the compiler, not written by the user
    is_self: bool = False  # `self` in a method of an @account class
    address: bytes | None = None  # the only accepted address, from ``At(...)``
    optional: bool = False  # ``Profile | None``: the program's own address stands for a missing one


@dataclass
class RestParam:
    """``rest: list[AnyAccount]``: all accounts after the declared ones. With
    an ``account`` class, a loop holds the data of one of them at a time."""

    name: str
    writable: bool
    span: Span
    kind: AccountKind = AccountKind.ANY
    account: AccountDef | None = None


@dataclass
class DataParam:
    """An argument of an instruction (Borsh-decoded from instruction data) or
    of a function, or a field of an event. ``is_fixed``: it is ``*args``,
    a tuple in Python."""

    name: str
    type: ValueType
    span: Span
    is_fixed: bool = False
    is_changed: bool = False  # the function changes this list or struct of its caller


@dataclass
class ErrorDef:
    """A user error from ``require``. Codes start at 6000 (Anchor's first
    user error code), in order of first appearance; equal messages share a
    code."""

    code: int
    message: str


@dataclass
class Instruction:
    """An ``@instruction`` function. Discriminator: ``sha256("global:<name>")[:8]``
    unless the program sets its own. ``accounts`` is in transaction order: the
    user's account parameters in source order, then implicit accounts, then
    ``rest``."""

    name: str
    discriminator: bytes
    accounts: list[AccountParam]
    args: list[DataParam]
    returns: ValueType | None  # sent as Solana return data
    body: list[Stmt]
    span: Span
    rest: RestParam | None = None
    doc: str = ""
    settles: bool = False  # moves lamports directly, and creates accounts after that


PlacePath = tuple[str, ...]
"""A variable or account field, then the fields and items inside it. A
variable starts with an empty name, a value parameter with ``@``."""


@dataclass(frozen=True)
class Origin:
    """A variable, or the part of it at ``part``, is a copy of ``place``. In
    Python both would be the same object."""

    part: PlacePath
    place: PlacePath


@dataclass
class Function:
    """A helper function, or a method of an ``@account`` class (then ``self_``
    is the account, writable if the method changes it). ``params`` is in
    source order. ``native`` names a Rust file that implements it."""

    name: str
    params: list[AccountParam | DataParam]
    returns: ValueType | None
    body: list[Stmt]
    span: Span
    self_: AccountParam | None = None
    native: str | None = None
    programs: list[AccountKind] = field(default_factory=list)  # programs it calls, passed by the caller
    returns_fresh: bool = True  # False: it returns a value that is also stored elsewhere
    uses_self_account: bool = False  # it also gets the account of ``self``, not only its data
    returned: list[Origin] = field(default_factory=list)  # where, by the names of its parameters
    owner: str | None = None  # the @struct class of a method; `self` is then its first parameter
    outer: str = ""  # the function around it
    number: int = 0  # tells apart functions inside of others, and versions of one with `*args`

    @property
    def title(self) -> str:
        """Its name in the program: ``function``, or ``Class.method``."""
        owner = self.self_.account.name if self.self_ is not None and self.self_.account is not None else self.owner
        if self.outer:
            return f"{self.outer}.{self.name}"
        return f"{owner}.{self.name}" if owner is not None else self.name

    @property
    def key(self) -> str:
        """Like the title, but no two functions have the same."""
        return f"{self.title}#{self.number}" if self.number else self.title

    @property
    def has_effect(self) -> bool:
        """True if a call may change something, so its place in the order of
        evaluation matters."""
        accounts = [p for p in self.params if isinstance(p, AccountParam)]
        if self.self_ is not None:
            accounts.append(self.self_)
        changes_value = any(isinstance(p, DataParam) and p.is_changed for p in self.params)
        return changes_value or bool(self.programs) or any(a.writable for a in accounts)


@dataclass
class Program:
    name: str
    accounts: list[AccountDef]
    instructions: list[Instruction]
    errors: list[ErrorDef]
    enums: list[EnumType] = field(default_factory=list)
    structs: list[StructType] = field(default_factory=list)
    events: list[EventDef] = field(default_factory=list)
    functions: list[Function] = field(default_factory=list)
    sources: dict[str, str] = field(default_factory=dict)  # file name -> Python source
    native: dict[str, str] = field(default_factory=dict)  # module name -> Rust source
    constant_lists: dict[str, Expr] = field(default_factory=dict)
    tuples: list[TupleType] = field(default_factory=list)  # that functions return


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
class AddressConst:
    value: bytes
    span: Span
    type: AddressType = ADDRESS


@dataclass
class EnumConst:
    variant: str
    type: EnumType
    span: Span


@dataclass
class TextConst:
    value: str
    type: TextType
    span: Span


@dataclass
class Format:
    """``f"text {value}"``"""

    parts: list[str | Expr]
    type: TextType
    span: Span


@dataclass
class BytesConst:
    value: bytes
    type: ArrayType | ListType
    span: Span


@dataclass
class NoneConst:
    type: OptionType
    span: Span


@dataclass
class Local:
    name: str
    type: ValueType
    span: Span


@dataclass
class Arg:
    """Reads an argument."""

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
class StructField:
    """Reads ``value.field`` of a struct value."""

    base: Expr
    name: str
    type: ValueType
    span: Span


@dataclass
class Index:
    """Reads ``items[index]``; an index out of range aborts. The index of a
    dict is a key."""

    base: Expr
    index: Expr
    type: ValueType
    span: Span


@dataclass
class StructNew:
    type: StructType
    values: list[Expr]  # in field order
    span: Span


@dataclass
class ListNew:
    type: ListType | ArrayType
    items: list[Expr]
    span: Span


@dataclass
class CollectionNew:
    """``{key: value}`` or, without ``values``, ``{item}``"""

    type: DictType | SetType
    keys: list[Expr]
    values: list[Expr]
    span: Span


@dataclass
class CollectionCall:
    """A method of a dict or set that changes nothing."""

    name: str  # in the runtime
    items: Expr
    args: list[Expr]
    type: ValueType
    span: Span
    can_fail: bool = False


@dataclass
class ConstantList:
    """The name of a constant list or struct."""

    name: str
    type: ValueType
    span: Span


@dataclass
class Slice:
    """``items[start:stop:step]``. An ``ArrayType`` is cut at constant places."""

    value: Expr
    start: Expr | None
    stop: Expr | None
    type: ListType | ArrayType | TextType
    span: Span
    step: int = 1

    @property
    def is_plain(self) -> bool:
        """True without a step, from an unsigned start to an unsigned stop."""
        bounds = [bound for bound in (self.start, self.stop) if bound is not None]
        is_unsigned = all(isinstance(b.type, IntType) and not b.type.signed for b in bounds)
        return self.step == 1 and self.start is not None and is_unsigned


@dataclass
class FromBytes:
    """``u64.from_bytes(data, "little")``"""

    data: Expr
    is_big: bool
    type: IntType
    span: Span


@dataclass
class Copied:
    """``deepcopy(value)``: a new value. For the compiled program every value
    is one; this only says that Python also has two objects."""

    value: Expr
    type: ValueType
    span: Span


@dataclass
class Some:
    """A value where ``T | None`` is expected."""

    value: Expr
    type: OptionType
    span: Span


@dataclass
class Unwrap:
    """An optional value where ``T`` is expected; None aborts."""

    value: Expr
    type: ValueType
    span: Span


@dataclass
class IsNone:
    value: Expr
    span: Span
    type: BoolType = BOOL


@dataclass
class Length:
    """``len(items)``; for text, its length in bytes."""

    value: Expr
    span: Span
    type: IntType = U64


@dataclass
class Contains:
    item: Expr
    items: Expr
    span: Span
    type: BoolType = BOOL


@dataclass
class Pop:
    """``items.pop()`` and ``items.pop(index)``: removes and returns an item."""

    items: Expr
    type: ValueType
    span: Span
    index: Expr | None = None  # None: the last one


@dataclass
class Count:
    """``items.count(item)``"""

    item: Expr
    items: Expr
    span: Span
    type: IntType = U64


@dataclass
class Position:
    """``items.index(item)``"""

    item: Expr
    items: Expr
    span: Span
    type: IntType = U64


@dataclass
class KeyRef:
    """Reads an account's address: ``signer.key`` or ``address_of(vault)``."""

    account: AccountParam
    span: Span
    type: AddressType = ADDRESS


@dataclass
class IsGiven:
    """``account is not None``, for an optional account."""

    account: AccountParam
    span: Span
    type: BoolType = BOOL


class Info(Enum):
    """Facts about an account that Solana provides."""

    LAMPORTS = "lamports_of"
    SIZE = "data_size"
    OWNER = "owner_of"
    IS_SIGNER = "is_signer"
    IS_WRITABLE = "is_writable"


@dataclass
class AccountInfo:
    """Reads ``info`` of an account, always up to date."""

    info: Info
    account: AccountParam
    type: ValueType
    span: Span


@dataclass
class TokenField:
    """Reads a field of a ``TokenAccount`` or ``Mint``, always up to date."""

    account: AccountParam
    name: str
    type: ValueType
    span: Span


@dataclass
class ReadData:
    """``read(account, offset, T)``: decodes a value from raw account data."""

    account: AccountParam
    offset: Expr
    type: ValueType
    span: Span


@dataclass
class TransactionInfo:
    """Reads the running transaction. ``name`` is a function in
    ``transaction.rs``. An instruction is its index, which ``at`` and
    ``from_end`` have checked."""

    name: str
    account: AccountParam
    args: list[Expr]
    type: ValueType
    span: Span


@dataclass
class InstructionCalls:
    """``instruction.calls(function, name=address)``. The front end fills in
    ``discriminator`` and ``positions`` when it knows all instructions."""

    account: AccountParam
    index: Expr
    function: str
    names: list[str]
    addresses: list[Expr]
    span: Span
    discriminator: bytes = b""
    positions: list[int] = field(default_factory=list)
    type: BoolType = BOOL


@dataclass
class InstructionVerifies:
    """``instruction.verifies(signer, *message)``"""

    account: AccountParam
    index: Expr
    signer: Expr
    message: list[Expr]
    span: Span
    type: BoolType = BOOL


@dataclass
class RuntimeCall:
    """A library function without account parameters, such as ``now()``."""

    name: str
    args: list[Expr]
    type: ValueType
    span: Span


@dataclass
class ReturnedValue:
    """``returned_value(program, T)``: what a called program returned."""

    program: AccountParam
    type: ValueType
    span: Span


@dataclass
class Hash:
    """``sha256(...)`` or ``keccak256(...)`` of the encoded values."""

    name: str
    values: list[Expr]
    span: Span
    type: ArrayType = HASH


@dataclass
class FindAddress:
    """``find_address(*seeds)``: the canonical PDA of the seeds."""

    seeds: list[Expr]
    program: Expr | None  # None: this program
    span: Span
    type: AddressType = ADDRESS


@dataclass
class Call:
    """Calls a helper function, or a method on ``receiver``. Account
    arguments are given as the caller's ``AccountParam``."""

    function: Function
    receiver: AccountParam | None
    args: list[Expr | AccountParam]
    span: Span

    @property
    def type(self) -> ValueType:
        assert self.function.returns is not None  # checked by the front end
        return self.function.returns


@dataclass
class IntCall:
    """``min``, ``max``, ``abs``, ``isqrt``, ``mul_div``, ``mul_div_up`` or
    ``wrapping_add/sub/mul`` of integers."""

    name: str
    args: list[Expr]
    type: IntType
    span: Span


class BinOpKind(Enum):
    ADD = "+"
    SUB = "-"
    MUL = "*"
    FLOORDIV = "//"
    MOD = "%"
    POW = "**"
    SHL = "<<"
    SHR = ">>"
    AND = "&"
    OR = "|"
    XOR = "^"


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


@dataclass
class Invert:
    """``~x`` of a signed integer (as Python: ``-x - 1``)."""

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


@dataclass
class Compute:
    """Statements that lead to a value, for example a loop that adds."""

    stmts: list[Stmt]
    result: Expr
    type: ValueType
    span: Span


@dataclass
class Zero:
    """What a variable has before ``:=`` gives it a value."""

    type: ValueType
    span: Span


@dataclass
class NotEmpty:
    """``max(...)``: fails if there was no item, so ``value`` is None."""

    value: Expr
    type: ValueType
    span: Span


@dataclass
class ViewCall:
    """A function of the runtime crate that looks at lists, text or bytes.
    ``generics`` and ``options`` are Rust."""

    name: str
    args: list[Expr]
    type: ValueType
    span: Span
    generics: str = ""
    can_fail: bool = False
    is_text: bool = False  # it takes `&str`
    numbers: list[Expr] = field(default_factory=list)  # integers that follow, as `i64`


@dataclass
class Join:
    """``separator.join(parts)``"""

    separator: Expr
    parts: Expr
    type: TextType
    span: Span


@dataclass
class Padded:
    """``f"{value:>10}"``, by a function of the runtime crate. ``options``
    is Rust."""

    name: str
    value: Expr
    options: str
    type: TextType
    span: Span


@dataclass
class EnumNumber:
    """``color.value``"""

    value: Expr
    span: Span
    type: IntType = U8


@dataclass
class EnumOfNumber:
    """``Color(number)``"""

    number: Expr
    type: EnumType
    span: Span


@dataclass
class NumberBytes:
    """``number.to_bytes(8, "little")``"""

    number: Expr
    is_big: bool
    type: ArrayType
    span: Span


Expr = (
    IntConst | BoolConst | AddressConst | EnumConst | TextConst | Format | BytesConst | NoneConst
    | Local | Arg | FieldRef | StructField | Index | StructNew | ListNew | CollectionNew | CollectionCall | ConstantList | Slice | FromBytes | Copied | Some | Unwrap | IsNone
    | Length | Contains | Pop | Position | Count | KeyRef | IsGiven | AccountInfo | TokenField | ReadData | TransactionInfo | InstructionCalls
    | InstructionVerifies | RuntimeCall | ReturnedValue
    | Compute | Zero | NotEmpty | ViewCall | Join | Padded | EnumNumber | EnumOfNumber | NumberBytes | Hash | FindAddress | Call | IntCall | BinOp | Neg | Invert | Compare | BoolOp | Not | Convert | IfExpr
)

Place = FieldRef | StructField | Index | Local | Unwrap
"""Expressions that can be assigned to."""


# ---- Statements ------------------------------------------------------------


@dataclass
class Let:
    """First assignment of a local variable."""

    name: str
    type: ValueType
    value: Expr
    span: Span
    is_declared: bool = False  # by an `if` around it, in its `defines`


@dataclass
class Assign:
    """``target = value``. If ``augmented``, it is ``target += ...`` or
    similar: ``value`` is a ``BinOp`` whose left side is ``target``, and the
    indexes in ``target`` are evaluated once, before the right side."""

    target: Place
    value: Expr
    span: Span
    augmented: bool = False


@dataclass
class Append:
    items: Expr  # a place
    value: Expr
    span: Span


@dataclass
class Insert:
    """``items.insert(index, value)``: as in Python, at the end if ``index`` is
    larger than the length."""

    items: Expr  # a place
    index: Expr
    value: Expr
    span: Span


@dataclass
class CollectionChange:
    """A method of a dict or set that changes it."""

    name: str  # in the runtime
    items: Expr  # a place
    args: list[Expr]
    span: Span


@dataclass
class Extend:
    """``items += value``, for lists, text and bytes."""

    items: Expr  # a place
    value: Expr
    span: Span


@dataclass
class Replace:
    """``items[start:stop] = value``. ``value`` None: ``del items[start:stop]``.
    An ``ArrayType`` keeps its size."""

    items: Expr  # a place
    start: Expr | None
    stop: Expr | None
    value: Expr | None
    span: Span


@dataclass
class Clear:
    items: Expr  # a place
    span: Span


@dataclass
class Require:
    cond: Expr
    error: ErrorDef
    span: Span


@dataclass
class Raise:
    """Always fails: ``raise ValueError("message")``."""

    error: ErrorDef
    span: Span


@dataclass
class If:
    cond: Expr
    then: list[Stmt]
    else_: list[Stmt]
    span: Span
    defines: list[tuple[str, ValueType]] = field(default_factory=list)  # variables that exist after it


@dataclass
class While:
    cond: Expr
    body: list[Stmt]
    span: Span


@dataclass
class ForRange:
    """``for name in range(start, stop)``."""

    name: str
    type: IntType
    start: Expr
    stop: Expr | None  # None: down to 0, for `range(n, -1, -1)`
    body: list[Stmt]
    span: Span
    step: int = 1
    is_reversed: bool = False  # `reversed(range(start, stop))`


@dataclass
class ForEach:
    """``for name in items``. As in Python, the loop sees items appended
    while it runs."""

    name: str
    items: Expr
    type: ValueType
    body: list[Stmt]
    span: Span
    index: str | None = None  # `for index, name in enumerate(items)`
    is_reversed: bool = False
    value_name: str | None = None  # `for name, value_name in items.items()`, of a dict
    can_change: bool = False  # the body may add or remove keys of a dict or set


@dataclass
class ForAccounts:
    """``for account in rest``."""

    account: AccountParam
    rest: RestParam
    body: list[Stmt]
    span: Span
    index: str | None = None


@dataclass
class LetAccount:
    """``account = rest[index]``"""

    account: AccountParam
    rest: RestParam
    index: Expr
    span: Span


@dataclass
class Break:
    span: Span


@dataclass
class Continue:
    span: Span


@dataclass
class Return:
    value: Expr | None
    span: Span


@dataclass
class ExprStmt:
    """A call or ``pop()`` whose value, if any, is not used."""

    value: Expr
    span: Span


@dataclass
class PdaAuthority:
    """A PDA without data that this program signs for: its seeds."""

    account: AccountParam
    seeds: list[Expr]


Authority = AccountParam | PdaAuthority
"""Who authorizes a call: a signer, an account of this program (the program
signs with its stored seeds), or a PDA given by its seeds."""


@dataclass
class TransferLamports:
    """From an account of this program: its balance is changed directly and
    must stay rent-exempt. Otherwise: a System Program call."""

    source: Authority
    target: AccountParam
    amount: Expr
    span: Span


@dataclass
class CloseAccount:
    """Sends all lamports to ``target`` and deletes the account."""

    account: AccountParam
    target: AccountParam
    span: Span


@dataclass
class TokenCall:
    """An SPL Token call. ``accounts`` are its accounts before the authority,
    in the token program's order. ``mint`` makes a transfer a checked one."""

    name: str  # "transfer" | "mint" | "burn" | "close" | "freeze" | "thaw" | "approve" | "revoke"
    accounts: tuple[AccountParam, ...]
    authority: Authority
    amount: Expr | None
    mint: AccountParam | None
    span: Span


@dataclass
class CreateTokenAccount:
    """Creates the associated token account of ``owner`` if it is missing."""

    payer: AccountParam
    account: AccountParam
    owner: AccountParam
    mint: AccountParam
    span: Span


@dataclass
class SetAuthority:
    """Changes who may mint tokens or freeze accounts. None: nobody, forever."""

    kind: str  # "MINT_TOKENS" | "FREEZE_ACCOUNT"
    mint: AccountParam
    authority: Authority
    new_authority: Expr
    span: Span


@dataclass
class CreateMint:
    payer: AccountParam
    mint: Authority
    authority: Expr
    decimals: Expr
    span: Span
    freeze_authority: Expr | None = None
    metadata: list[Expr] | None = None  # name, symbol, uri: stored in a Token-2022 mint


@dataclass
class Invoke:
    """Calls any program. ``accounts`` are (account, writable, signer)."""

    program: AccountParam
    accounts: list[tuple[AccountParam, bool, bool]]
    rest: RestParam | None  # `*rest`: passed after `accounts`
    data: list[tuple[Expr, bool]]  # (value, raw): raw text and bytes have no length
    authority: Authority | None
    span: Span


@dataclass
class WriteData:
    """``write(account, offset, value)``: encodes values into raw data. The
    flag is True for ``raw(...)``."""

    account: AccountParam
    offset: Expr
    data: list[tuple[Expr, bool]]
    span: Span


@dataclass
class CreateRawAccount:
    """Creates an account of this program that has no class."""

    payer: AccountParam
    account: Authority
    size: Expr
    span: Span


@dataclass
class ResizeData:
    account: AccountParam
    size: Expr
    span: Span


@dataclass
class Emit:
    event: EventDef
    values: list[Expr]  # in field order
    span: Span


@dataclass
class Print:
    parts: list[str | Expr]
    span: Span


@dataclass
class Sort:
    """``items.sort()``. ``keys`` is a variable with the key of each item."""

    items: Expr
    is_descending: bool
    span: Span
    keys: Expr | None = None


@dataclass
class Reverse:
    """``items.reverse()``"""

    items: Expr
    span: Span


Stmt = (
    Raise | Let | Assign | CollectionChange | Append | Insert | Extend | Clear | Require | If | While | ForRange | ForEach | ForAccounts | LetAccount | Break | Continue
    | Return | ExprStmt | TransferLamports | CloseAccount | TokenCall | SetAuthority | CreateTokenAccount | CreateMint | Invoke
    | WriteData | CreateRawAccount | ResizeData | Emit | Print | Sort | Reverse | Replace
)


def root(place: Expr) -> Expr:
    """The variable or account field that a place is part of."""
    while isinstance(place, (StructField, Index, Unwrap)):
        place = place.value if isinstance(place, Unwrap) else place.base
    return place
