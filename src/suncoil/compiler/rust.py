"""Rust back end, part 1: typed IR → a Cargo crate on Pinocchio (ADR 0001).

The generated crate depends only on ``suncoil-rt`` (``src/suncoil/runtime``),
which is copied next to it with a pinned ``Cargo.lock``, so the output
directory is self-contained and builds the same way every time.

Code shape, per instruction (Anchor order: arguments, then accounts):

1. decode the Borsh arguments (exact length);
2. check each account in transaction order: signer and writable flags, and
   what its type promises; program accounts are loaded (owner, exact size,
   discriminator) into a copy on the heap, and PDA accounts are re-derived from their
   seeds and stored bump; ``Init`` accounts must be system-owned;
3. reject the same program account passed twice when one copy is writable;
4. create keypair ``Init`` accounts (paid by the ``Payer``);
5. run the body on the copies (labelled block, so ``return`` still stores);
6. create PDA ``Init`` accounts: their address depends on the seed fields
   the body wrote (ADR 0003), and the canonical bump is stored;
7. write writable accounts back, except closed ones;
8. return the instruction's value, if it has one.

Bodies are written by ``rustbody``.
"""

from __future__ import annotations

import hashlib
import shutil
import tomllib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from .. import base58
from . import ir
from .rustbody import (
    KIND_CHECKS, BodyWriter, ConstantWriter, Constants, SourceLines, data_type, function_name, if_given, is_given, list_name,
    load, pda_check, program_view, store, view,
)
from .rustnames import byte_array, byte_string, comment, crate_name, ident, rust_type, string
from .typed import has_order
from .types import AddressType, StructType, TupleType

RUNTIME_DIR = Path(__file__).resolve().parent.parent / "runtime"
RUNTIME_CRATE = "suncoil-rt"

PROFILE = """\
[profile.release]
overflow-checks = true
lto = "fat"
codegen-units = 1
opt-level = 3
"""


def discriminator(namespace: str, name: str) -> bytes:
    """Anchor discriminator: ``sha256("<namespace>:<name>")[:8]``."""
    return hashlib.sha256(f"{namespace}:{name}".encode()).digest()[:ir.DISCRIMINATOR_SIZE]


@dataclass
class GeneratedCrate:
    name: str
    files: dict[str, str]  # path relative to the crate root -> content


def generate(program: ir.Program) -> GeneratedCrate:
    """Generate the program crate (without the runtime, see ``write_crate``)."""
    name = crate_name(program.name)
    cargo = (
        f'[package]\nname = "{name}"\nversion = "0.0.0"\nedition = "2021"\npublish = false\n\n'
        f'[lib]\ncrate-type = ["cdylib", "lib"]\n\n'
        f'[dependencies]\n{RUNTIME_CRATE} = {{ path = "{RUNTIME_CRATE}" }}\n\n'
        f"{PROFILE}\n[workspace]\n"
    )
    files = {"Cargo.toml": cargo, "src/lib.rs": _Generator(program).lib()}
    files |= {f"src/native/{module}.rs": source for module, source in program.native.items()}
    return GeneratedCrate(name=name, files=files)


def write_crate(crate: GeneratedCrate, out: Path) -> None:
    """Write the crate and a copy of the runtime into ``out``. Files are only
    rewritten when their content changes, so Cargo's incremental builds work."""
    files = dict(crate.files)
    rt_manifest = (RUNTIME_DIR / "Cargo.toml").read_text(encoding="utf-8")
    # The runtime is a workspace of its own in the Suncoil source tree; inside
    # the program crate it is a member of the program's workspace.
    files[f"{RUNTIME_CRATE}/Cargo.toml"] = rt_manifest.replace("\n[workspace]\n", "\n")
    for source in sorted((RUNTIME_DIR / "src").glob("*.rs")):
        files[f"{RUNTIME_CRATE}/src/{source.name}"] = source.read_text(encoding="utf-8")
    for rel, content in files.items():
        _write_if_changed(path=out / rel, content=content)
    _install_lockfile(out / "Cargo.lock")


def _write_if_changed(path: Path, content: str) -> None:
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data=content, encoding="utf-8")


def _locked(lock_text: str) -> set[tuple[str, str]]:
    return {(p["name"], p["version"]) for p in tomllib.loads(lock_text).get("package", [])}


def _install_lockfile(path: Path) -> None:
    """Pin dependencies to the versions Suncoil ships with. Cargo adds the
    program's own package to the lockfile; that copy is kept as long as it
    still pins every dependency the shipped lockfile pins."""
    template = (RUNTIME_DIR / "Cargo.lock").read_text(encoding="utf-8")
    if path.exists() and _locked(template) <= _locked(path.read_text(encoding="utf-8")):
        return
    shutil.copyfile(src=RUNTIME_DIR / "Cargo.lock", dst=path)


class _Generator:
    def __init__(self, program: ir.Program) -> None:
        self.p = program
        self.source = SourceLines(program.sources)
        self.constants = Constants()
        self.out: list[str] = []

    def emit(self, line: str = "", indent: int = 0) -> None:
        self.out.append("    " * indent + line if line else "")

    # ---- crate -------------------------------------------------------------

    def lib(self) -> str:
        p = self.p
        files = ", ".join(f"`{file}`" for file in p.sources) or f"`{p.name}.py`"
        self.definitions()
        self.dispatch()
        for ix in p.instructions:
            self.instruction(ix)
        for a in p.accounts:
            for method in a.methods:
                self.function(method)
        for f in p.functions:
            if f.native is None:
                self.function(f)
        head = [
            f"//! Program `{p.name}`, generated by the Suncoil compiler from {files}.",
            "//! Do not edit: changes are overwritten on the next build.",
            "#![no_std]",
            "#![allow(unused, unused_parens, unreachable_code, irrefutable_let_patterns, non_camel_case_types, non_snake_case, clippy::all)]",
            "",
            "use suncoil_rt::{",
            "    self as rt, AccountView, Address, At as _, Bits as _, Int as _, ProgramResult, SignedInt as _, Value as _,",
            "};",
            "",
            "rt::pinocchio::program_entrypoint!(process_instruction);",
            "rt::pinocchio::no_allocator!();",
            "rt::pinocchio::nostd_panic_handler!();",
        ]
        for name, constant in self.p.constant_lists.items():
            # Written first, because it can use addresses.
            text = ConstantWriter(source=self.source, constants=self.constants, loaded=[],
                                  is_instruction=False).expr(constant)
            head += ["", "#[allow(non_upper_case_globals)]",
                     f"static {list_name(name)}: {rust_type(constant.type)} = {text};"]
        for value, name in self.constants.names.items():
            head += ["", f"/// `{base58.encode(value)}`",
                     f"const {name}: Address = Address::new_from_array({byte_array(value)});"]
        return "\n".join([*head, *self.out]) + "\n"

    def definitions(self) -> None:
        if self.p.errors:
            self.section("User errors (`require`), Anchor custom error codes")
            for e in self.p.errors:
                self.emit(f"// {e.code}: {e.message!r}")
        if self.p.native:
            self.section("The program's own Rust files")
            self.emit("pub mod native {")
            for module in self.p.native:
                self.emit(line=f"pub mod {module};", indent=1)
            self.emit("}")
        if self.p.accounts or self.p.structs or self.p.enums or self.p.tuples:
            self.types()
        if self.p.events:
            self.section("Events (Anchor layout: discriminator, then Borsh fields)")
            self.emit("pub mod events {")
            for event in self.p.events:
                value = byte_array(discriminator(namespace="event", name=event.name))
                self.emit(line=f"pub const {ident(event.name)}: [u8; 8] = {value};", indent=1)
            self.emit("}")

    def section(self, title: str) -> None:
        self.emit()
        self.emit(f"// ---- {title} ----")
        self.emit()

    def types(self) -> None:
        self.section("Types (Borsh; accounts have Anchor's discriminator in front)")
        self.emit("pub mod types {")
        self.emit(line="use suncoil_rt::{self as rt, Address};", indent=1)
        self.emit(line="use super::types;", indent=1)
        for enum in self.p.enums:
            self.emit()
            self.emit(line=f"rt::enumeration!({ident(enum.name)} {{", indent=1)
            for variant in enum.variants:
                self.emit(line=f"{ident(variant)} = {string(f'{enum.name}.{variant}')},", indent=2)
            self.emit(line="});", indent=1)
        for struct in self.p.structs:
            self.structure(struct=struct, doc=f"`{struct.name}`: at most {struct.size} bytes.")
        for values in self.p.tuples:
            self.structure(struct=values, doc=f"`{comment(str(values))}`, which a function returns.")
        for a in self.p.accounts:
            fields = StructType(name=a.name, fields=tuple((f.name, f.type) for f in a.fields))
            self.structure(struct=fields, doc=f"Account `{a.name}`: {a.size} bytes with the discriminator.")
            self.emit()
            self.emit(line=f"impl {ident(a.name)} {{", indent=1)
            self.emit(line=f"/// `sha256(\"account:{a.name}\")[:8]`", indent=2)
            value = byte_array(discriminator(namespace="account", name=a.name))
            self.emit(line=f"pub const DISCRIMINATOR: [u8; 8] = {value};", indent=2)
            if a.seeds is not None:
                self.seeds(a=a, seeds=a.seeds)
            self.emit(line="}", indent=1)
        self.emit("}")

    def structure(self, struct: StructType, doc: str) -> None:
        self.emit()
        self.emit(line="rt::structure!(", indent=1)
        self.emit(line=f"/// {doc}", indent=2)
        if isinstance(struct, TupleType) and has_order(struct):
            self.emit(line="#[derive(PartialOrd)]", indent=2)
        self.emit(line=f"{ident(struct.name)} {{", indent=2)
        for name, t in struct.fields:
            self.emit(line=f"{ident(name)}: {rust_type(t)},", indent=3)
        self.emit(line="}", indent=2)
        self.emit(line=");", indent=1)

    def seeds(self, a: ir.AccountDef, seeds: list[ir.Seed]) -> None:
        """``with_seeds`` passes the seeds (without the bump) to a closure, so
        the bytes of integer fields live on the stack only while it runs."""
        self.emit()
        self.emit(line=f"/// Calls `f` with the PDA seeds of this account (`{a.name}.seeds()`, without the bump).",
                  indent=2)
        self.emit(line="#[inline(always)]", indent=2)
        self.emit(line=f"pub fn with_seeds<R>(&self, f: impl FnOnce(&[&[u8]; {len(seeds)}]) -> R) -> R {{", indent=2)
        parts: list[str] = []
        for i, seed in enumerate(seeds):
            if isinstance(seed, ir.SeedBytes):
                parts.append(f"{byte_string(seed.value)}.as_slice()")
            elif isinstance(seed.field.type, AddressType):
                parts.append(f"self.{ident(seed.field.name)}.as_ref()")
            else:
                size = ir.seed_size(seed.field.type)
                self.emit(line=f"let seed_{i} = rt::Buffer::<{size}>::new().content(self.{ident(seed.field.name)});",
                          indent=3)
                parts.append(f"seed_{i}.as_slice()")
        self.emit(line=f"f(&[{', '.join(parts)}])", indent=3)
        self.emit(line="}", indent=2)

    def dispatch(self) -> None:
        self.section("Instructions (data: discriminator, then Borsh arguments)")
        self.emit("pub fn process_instruction(program_id: &Address, accounts: &mut [AccountView], data: &[u8]) "
                  "-> ProgramResult {")
        for ix in self.p.instructions:
            self.emit(line=f"if let Some(args) = data.strip_prefix(&{byte_array(ix.discriminator)}) {{", indent=1)
            self.emit(line=f"return ix_{ix.name}(program_id, accounts, args);", indent=2)
            self.emit(line="}", indent=1)
        self.emit(line='Err(rt::fail(rt::err(rt::code::INSTRUCTION_FALLBACK_NOT_FOUND), "unknown instruction"))',
                  indent=1)
        self.emit("}")

    # ---- functions ---------------------------------------------------------

    def function(self, f: ir.Function) -> None:
        params = ["program_id: &Address"]
        if f.self_ is not None:
            params += ["mut a_self: AccountView"] if f.uses_self_account else []
            params.append(f"d_self: &mut {data_type(f.self_)}")
        loaded: list[ir.AccountParam] = []
        for p in f.params:
            if isinstance(p, ir.DataParam):
                params.append(f"arg_{p.name}: {'&mut ' if p.is_changed else ''}{rust_type(p.type)}")
                continue
            params.append(f"mut a_{p.name}: AccountView")
            if p.account is not None:
                params.append(f"d_{p.name}: &mut {data_type(p)}")
                loaded.append(p)
        params += [f"{program_view(kind)}: AccountView" for kind in f.programs]
        self.emit()
        self.emit(f"// ---- {self.source.at(f.span) or f.name} ----")
        self.emit()
        result = f"Result<{rust_type(f.returns)}, rt::ProgramError>" if f.returns is not None else "ProgramResult"
        self.emit(f"fn {function_name(f)}({', '.join(params)}) -> {result} {{")
        self.out += BodyWriter(source=self.source, constants=self.constants, loaded=loaded,
                               is_instruction=False).body(stmts=f.body, indent=1)
        if f.returns is None:
            self.emit(line="Ok(())", indent=1)
        self.emit("}")

    # ---- instructions ------------------------------------------------------

    def instruction(self, ix: ir.Instruction) -> None:
        self.emit()
        self.emit(f"// ---- {self.source.at(ix.span) or ix.name} ----")
        self.emit()
        self.emit("#[inline(never)]")
        self.emit(f"fn ix_{ix.name}(program_id: &Address, accounts: &mut [AccountView], data: &[u8]) -> ProgramResult {{")
        self.arguments(ix)
        self.accounts(ix)
        if ix.rest is not None and ix.rest.account is not None:
            self.emit(line=f"let d_{ix.rest.name} = rt::hold::<types::{ident(ix.rest.account.name)}>()"
                           f".at({string(f'accounts `{ix.rest.name}`')})?;", indent=1)
        loaded = [a for a in ix.accounts if a.account is not None]
        payer = next((a for a in ix.accounts if a.payer), None)
        inits = [a for a in loaded if a.init]
        for a in inits:
            if payer is not None and a.account is not None and not a.account.pda:
                self.emit(line=if_given(
                    p=a, statement=f"rt::create_account(&a_{payer.name}, &a_{a.name}, 8 + {data_type(a)}::SIZE, "
                                   f"program_id){_at_account(a)};"), indent=1)
            else:
                self.emit(line=f"let prefunded_{a.name} = a_{a.name}.lamports();", indent=1)
        returned = f"let returned: {rust_type(ix.returns)} = " if ix.returns is not None else ""
        self.emit(line=f"{returned}'body: {{", indent=1)
        self.out += BodyWriter(source=self.source, constants=self.constants, loaded=loaded,
                               is_instruction=True).body(stmts=ix.body, indent=2)
        self.emit(line="};" if returned else "}", indent=1)
        if ix.settles and payer is not None:
            self.emit(line=f'rt::settle(&a_{payer.name}, accounts).at("creating accounts")?;', indent=1)
        for a in inits:
            if payer is not None and a.account is not None and a.account.pda:
                self.when_given(a=a, lines=self.create_pda(a=a, payer=payer))
        closed = {s.account.name for s in _statements(ix.body) if isinstance(s, ir.CloseAccount)}
        for a in loaded:
            if a.writable and a.name in closed:
                given = f"{is_given(a)} && " if a.optional else ""
                self.emit(line=f"if {given}a_{a.name}.data_len() != 0 {{ // not closed", indent=1)
                self.emit(line=f"{store(a)}?;", indent=2)
                self.emit(line="}", indent=1)
            elif a.writable:
                self.emit(line=if_given(p=a, statement=f"{store(a)}?;"), indent=1)
        if ix.returns is not None:
            self.emit(line=f"rt::return_value(rt::Buffer::<{ix.returns.size}>::new().value(returned).as_slice());",
                      indent=1)
        self.emit(line="Ok(())", indent=1)
        self.emit("}")

    def when_given(self, a: ir.AccountParam, lines: Sequence[str]) -> None:
        """Emits ``lines``, which must not run without an optional account."""
        depth = 2 if a.optional else 1
        if a.optional and lines:
            self.emit(line=f"if {is_given(a)} {{", indent=1)
        for line in lines:
            self.emit(line=line, indent=depth)
        if a.optional and lines:
            self.emit(line="}", indent=1)

    def create_pda(self, a: ir.AccountParam, payer: ir.AccountParam) -> list[str]:
        """After the body, when the seed fields are set."""
        assert a.account is not None
        comment = f"// {a.name}: created at the PDA of `{a.account.name}.seeds()`"
        create = (f"d_{a.name}.bump = d_{a.name}.with_seeds(|seeds| rt::create_pda(&a_{payer.name}, "
                  f"&a_{a.name}, prefunded_{a.name}, 8 + {data_type(a)}::SIZE, program_id, seeds)){_at_account(a)};")
        if not a.may_exist:
            return [comment, create]
        return [comment, f"if is_new_{a.name} {{", f"    {create}", "} else { // the body must not change the seeds",
                f"    {self.pda_check(a)}", "}"]

    def pda_check(self, a: ir.AccountParam) -> str:
        return f"{pda_check(a)}{_at_account(a)};"

    def arguments(self, ix: ir.Instruction) -> None:
        self.emit(line="let mut args = rt::Args::new(data);", indent=1)
        for arg in ix.args:
            place = string(f"argument `{arg.name}`")
            name = f"{'mut ' if arg.is_changed else ''}arg_{arg.name}"
            self.emit(line=f"let {name}: {rust_type(arg.type)} = args.read().at({place})?;", indent=1)
        self.emit(line=f"args.finish().at({string(f'arguments of `{ix.name}`')})?;", indent=1)

    def accounts(self, ix: ir.Instruction) -> None:
        """Take the accounts apart, and check each one."""
        rest = "rest @ .." if ix.rest is not None else ".."
        self.emit(line=f"let [{', '.join([*(view(a) for a in ix.accounts), rest])}] = accounts else {{", indent=1)
        names = ", ".join(a.name for a in ix.accounts)
        message = string(f"`{ix.name}` needs {len(ix.accounts)} accounts: {names}")
        self.emit(line=f"return Err(rt::fail(rt::err(rt::code::ACCOUNT_NOT_ENOUGH_KEYS), {message}));", indent=2)
        self.emit(line="};", indent=1)
        if ix.accounts:
            # Views are pointers: copies refer to the same account.
            views = [view(a) for a in ix.accounts]
            self.emit(line=f"let ({', '.join('mut ' + v for v in views)},) = ({', '.join('*' + v for v in views)},);",
                      indent=1)
        for a in ix.accounts:
            self.account_checks(a)
        for x, y in _must_differ(ix.accounts):
            place = string(f"accounts `{x.name}` and `{y.name}`")
            tests = " && ".join(is_given(a) for a in (x, y) if a.optional)
            check = f"rt::check_distinct(&{view(x)}, &{view(y)}).at({place})?;"
            self.emit(line=f"if {tests} {{ {check} }}" if tests else check, indent=1)

    def account_checks(self, a: ir.AccountParam) -> None:
        self.emit(line=f"// {source_param(a)}", indent=1)
        account = f"&{view(a)}"
        checks: list[str] = []
        if a.address is not None:
            checks.append(f"rt::check_address({account}, &{self.constants.address(a.address)})")
        if a.signer:
            checks.append(f"rt::check_signer({account})")
        if a.writable:
            checks.append(f"rt::check_writable({account})")
        if a.kind in KIND_CHECKS:
            checks.append(f"{KIND_CHECKS[a.kind]}({account})")
        if a.init and not a.may_exist:
            checks.append(f"rt::check_system_owned({account})")
        self.when_given(a=a, lines=[f"{check}{_at_account(a)};" for check in checks])
        if a.account is None:
            return
        new = f"rt::hold::<{data_type(a)}>()"
        if a.may_exist:
            self.emit(line=f"let is_new_{a.name} = rt::check_system_owned({account}).is_ok();", indent=1)
            is_empty = f"!{is_given(a)} || is_new_{a.name}" if a.optional else f"is_new_{a.name}"
            self.emit(line=f"let d_{a.name} = if {is_empty} {{ {new} }} else {{ {load(a)} }}{_at_account(a)};",
                      indent=1)
            self.emit(line=f"if {is_given(a)} && !is_new_{a.name} {{" if a.optional else f"if !is_new_{a.name} {{",
                      indent=1)
            self.emit(line=self.pda_check(a), indent=2)
            self.emit(line="}", indent=1)
            return
        loaded = f"if {is_given(a)} {{ {load(a)} }} else {{ {new} }}" if a.optional else load(a)
        self.emit(line=f"let d_{a.name} = {new if a.init else loaded}{_at_account(a)};", indent=1)
        if a.account.pda and not a.init:
            self.emit(line=if_given(p=a, statement=self.pda_check(a)), indent=1)


def source_param(a: ir.AccountParam) -> str:
    """The parameter as the program declares it."""
    names = {ir.AccountKind.SIGNER: "Signer", ir.AccountKind.WALLET: "Wallet", ir.AccountKind.TOKEN_ACCOUNT: "TokenAccount",
             ir.AccountKind.MINT: "Mint", ir.AccountKind.PROGRAM: "Program", ir.AccountKind.ANY: "AnyAccount",
             ir.AccountKind.TRANSACTION: "Transaction"}
    if a.implicit:
        return f"{a.name}: added by the compiler"
    what = a.account.name if a.account is not None else ("Payer" if a.payer else names[a.kind])
    if a.init:
        what = f"{'InitIfNeeded' if a.may_exist else 'Init'}[{what}]"
    elif a.writable and not a.payer:
        what = f"Mut[{what}]"
    return f"{a.name}: {what}{' | None' if a.optional else ''}"


def _at_account(a: ir.AccountParam) -> str:
    return f".at({string(f'account `{a.name}`')})?"


def _must_differ(accounts: list[ir.AccountParam]) -> Iterator[tuple[ir.AccountParam, ir.AccountParam]]:
    """Pairs that must not be one account: a program account is held as a
    copy, so a change made through one parameter would be invisible to the
    other, or lost."""
    for i, x in enumerate(accounts):
        for y in accounts[i + 1:]:
            if x.account is not None and y.account is not None:
                if x.writable or y.writable:
                    yield x, y
            elif (x.account is not None and _may_be(held=x, other=y) or y.account is not None
                  and _may_be(held=y, other=x)):
                yield x, y


def _may_be(held: ir.AccountParam, other: ir.AccountParam) -> bool:
    """True if ``other``, which is not declared as an account of the program,
    could be the program account ``held``, in a way that matters."""
    if other.kind is ir.AccountKind.ANY:
        return held.writable or other.writable
    if other.kind in (ir.AccountKind.SIGNER, ir.AccountKind.WALLET):
        # A new account with its own keypair signs, and still is a wallet:
        # a payer must not turn their own wallet into an account of the program.
        is_new_keypair = held.init and held.account is not None and not held.account.pda
        return is_new_keypair or (other.kind is ir.AccountKind.SIGNER and other.writable)
    return False


def _statements(body: list[ir.Stmt]) -> Iterator[ir.Stmt]:
    """Every statement, including nested ones."""
    for s in body:
        yield s
        match s:
            case ir.If():
                yield from _statements(s.then)
                yield from _statements(s.else_)
            case ir.While() | ir.ForRange() | ir.ForEach() | ir.ForAccounts():
                yield from _statements(s.body)
