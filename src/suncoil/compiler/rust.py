"""Rust back end: typed IR -> a Cargo crate on Pinocchio (ADR 0001).

The generated crate depends only on ``suncoil-rt`` (``src/suncoil/runtime``),
which is copied next to it with a pinned ``Cargo.lock``, so the output
directory is self-contained and builds the same way every time.

Code shape, per instruction (Anchor order: arguments, then accounts):

1. decode the Borsh arguments (exact length);
2. check each account in transaction order: signer and writable flags;
   program accounts are loaded (owner, exact size, discriminator) into a
   struct copy, and PDA accounts are re-derived from their seeds and stored
   bump; ``Init`` accounts must be system-owned;
3. reject the same program account passed twice when one copy is writable;
4. create keypair ``Init`` accounts (paid by the ``Payer``);
5. run the body on the copies (labelled block, so ``return`` still stores);
6. create PDA ``Init`` accounts: their address depends on the seed fields
   the body wrote (ADR 0003), and the canonical bump is stored;
7. write writable accounts back.

Names are prefixed by kind (``a_`` account view, ``d_`` account data,
``arg_`` argument, ``l_`` local), so Python names never clash with each
other or with Rust keywords.
"""

from __future__ import annotations

import hashlib
import keyword
import re
import shutil
import tomllib
from dataclasses import dataclass
from pathlib import Path

from . import ir
from .types import AddressType, BoolType, IntType, ValueType

RUNTIME_DIR = Path(__file__).resolve().parent.parent / "runtime"
RUNTIME_CRATE = "suncoil-rt"

RUST_KEYWORDS = frozenset("""
    as async await break const continue crate dyn else enum extern false fn for if impl in let loop
    match mod move mut pub ref return self Self static struct super trait true type unsafe use where
    while abstract become box do final gen macro override priv try typeof unsized virtual yield
""".split())
# Cannot be raw identifiers (`r#self` is invalid).
NOT_RAW = frozenset({"self", "Self", "super", "crate", "_"})
# Would shadow primitive types used in generated code.
PRIMITIVES = frozenset({
    "u8", "u16", "u32", "u64", "u128", "i8", "i16", "i32", "i64", "i128",
    "bool", "usize", "isize", "char", "str", "f32", "f64",
})
RESERVED_CRATES = frozenset({"core", "std", "alloc", "test", "proc_macro", "suncoil_rt", "pinocchio"})

PROFILE = """\
[profile.release]
overflow-checks = true
lto = "fat"
codegen-units = 1
opt-level = 3
"""


def discriminator(namespace: str, name: str) -> bytes:
    """Anchor discriminator: ``sha256("<namespace>:<name>")[:8]``."""
    return hashlib.sha256(f"{namespace}:{name}".encode()).digest()[:8]


def crate_name(program: str) -> str:
    """A Cargo package name for a program (also the ``.so`` file stem)."""
    name = re.sub(r"[^a-z0-9_]", "_", program.lower())
    if not name or not name[0].isalpha():
        name = "program_" + name
    if name in RESERVED_CRATES:
        name += "_program"
    return name


def ident(name: str) -> str:
    """A Rust identifier for a Python name used as a field or type name."""
    if name in NOT_RAW or name in PRIMITIVES:
        return name + "_"
    if name in RUST_KEYWORDS:
        return "r#" + name
    return name


def rust_type(t: ValueType) -> str:
    match t:
        case IntType():
            return t.name
        case BoolType():
            return "bool"
        case AddressType():
            return "Address"


def _bytes(b: bytes) -> str:
    return "[" + ", ".join(str(x) for x in b) + "]"


def _comment(text: str) -> str:
    return " ".join(text.split())


@dataclass
class GeneratedCrate:
    name: str
    files: dict[str, str]  # path relative to the crate root -> content


def generate(program: ir.Program, source: str | None = None, source_name: str | None = None) -> GeneratedCrate:
    """Generate the program crate (without the runtime, see ``write_crate``)."""
    name = crate_name(program.name)
    lib = _Generator(program, source.splitlines() if source else [], source_name or f"{program.name}.py").lib()
    cargo = (
        f'[package]\nname = "{name}"\nversion = "0.0.0"\nedition = "2021"\npublish = false\n\n'
        f'[lib]\ncrate-type = ["cdylib", "lib"]\n\n'
        f'[dependencies]\n{RUNTIME_CRATE} = {{ path = "{RUNTIME_CRATE}" }}\n\n'
        f"{PROFILE}\n[workspace]\n"
    )
    return GeneratedCrate(name, {"Cargo.toml": cargo, "src/lib.rs": lib})


def write_crate(crate: GeneratedCrate, out: Path) -> None:
    """Write the crate and a copy of the runtime into ``out``. Files are only
    rewritten when their content changes, so Cargo's incremental builds work."""
    files = dict(crate.files)
    rt_manifest = (RUNTIME_DIR / "Cargo.toml").read_text()
    # The runtime is a workspace of its own in the Suncoil source tree; inside
    # the program crate it is a member of the program's workspace.
    files[f"{RUNTIME_CRATE}/Cargo.toml"] = rt_manifest.replace("\n[workspace]\n", "\n")
    files[f"{RUNTIME_CRATE}/src/lib.rs"] = (RUNTIME_DIR / "src/lib.rs").read_text()
    for rel, content in files.items():
        _write_if_changed(out / rel, content)
    _install_lockfile(out / "Cargo.lock")


def _write_if_changed(path: Path, content: str) -> None:
    if path.exists() and path.read_text() == content:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


def _locked(lock_text: str) -> set[tuple[str, str]]:
    return {(p["name"], p["version"]) for p in tomllib.loads(lock_text).get("package", [])}


def _install_lockfile(path: Path) -> None:
    """Pin dependencies to the versions Suncoil ships with. Cargo adds the
    program's own package to the lockfile; that copy is kept as long as it
    still pins every dependency the shipped lockfile pins."""
    template = (RUNTIME_DIR / "Cargo.lock").read_text()
    if path.exists() and _locked(template) <= _locked(path.read_text()):
        return
    shutil.copyfile(RUNTIME_DIR / "Cargo.lock", path)


class _Generator:
    def __init__(self, program: ir.Program, source_lines: list[str], source_name: str) -> None:
        self.p = program
        self.src = source_lines
        self.source_name = source_name
        self.out: list[str] = []

    def emit(self, line: str = "", indent: int = 0) -> None:
        self.out.append("    " * indent + line if line else "")

    def source_line(self, span_line: int) -> str | None:
        if 1 <= span_line <= len(self.src):
            return _comment(self.src[span_line - 1])
        return None

    # ---- crate -------------------------------------------------------------

    def lib(self) -> str:
        p = self.p
        self.out = [
            f"//! Program `{p.name}`, generated by the Suncoil compiler from `{self.source_name}`.",
            "//! Do not edit: changes are overwritten on the next build.",
            "#![no_std]",
            "#![allow(unused_mut, unused_parens, unused_labels, unused_variables, unused_imports)]",
            "#![allow(non_camel_case_types, non_snake_case, clippy::all)]",
            "",
            "use suncoil_rt::{self as rt, AccountView, Address, Int as _, ProgramResult, SignedInt as _};",
            "",
            "rt::pinocchio::program_entrypoint!(process_instruction);",
            "rt::pinocchio::no_allocator!();",
            "rt::pinocchio::nostd_panic_handler!();",
        ]
        self.errors()
        self.accounts()
        self.dispatch()
        for ix in p.instructions:
            self.instruction(ix)
        return "\n".join(self.out) + "\n"

    def errors(self) -> None:
        if not self.p.errors:
            return
        self.emit()
        self.emit("// ---- User errors (`require`), Anchor custom error codes ----")
        self.emit()
        for e in self.p.errors:
            self.emit(f"// {e.code}: {e.message!r}")

    def accounts(self) -> None:
        self.emit()
        self.emit("// ---- Account types (Anchor layout: discriminator, then Borsh fields) ----")
        self.emit()
        self.emit("pub mod accounts {")
        self.emit("use suncoil_rt::{Address, ProgramError};", 1)
        for a in self.p.accounts:
            self.emit()
            self.emit(f"/// `{a.name}`: {a.size} bytes.", 1)
            self.emit("#[derive(Clone, Copy)]", 1)
            self.emit(f"pub struct {ident(a.name)} {{", 1)
            for f in a.fields:
                self.emit(f"pub {ident(f.name)}: {rust_type(f.type)}, // [{f.offset}..{f.offset + f.type.size}]", 2)
            self.emit("}", 1)
            self.emit()
            self.emit(f"impl {ident(a.name)} {{", 1)
            self.emit(f"/// `sha256(\"account:{a.name}\")[:8]`", 2)
            self.emit(f"pub const DISCRIMINATOR: [u8; 8] = {_bytes(discriminator('account', a.name))};", 2)
            self.emit(f"pub const SIZE: usize = {a.size};", 2)
            zero = ", ".join(f"{ident(f.name)}: {_zero(f.type)}" for f in a.fields)
            self.emit(f"pub const ZERO: Self = Self {{ {zero} }};", 2)
            self.emit()
            self.emit("#[inline(always)]", 2)
            self.emit("pub fn decode(d: &[u8]) -> Result<Self, ProgramError> {", 2)
            fields = ", ".join(f"{ident(f.name)}: suncoil_rt::get(d, {f.offset})?" for f in a.fields)
            self.emit(f"Ok(Self {{ {fields} }})", 3)
            self.emit("}", 2)
            self.emit()
            self.emit("#[inline(always)]", 2)
            self.emit("pub fn encode(&self, d: &mut [u8]) {", 2)
            self.emit("d[..8].copy_from_slice(&Self::DISCRIMINATOR);", 3)
            for f in a.fields:
                self.emit(f"suncoil_rt::put(d, {f.offset}, self.{ident(f.name)});", 3)
            self.emit("}", 2)
            if a.seeds is not None:
                self.seeds(a, a.seeds)
            self.emit("}", 1)
        self.emit("}")

    def seeds(self, a: ir.AccountDef, seeds: list[ir.Seed]) -> None:
        """``with_seeds`` passes the seeds (without the bump) to a closure, so
        the bytes of integer fields live on the stack only while it runs."""
        self.emit()
        self.emit(f"/// Calls `f` with the PDA seeds of this account (`{a.name}.seeds()`, without the bump).", 2)
        self.emit("#[inline(always)]", 2)
        self.emit(f"pub fn with_seeds<R>(&self, f: impl FnOnce(&[&[u8]; {len(seeds)}]) -> R) -> R {{", 2)
        parts: list[str] = []
        for i, sd in enumerate(seeds):
            match sd:
                case ir.SeedBytes():
                    parts.append(f'b"{_byte_string(sd.value)}".as_slice()')
                case ir.SeedField():
                    name = f"self.{ident(sd.field.name)}"
                    match sd.field.type:
                        case AddressType():
                            parts.append(f"{name}.as_ref()")
                        case IntType():
                            self.emit(f"let s{i} = {name}.to_le_bytes();", 3)
                            parts.append(f"&s{i}")
                        case BoolType():
                            self.emit(f"let s{i} = [{name} as u8];", 3)
                            parts.append(f"&s{i}")
        self.emit(f"f(&[{', '.join(parts)}])", 3)
        self.emit("}", 2)

    def dispatch(self) -> None:
        self.emit()
        self.emit("// ---- Dispatch (instruction data: `sha256(\"global:<name>\")[:8]`, then Borsh arguments) ----")
        self.emit()
        self.emit("pub fn process_instruction(program_id: &Address, accounts: &mut [AccountView], data: &[u8]) -> ProgramResult {")
        self.emit("let Some((disc, args)) = data.split_at_checked(8) else {", 1)
        self.emit("return Err(rt::err(rt::code::INSTRUCTION_FALLBACK_NOT_FOUND));", 2)
        self.emit("};", 1)
        self.emit("match disc {", 1)
        for ix in self.p.instructions:
            self.emit(f"{_bytes(discriminator('global', ix.name))} => ix_{ix.name}(program_id, accounts, args),", 2)
        self.emit("_ => Err(rt::err(rt::code::INSTRUCTION_FALLBACK_NOT_FOUND)),", 2)
        self.emit("}", 1)
        self.emit("}")

    # ---- instructions ------------------------------------------------------

    def instruction(self, ix: ir.Instruction) -> None:
        self.emit()
        sig = self.source_line(ix.span.line)
        self.emit(f"// ---- {sig or ix.name} ----")
        self.emit()
        self.emit("#[inline(never)]")
        self.emit(f"fn ix_{ix.name}(program_id: &Address, accounts: &mut [AccountView], data: &[u8]) -> ProgramResult {{")
        # 1. arguments
        self.emit("let mut args = rt::Args::new(data);", 1)
        for arg in ix.args:
            self.emit(f"let arg_{arg.name}: {rust_type(arg.type)} = args.read()?;", 1)
        self.emit("args.finish()?;", 1)
        # 2. accounts
        views = ", ".join(f"a_{a.name}" for a in ix.accounts)
        self.emit(f"let [{views}, ..] = accounts else {{", 1)
        self.emit("return Err(rt::err(rt::code::ACCOUNT_NOT_ENOUGH_KEYS));", 2)
        self.emit("};", 1)
        for a in ix.accounts:
            self.account_checks(a)
        # 3. duplicates
        data = [a for a in ix.accounts if a.account is not None]
        pairs = [(x, y) for i, x in enumerate(data) for y in data[i + 1:] if x.writable or y.writable]
        if pairs:
            self.emit("// The same account must not be passed twice when one of them is written.", 1)
            for x, y in pairs:
                self.emit(f"rt::check_distinct(a_{x.name}, a_{y.name})?;", 1)
        # 4. create keypair Init accounts
        payer = next((a for a in ix.accounts if a.payer), None)
        inits = [(a, a.account) for a in ix.accounts if a.init and a.account is not None]
        for a, acct in inits:
            if payer is not None and not acct.pda:
                t = f"accounts::{ident(acct.name)}"
                self.emit(f"rt::create_account(a_{payer.name}, a_{a.name}, {t}::SIZE, program_id)?;", 1)
        # 5. body
        self.emit("'body: {", 1)
        self.block(ix.body, 2)
        self.emit("}", 1)
        # 6. create PDA Init accounts at the address of the seeds the body wrote
        for a, acct in inits:
            if payer is not None and acct.pda:
                t = f"accounts::{ident(acct.name)}"
                self.emit(f"// {a.name}: created at the PDA of `{acct.name}.seeds()`", 1)
                self.emit(f"d_{a.name}.{ir.AccountDef.BUMP} = d_{a.name}.with_seeds(|s| "
                          f"rt::create_pda(a_{payer.name}, a_{a.name}, {t}::SIZE, program_id, s))?;", 1)
        # 7. store
        for a in ix.accounts:
            if a.writable and a.account is not None:
                self.emit(f"rt::store(a_{a.name}, |d| d_{a.name}.encode(d))?;", 1)
        self.emit("Ok(())", 1)
        self.emit("}")

    def account_checks(self, a: ir.AccountParam) -> None:
        if a.implicit and a.kind is ir.AccountKind.SYSTEM_PROGRAM:
            self.emit(f"// {a.name}: the System Program (implicit, used to create accounts)", 1)
            self.emit(f"rt::check_system_program(a_{a.name})?;", 1)
            return
        decl = self.source_param(a)
        self.emit(f"// {decl}", 1)
        if a.signer:
            self.emit(f"rt::check_signer(a_{a.name})?;", 1)
        if a.writable:
            self.emit(f"rt::check_writable(a_{a.name})?;", 1)
        if a.account is None:
            return
        t = f"accounts::{ident(a.account.name)}"
        if a.init:
            self.emit(f"rt::check_system_owned(a_{a.name})?;", 1)
            self.emit(f"let mut d_{a.name} = {t}::ZERO;", 1)
        else:
            self.emit(
                f"let mut d_{a.name} = rt::load(a_{a.name}, program_id, &{t}::DISCRIMINATOR, {t}::SIZE, {t}::decode)?;",
                1,
            )
            if a.account.pda:
                self.emit(f"d_{a.name}.with_seeds(|s| rt::check_pda(a_{a.name}, program_id, s, "
                          f"d_{a.name}.{ir.AccountDef.BUMP}))?;", 1)

    def source_param(self, a: ir.AccountParam) -> str:
        what = a.account.name if a.account else ("Payer" if a.payer else "Signer")
        if a.init:
            what = f"Init[{what}]"
        elif a.writable and a.account is not None:
            what = f"Mut[{what}]"
        return f"{a.name}: {what}"

    # ---- statements --------------------------------------------------------

    def block(self, stmts: list[ir.Stmt], ind: int) -> None:
        for s in stmts:
            self.stmt(s, ind)

    def stmt(self, s: ir.Stmt, ind: int) -> None:
        if not isinstance(s, ir.If):
            line = self.source_line(s.span.line)
            if line:
                self.emit(f"// {line}", ind)
        match s:
            case ir.Let():
                self.emit(f"let mut l_{s.name}: {rust_type(s.type)} = {self.bare(s.value)};", ind)
            case ir.AssignLocal():
                self.emit(f"l_{s.name} = {self.bare(s.value)};", ind)
            case ir.AssignField():
                self.emit(f"d_{s.account.name}.{ident(s.field.name)} = {self.bare(s.value)};", ind)
            case ir.Require():
                self.emit(f"rt::require({self.bare(s.cond)}, {s.error.code})?;", ind)
            case ir.Return():
                self.emit("break 'body;", ind)
            case ir.If():
                self.if_chain(s, ind)

    def if_chain(self, s: ir.If, ind: int, prefix: str = "") -> None:
        line = self.source_line(s.span.line)
        if line and not prefix:
            self.emit(f"// {line}", ind)
        self.emit(f"{prefix}if {self.bare(s.cond)} {{", ind)
        self.block(s.then, ind + 1)
        if len(s.else_) == 1 and isinstance(s.else_[0], ir.If):
            nested = s.else_[0]
            line = self.source_line(nested.span.line)
            if line:
                self.emit(f"// {line}", ind + 1)
            self.if_chain(nested, ind, prefix="} else ")
            return
        if s.else_:
            self.emit("} else {", ind)
            self.block(s.else_, ind + 1)
        self.emit("}", ind)

    # ---- expressions -------------------------------------------------------

    def expr(self, e: ir.Expr) -> str:
        match e:
            case ir.IntConst():
                return _int(e.value, e.type)
            case ir.BoolConst():
                return "true" if e.value else "false"
            case ir.Local():
                return f"l_{e.name}"
            case ir.Arg():
                return f"arg_{e.param.name}"
            case ir.FieldRef():
                return f"d_{e.account.name}.{ident(e.field.name)}"
            case ir.KeyRef():
                return f"*a_{e.account.name}.address()"
            case ir.BinOp():
                method = {
                    ir.BinOpKind.ADD: "py_add", ir.BinOpKind.SUB: "py_sub", ir.BinOpKind.MUL: "py_mul",
                    ir.BinOpKind.FLOORDIV: "py_floordiv", ir.BinOpKind.MOD: "py_mod",
                }[e.op]
                return f"{self.receiver(e.left)}.{method}({self.expr(e.right)})?"
            case ir.Neg():
                return f"{self.receiver(e.operand)}.py_neg()?"
            case ir.Compare():
                return f"({self.expr(e.left)} {e.op.value} {self.expr(e.right)})"
            case ir.BoolOp():
                op = " && " if e.op == "and" else " || "
                return "(" + op.join(self.expr(v) for v in e.values) + ")"
            case ir.Not():
                return f"!{self.atom(e.operand)}"
            case ir.Convert():
                return f"rt::convert::<_, {e.type.name}>({self.expr(e.operand)})?"
            case ir.IfExpr():
                return f"(if {self.expr(e.cond)} {{ {self.expr(e.then)} }} else {{ {self.expr(e.else_)} }})"

    def bare(self, e: ir.Expr) -> str:
        """``e`` in a position that needs no parentheses (statement level)."""
        text = self.expr(e)
        if text.startswith("(") and _balanced(text) and not text.startswith("(-"):
            return text[1:-1]
        return text

    def atom(self, e: ir.Expr) -> str:
        """``e`` as an operand that binds tighter than any operator."""
        text = self.expr(e)
        if re.fullmatch(r"[A-Za-z_][\w.#]*|\(.*\)", text) and _balanced(text):
            return text
        return f"({text})"

    def receiver(self, e: ir.Expr) -> str:
        """``e`` as the receiver of a method call."""
        if isinstance(e, ir.IntConst) and e.value >= 0:
            return _int(e.value, e.type)
        return self.atom(e)


def _balanced(text: str) -> bool:
    """True if ``text`` is one identifier path, or one parenthesised group
    (not ``(a) + (b)``)."""
    if not text.startswith("("):
        return True
    depth = 0
    for i, c in enumerate(text):
        depth += c == "("
        depth -= c == ")"
        if depth == 0 and i != len(text) - 1:
            return False
    return True


def _byte_string(b: bytes) -> str:
    """The inside of a Rust byte string literal."""
    return "".join(chr(c) if 0x20 <= c < 0x7F and chr(c) not in '"\\' else f"\\x{c:02x}" for c in b)


def _int(value: int, t: IntType) -> str:
    if t.signed and value == t.min:
        return f"{t.name}::MIN"
    if value < 0:
        return f"(-{-value}{t.name})"
    return f"{value}{t.name}"


def _zero(t: ValueType) -> str:
    match t:
        case IntType():
            return "0"
        case BoolType():
            return "false"
        case AddressType():
            return "Address::new_from_array([0; 32])"
