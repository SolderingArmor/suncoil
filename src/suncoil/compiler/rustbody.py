"""Rust back end, part 2: statements and expressions of a body → Rust.

Shape of the generated code:

- Names are prefixed by kind (``a_`` account view, ``d_`` account data,
  ``arg_`` argument, ``l_`` local), so Python names never clash with each
  other, with Rust keywords or with the generator's own temporaries.
- Anything that can fail ends in ``.at("file.py:line")?``, which logs the
  Python line before the transaction aborts.
- Values are ``Copy``. Reading a place (a variable, field or item) copies it.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator, Sequence
from typing import Any

from . import ir
from .diagnostics import Span
from .rustnames import byte_string, comment, ident, integer, native_ident, rust_type, string
from .types import U8, AddressType, ArrayType, DictType, EnumType, IntType, ListType, SetType, TextType

_CHECKED = {
    ir.BinOpKind.ADD: "py_add", ir.BinOpKind.SUB: "py_sub", ir.BinOpKind.MUL: "py_mul",
    ir.BinOpKind.FLOORDIV: "py_floordiv", ir.BinOpKind.MOD: "py_mod",
    ir.BinOpKind.POW: "py_pow", ir.BinOpKind.SHL: "py_shl",
}
_KINDS = ir.AccountKind
KIND_CHECKS = {
    _KINDS.WALLET: "rt::check_system_owned", _KINDS.PROGRAM: "rt::check_executable",
    _KINDS.TOKEN_ACCOUNT: "rt::token::check_account", _KINDS.MINT: "rt::token::check_mint",
    _KINDS.SYSTEM_PROGRAM: "rt::check_system_program", _KINDS.TOKEN_PROGRAM: "rt::token::check_program",
    _KINDS.TOKEN_2022_PROGRAM: "rt::token::check_2022_program",
    _KINDS.ASSOCIATED_TOKEN_PROGRAM: "rt::token::check_associated_program",
}
"""The runtime function that checks what an account is."""
_INFO = {
    ir.Info.LAMPORTS: "{}.lamports()",
    ir.Info.SIZE: "({}.data_len() as u64)",
    ir.Info.OWNER: "{}.owner()",
    ir.Info.IS_SIGNER: "{}.is_signer()",
    ir.Info.IS_WRITABLE: "{}.is_writable()",
}

_SIMPLE = (ir.IntConst, ir.BoolConst, ir.Local, ir.Arg, ir.EnumConst)
"""Expressions without effects, failures or borrows."""


class SourceLines:
    """The program's Python source, for comments in the generated code."""

    def __init__(self, sources: dict[str, str]) -> None:
        self.lines = {file: text.splitlines() for file, text in sources.items()}

    def at(self, span: Span) -> str | None:
        lines = self.lines.get(span.file, [])
        return comment(lines[span.line - 1]) if 1 <= span.line <= len(lines) else None


class Constants:
    """Addresses used in the program, as named Rust constants."""

    def __init__(self) -> None:
        self.names: dict[bytes, str] = {}

    def address(self, value: bytes) -> str:
        return self.names.setdefault(value, f"ADDRESS_{len(self.names) + 1}")


class BodyWriter:
    """Writes the body of one instruction or function."""

    def __init__(
        self, source: SourceLines, constants: Constants, loaded: Sequence[ir.AccountParam], is_instruction: bool,
    ) -> None:
        self.source = source
        self.constants = constants
        self.loaded = loaded  # program accounts, whose data is held in `d_` variables
        self.is_instruction = is_instruction
        self.has_comments = True
        self.held: list[ir.AccountParam | None] = []  # for each loop around: an account that its round holds
        self.out: list[str] = []
        self.indent = 1

    def emit(self, line: str) -> None:
        self.out.append("    " * self.indent + line)

    def body(self, stmts: list[ir.Stmt], indent: int) -> list[str]:
        self.indent = indent
        self.block(stmts)
        return self.out

    # ---- statements --------------------------------------------------------

    def block(self, stmts: list[ir.Stmt]) -> None:
        for s in stmts:
            line = self.source.at(s.span) if self.has_comments else None
            if line:
                self.emit(f"// {line}")
            self.stmt(s)

    def nested(self, head: str, stmts: list[ir.Stmt], first: Sequence[str] = (),
               held: ir.AccountParam | None = None) -> None:
        """A block. ``held`` is an account whose data only this round holds."""
        is_loop = head.startswith(("for ", "while "))
        self.emit(head + " {")
        self.indent += 1
        for line in first:
            self.emit(line)
        if is_loop:
            self.held.append(held if held is not None and held.account is not None and held.writable else None)
        self.block(stmts)
        if is_loop:
            ends = bool(stmts) and isinstance(stmts[-1], (ir.Break, ir.Continue, ir.Return, ir.Raise))
            if not ends:
                self.store_held(self.held[-1:])
            self.held.pop()
        self.indent -= 1

    def store_held(self, accounts: Sequence[ir.AccountParam | None]) -> None:
        """Write back accounts of loops that are left here."""
        for account in accounts:
            if account is not None:
                self.emit(f"{store(account)}{at(account.span)};")

    def stmt(self, s: ir.Stmt) -> None:
        match s:
            case ir.Let() if s.is_declared:
                self.emit(f"l_{s.name} = {self.bare(s.value)};")
            case ir.Let():
                self.emit(f"let mut l_{s.name}: {rust_type(s.type)} = {self.bare(s.value)};")
            case ir.Assign():
                self.assign(s)
            case ir.CollectionChange():
                items = self.settled(s.items)
                given: list[str] = []
                for i, arg in enumerate(s.args):
                    if isinstance(arg.type, (DictType, SetType)) and isinstance(arg, _SIMPLE):
                        self.emit(f"let value_{i} = {self.bare(arg)};")  # it may be the one that changes
                        given.append(f"value_{i}")
                    else:
                        given.append(self.simple(e=arg, name=f"value_{i}"))
                self.emit(
                    f"{self.place(e=items, mutable=True)[0]}.{s.name}"
                    f"({by_reference(args=s.args, texts=given)}){at(s.span)};")
            case ir.Append():
                items = self.settled(s.items)
                value = self.simple(e=s.value, name="value")
                self.emit(f"{self.place(e=items, mutable=True)[0]}.append({value}){at(s.span)};")
            case ir.Insert():
                items = self.settled(s.items)
                index = self.simple(e=s.index, name="index")
                value = self.simple(e=s.value, name="value")
                self.emit(f"{self.place(e=items, mutable=True)[0]}.insert({index}, {value}){at(s.span)};")
            case ir.Extend():
                items = self.settled(s.items)
                if isinstance(s.value, ir.Local):  # it may be the list that grows: `items += items`
                    self.emit(f"let value = {self.bare(s.value)};")
                    value = "value"
                else:
                    value = self.simple(e=s.value, name="value")
                self.emit(f"{self.place(e=items, mutable=True)[0]}.extend({value}.as_slice()){at(s.span)};")
            case ir.Replace():
                self.replace(s)
            case ir.Clear():
                self.emit(f"{self.place(e=self.settled(s.items), mutable=True)[0]}.clear();")
            case ir.Sort(keys=ir.Local() as keys):
                items = self.settled(s.items)
                self.emit(f"rt::sort_by_keys({self.place(e=items, mutable=True)[0]}.as_mut_slice(), "
                          f"l_{keys.name}.as_mut_slice(), {_bool(s.is_descending)});")
            case ir.Sort():
                items = self.settled(s.items)
                self.emit(f"rt::sort({self.place(e=items, mutable=True)[0]}.as_mut_slice(), {_bool(s.is_descending)});")
            case ir.Reverse():
                self.emit(f"{self.place(e=self.settled(s.items), mutable=True)[0]}.as_mut_slice().reverse();")
            case ir.Raise():
                message = string(f"{place_name(s.span)}: {s.error.message}")
                self.emit(f"return Err(rt::fail(rt::err({s.error.code}), {message}));")
            case ir.Require():
                message = string(f"{place_name(s.span)}: {s.error.message}")
                self.emit(f"rt::require({self.bare(s.cond)}, {s.error.code}, {message})?;")
            case ir.If():
                for name, value_type in s.defines:
                    self.emit(f"let mut l_{name}: {rust_type(value_type)};")
                self.if_chain(s)
            case ir.While():
                is_endless = isinstance(s.cond, ir.BoolConst) and s.cond.value
                self.nested(head="loop" if is_endless else f"while {self.bare(s.cond)}", stmts=s.body)
                self.emit("}")
            case ir.ForRange():
                self.nested(head=f"for mut l_{s.name} in {self.range(s)}", stmts=s.body)
                self.emit("}")
            case ir.ForEach():
                self.for_each(s)
            case ir.ForAccounts():
                first = [f"let mut a_{s.account.name} = rest[index];",
                         *self.rest_checks(account=s.account, span=s.span)]
                if s.index is not None:
                    first.insert(0, f"let mut l_{s.index} = index as u64;")
                if s.account.account is not None:
                    self.emit(f"let d_{s.account.name} = &mut *d_{s.rest.name};")
                    first.append(f"{reload(s.account)}{at(s.span)};")
                    first += [pda_check(s.account) + f"{at(s.span)};"] if s.account.account.pda else []
                self.nested(head="for index in 0..rest.len()", stmts=s.body, first=first, held=s.account)
                self.emit("}")
            case ir.LetAccount():
                self.emit(f"let mut a_{s.account.name} = *rt::item(rest, {self.index(s.index)}){at(s.span)};")
                for line in self.rest_checks(account=s.account, span=s.span):
                    self.emit(line)
            case ir.Break():
                self.store_held(self.held[-1:])
                self.emit("break;")
            case ir.Continue():
                self.store_held(self.held[-1:])
                self.emit("continue;")
            case ir.Return():
                self.return_(s)
            case ir.ExprStmt():
                unused = "" if isinstance(s.value, (ir.Call, ir.Pop)) else "let _ = "
                self.emit(f"{unused}{self.bare(s.value)};")
            case ir.Emit():
                start = f"rt::Buffer::<{8 + sum(v.type.size for v in s.values)}>::new()"
                values = "".join(f".value({self.bare(v)})" for v in s.values)
                disc = f"events::{ident(s.event.name)}"
                self.emit(f"rt::emit({start}.value({disc}){values}.as_slice());")
            case ir.Print():
                parts = "".join(f".text({string(p)})" if isinstance(p, str) else f".show({self.bare(p)})"
                                for p in s.parts)
                self.emit(f"rt::Line::new(){parts}.print();")
            case _:
                self.action(s)

    def assign(self, s: ir.Assign) -> None:
        """Python evaluates the value, then the indexes in the target. For
        ``+=`` it is the other way round."""
        if s.augmented:
            assert isinstance(s.value, ir.BinOp)
            target = self.settled(s.target)
            value = self.bare(dataclasses.replace(s.value, left=target))
        elif has_indexes(s.target):
            value = self.simple(e=s.value, name="value")
            target = self.settled(s.target)
        else:
            value, target = self.bare(s.value), s.target
        if isinstance(target, ir.Index) and isinstance(target.base.type, DictType):
            self.emit(f"let value = {value};")  # this also adds a key, which the value may have removed
            items = self.place(e=target.base, mutable=True)[0]
            self.emit(f"{items}.put({self.bare(target.index)}, value){at(s.span)};")
            return
        text, is_ref = self.place(e=target, mutable=True)
        self.emit(f"{'*' if is_ref else ''}{text} = {value};")

    def if_chain(self, s: ir.If, prefix: str = "") -> None:
        self.nested(head=f"{prefix}if {self.bare(s.cond)}", stmts=s.then)
        only = s.else_[0] if len(s.else_) == 1 else None
        if isinstance(only, ir.If) and not only.defines:
            line = self.source.at(only.span) if self.has_comments else None
            if line:
                self.emit(f"    // {line}")
            self.if_chain(s=only, prefix="} else ")
            return
        if s.else_:
            self.nested(head="} else", stmts=s.else_)
        self.emit("}")

    def return_(self, s: ir.Return) -> None:
        value = self.bare(s.value) if s.value is not None else None
        if any(account is not None for account in self.held):
            if value is not None:
                self.emit(f"let result = {value};")
                value = "result"
            self.store_held(self.held)
        if self.is_instruction:
            # The instruction still has to store its accounts.
            value = f"({value})" if value is not None and value.startswith("{") else value
            self.emit(f"break 'body {value};" if value is not None else "break 'body;")
        else:
            self.emit(f"return Ok({value if value is not None else '()'});")

    def range(self, s: ir.ForRange) -> str:
        """What a ``for`` loop of Rust goes over."""
        start = self.atom(s.start)
        if s.stop is None:
            return f"(0..={start}).rev().step_by({-s.step})"
        if s.step < 0:
            return f"rt::count_down({self.bare(s.start)}, {self.bare(s.stop)}, {-s.step})"
        numbers = f"{start}..{self.atom(s.stop)}"
        if s.is_reversed:
            return f"({numbers}).rev()"
        return f"({numbers}).step_by({s.step})" if s.step > 1 else numbers

    def for_each(self, s: ir.ForEach) -> None:
        """Looks at the list anew in each round, so the body can change it."""
        if isinstance(s.items.type, TextType):
            self.for_characters(s)
            return
        if is_variable(ir.root(s.items)):
            lines: list[str] = []
            pinned = self.pinned(e=s.items, lines=lines,
                                 unchanged=(ir.IntConst, ir.Arg))  # the body can change a variable
            for line in lines:
                self.emit(line)
            if isinstance(pinned, ir.Unwrap):
                items = f"rt::some({postfix(self.place(pinned.value)[0])}.as_ref()){at(pinned.span)}"
            else:
                items = self.place(pinned)[0]
        else:
            self.emit(f"let items = {self.bare(s.items)};")
            items = "items"
        if isinstance(s.items.type, (DictType, SetType)):
            self.for_keys(s=s, items=items)
            return
        if s.is_reversed:
            self.each_reversed(s=s, items=items)
            return
        self.emit("let mut position = 0usize;")
        first = [f"let mut l_{s.name} = *item;"]
        first += [f"let mut l_{s.index} = position as u64;"] if s.index is not None else []
        first.append("position += 1;")
        self.nested(head=f"while let Some(item) = {items}.as_slice().get(position)", stmts=s.body, first=first)
        self.emit("}")

    def for_keys(self, s: ir.ForEach, items: str) -> None:
        """A loop over a dict or set. It fails if the body adds or removes
        keys, like in Python."""
        is_dict = isinstance(s.items.type, DictType)
        self.emit("let mut position = 0usize;")
        first = [f"let mut l_{s.name} = {'item.key' if is_dict else '*item'};"]
        first += [f"let mut l_{s.value_name} = item.value;"] if s.value_name is not None else []
        first += [f"let mut l_{s.index} = position as u64;"] if s.index is not None else []
        first.append("position += 1;")
        item = f"{items}.as_slice().get(position)"
        if s.can_change:
            self.emit(f"let length = {items}.as_slice().len();")
            self.emit("let mut last = None;")
            first.append(f"last = Some(l_{s.name});")
            item = f"{{ {items}.check_loop(position, length, last){at(s.span)}; {item} }}"
        self.nested(head=f"while let Some(item) = {item}", stmts=s.body, first=first)
        self.emit("}")

    def for_characters(self, s: ir.ForEach) -> None:
        """``for character in text``. Text never changes in Python, so this
        goes over a copy."""
        self.emit(f"let text = {self.bare(s.items)};")
        order = ".rev()" if s.is_reversed else ""
        first = [f"let mut l_{s.name} = rt::Text::character(character);"]
        head = f"for character in text.as_str().chars(){order}"
        if s.index is not None:
            head = f"for (position, character) in text.as_str().chars(){order}.enumerate()"
            first.append(f"let mut l_{s.index} = position as u64;")
        self.nested(head=head, stmts=s.body, first=first)
        self.emit("}")

    def each_reversed(self, s: ir.ForEach, items: str) -> None:
        """``for name in reversed(items)``. It ends early where the list has
        become shorter, like in Python."""
        self.emit(f"let mut position = {items}.as_slice().len();")
        first = ["position -= 1;", f"let mut l_{s.name} = *item;"]
        if s.index is not None:
            self.emit("let mut count = 0u64;")
            first += [f"let mut l_{s.index} = count;", "count += 1;"]
        self.nested(head=f"while let Some(item) = rt::before({items}.as_slice(), position)", stmts=s.body, first=first)
        self.emit("}")

    def settled(self, e: ir.Expr) -> ir.Expr:
        """``e``, a place, after evaluating its indexes into variables. They
        may change or read the list that is about to be borrowed."""
        lines: list[str] = []
        place = self.pinned(e=e, lines=lines)
        for line in lines:
            self.emit(line)
        return place

    def pinned(self, e: ir.Expr, lines: list[str], unchanged: tuple[type, ...] = _SIMPLE) -> ir.Expr:
        """``e`` with its indexes in variables, except ``unchanged`` kinds.
        ``lines`` receives the definitions, in Python's order."""
        match e:
            case ir.Index():
                base = self.pinned(e=e.base, lines=lines, unchanged=unchanged)
                index = e.index
                if not isinstance(index, unchanged):
                    name = f"{len(lines) + 1}"  # `l_1`: not a name a Python variable can have
                    lines.append(f"let l_{name} = {self.bare(index)};")
                    index = ir.Local(name=name, type=index.type, span=index.span)
                return dataclasses.replace(e, base=base, index=index)
            case ir.StructField():
                return dataclasses.replace(e, base=self.pinned(e=e.base, lines=lines, unchanged=unchanged))
            case ir.Unwrap():
                return dataclasses.replace(e, value=self.pinned(e=e.value, lines=lines, unchanged=unchanged))
        return e

    def rest_checks(self, account: ir.AccountParam, span: Span) -> list[str]:
        """An account from the list is writable if declared so, and is not one
        whose data this instruction holds, if either can change."""
        checks = [f"rt::check_signer(&a_{account.name}){at(span)};"] if account.signer else []
        checks += [f"rt::check_writable(&a_{account.name}){at(span)};"] if account.writable else []
        checks += [f"{KIND_CHECKS[account.kind]}(&a_{account.name}){at(span)};"] if account.kind in KIND_CHECKS else []
        checks += [if_given(p=p, statement=f"rt::check_distinct(&a_{account.name}, &a_{p.name}){at(span)};")
                   for p in self.loaded if p.writable or account.writable]
        return checks

    # ---- calls to programs, lamports, raw data ----

    def simple(self, e: ir.Expr, name: str) -> str:
        """``e``, evaluated into a variable first unless it is trivial."""
        if isinstance(e, _SIMPLE):
            return self.expr(e)
        self.emit(f"let {name} = {self.bare(e)};")
        return name

    def signed(self, authority: ir.Authority | None, span: Span, call: Callable[[str], str]) -> None:
        """Emit ``call(signers)``. ``call`` must not contain expressions that
        can fail, because it may run inside a closure."""
        match authority:
            case ir.PdaAuthority():
                account = authority.account
                self.emit(f"let seeds = {self.seed_array(authority.seeds)};")
                self.emit(f"let bump = rt::find_bump(&a_{account.name}, program_id, &seeds)"
                          f"{at(span=span, detail=f'account `{account.name}`')};")
                self.emit(f"rt::with_pda_signer(&seeds, bump, |signers| {call('signers')}){at(span)};")
            case ir.AccountParam() if authority.account is not None:
                data = f"d_{authority.name}"
                if authority.init:  # a PDA can sign before it exists, if its seed fields are set
                    detail = f"account `{authority.name}`, whose seed fields must be set before"
                    self.emit(f"let bump = {data}.with_seeds(|seeds| rt::find_bump(&a_{authority.name}, program_id, seeds))"
                              f"{at(span=span, detail=detail)};")
                    self.emit(f"{data}.with_seeds(|seeds| rt::with_pda_signer(seeds, bump, "
                              f"|signers| {call('signers')})){at(span)};")
                    return
                self.emit(f"{data}.with_seeds(|seeds| rt::with_pda_signer(seeds, {data}.bump, "
                          f"|signers| {call('signers')})){at(span)};")
            case _:
                self.emit(f"{call('&[]')}{at(span)};")

    def seed_array(self, seeds: list[ir.Expr]) -> str:
        """An array of byte slices; computed seeds go to variables first."""
        parts: list[str] = []
        for i, seed in enumerate(seeds):
            if isinstance(seed, ir.TextConst):
                parts.append(f"{byte_string(seed.value.encode())}.as_slice()")
            else:
                name = f"seed_{i}"
                self.emit(f"let {name} = {self.bare(seed)};" if isinstance(seed.type, AddressType)
                          else f"let {name} = {self.encoded([(seed, True)])};")
                parts.append(f"{name}.as_ref()" if isinstance(seed.type, AddressType) else f"{name}.as_slice()")
        return f"[{', '.join(parts)}]" if parts else "[[0u8; 0].as_slice(); 0]"

    def encoded(self, values: list[tuple[ir.Expr, bool]]) -> str:
        """A buffer with the values; ``raw`` ones without their length."""
        size = sum(v.type.size for v, _ in values)
        parts = "".join(f".{'content' if raw else 'value'}({self.bare(v)})" for v, raw in values)
        return f"rt::Buffer::<{size}>::new(){parts}"

    def action(self, s: ir.Stmt) -> None:
        match s:
            case ir.TransferLamports():
                amount = self.simple(e=s.amount, name="amount")
                source = s.source.account if isinstance(s.source, ir.PdaAuthority) else s.source
                assert isinstance(source, ir.AccountParam)
                if source.account is not None:
                    self.emit(f"rt::withdraw(&mut a_{source.name}, &mut a_{s.target.name}, {amount}){at(s.span)};")
                else:
                    self.signed(authority=s.source, span=s.span, call=lambda signers:
                                f"rt::transfer(&a_{source.name}, &a_{s.target.name}, {amount}, {signers})")
            case ir.CloseAccount():
                self.emit(f"rt::close(&mut a_{s.account.name}, &mut a_{s.target.name}){at(s.span)};")
            case ir.TokenCall():
                self.token_call(s)
            case ir.CreateTokenAccount():
                accounts = [view(a) for a in (s.payer, s.account, s.owner, s.mint)]
                accounts += [program_view(kind) for kind in (
                    ir.AccountKind.SYSTEM_PROGRAM, ir.AccountKind.TOKEN_PROGRAM, ir.AccountKind.TOKEN_2022_PROGRAM)]
                self.emit(f"rt::token::create_account({', '.join('&' + a for a in accounts)}){at(s.span)};")
            case ir.SetAuthority():
                new = self.simple(e=s.new_authority, name="new_authority")
                holder = s.authority.account if isinstance(s.authority, ir.PdaAuthority) else s.authority
                assert isinstance(holder, ir.AccountParam)
                self.signed(authority=s.authority, span=s.span, call=lambda signers:
                            f"rt::token::set_authority(&a_{s.mint.name}, &a_{holder.name}, rt::token::{s.kind}, "
                            f"{new}, {signers})")
            case ir.CreateMint():
                authority = self.simple(e=s.authority, name="authority")
                decimals = self.simple(e=s.decimals, name="decimals")
                mint = s.mint.account if isinstance(s.mint, ir.PdaAuthority) else s.mint
                assert isinstance(mint, ir.AccountParam)
                freeze = (self.simple(e=s.freeze_authority, name="freeze_authority") if s.freeze_authority is not None
                          else "None")
                function, texts, program = "create_mint", "", ir.AccountKind.TOKEN_PROGRAM
                if s.metadata is not None:
                    size = 8 + sum(v.type.size for v in s.metadata)
                    values = "".join(f".value({self.bare(v)})" for v in s.metadata)
                    self.emit(f"let metadata = rt::Buffer::<{size}>::new().value(rt::token::INITIALIZE_METADATA){values};")
                    function, texts = "create_mint_with_metadata", "metadata.as_slice(), "
                    program = ir.AccountKind.TOKEN_2022_PROGRAM
                self.signed(authority=s.mint, span=s.span, call=lambda signers:
                            f"rt::token::{function}(&a_{s.payer.name}, &a_{mint.name}, {authority}, {decimals}, {freeze}, "
                            f"{texts}&{program_view(program)}, {signers})")
            case ir.Invoke():
                self.invoke(s)
            case ir.WriteData():
                offset = self.simple(e=s.offset, name="offset")
                self.emit(f"rt::write(&mut a_{s.account.name}, {offset}, "
                          f"{self.encoded(s.data)}.as_slice()){at(s.span)};")
            case ir.CreateRawAccount():
                created = s.account.account if isinstance(s.account, ir.PdaAuthority) else s.account
                assert isinstance(created, ir.AccountParam)
                room = self.simple(e=s.size, name="size")
                self.signed(authority=s.account, span=s.span, call=lambda signers:
                            f"rt::create_raw(&a_{s.payer.name}, &a_{created.name}, {room}, program_id, {signers})")
            case ir.ResizeData():
                self.emit(f"rt::resize(&mut a_{s.account.name}, {self.bare(s.size)}){at(s.span)};")
            case _:
                raise AssertionError(f"no Rust for {type(s).__name__}")

    def token_call(self, s: ir.TokenCall) -> None:
        amount = self.simple(e=s.amount, name="amount") if s.amount is not None else None
        authority = s.authority.account if isinstance(s.authority, ir.PdaAuthority) else s.authority
        assert isinstance(authority, ir.AccountParam)
        function = s.name
        args = [*(f"&{view(a)}" for a in s.accounts), f"&a_{authority.name}"]
        if s.mint is not None:
            function = "transfer_checked"
            args.insert(1, f"&a_{s.mint.name}")
        if amount is not None:
            args.append(amount)
        self.signed(authority=s.authority, span=s.span,
                    call=lambda signers: f"rt::token::{function}({', '.join([*args, signers])})")

    def invoke(self, s: ir.Invoke) -> None:
        # The called program sees, and may change (by calling back), the
        # accounts of this program, whose data is held in `d_` variables.
        held = [(a, writable) for a, writable, _ in s.accounts if a.account is not None and a.writable]
        self.emit(f"let data = {self.encoded(s.data)};")
        for a, _ in held:
            self.emit(store(a) + f"{at(s.span)};")
        passes = ", ".join(f"rt::Pass::new(&a_{a.name}, {_bool(w)}, {_bool(sig)})" for a, w, sig in s.accounts)
        program = f"&a_{s.program.name}"
        if s.rest is not None:
            for a in self.loaded:
                if a.writable:
                    where = at(span=s.span, detail=f"account `{a.name}` in `{s.rest.name}`")
                    check = f"rt::check_not_in(&a_{a.name}, rest){where};"
                    self.emit(if_given(p=a, statement=check))
            signer = s.authority.account if isinstance(s.authority, ir.PdaAuthority) else s.authority
            authority = f"Some(&a_{signer.name})" if signer is not None else "None"
            self.signed(authority=s.authority, span=s.span, call=lambda signers:
                        f"rt::invoke_with_rest({program}, &[{passes}], rest, {authority}, data.as_slice(), {signers})")
        else:
            self.signed(authority=s.authority, span=s.span, call=lambda signers:
                        f"rt::invoke({program}, [{passes}], data.as_slice(), {signers})")
        for a, writable in held:
            if writable:
                self.emit(reload(a) + f"{at(s.span)};")
        for a in self.loaded if s.rest is not None else []:
            if not a.writable:  # it may be in the list, where the transaction may allow changes
                given = f"{is_given(a)} && " if a.optional else ""
                self.emit(f"if {given}a_{a.name}.is_writable() {{")
                self.emit(f"    {reload(a)}{at(s.span)};")
                self.emit("}")

    # ---- expressions -------------------------------------------------------

    def place(self, e: ir.Expr, mutable: bool = False) -> tuple[str, bool]:
        """(text, is it a reference): ``e`` without copying it. Fields and
        methods can follow the text directly."""
        match e:
            case ir.Local():
                return f"l_{e.name}", False
            case ir.Arg():
                return f"arg_{e.param.name}", e.param.is_changed and not self.is_instruction
            case ir.ConstantList():
                return list_name(e.name), False
            case ir.FieldRef():
                return f"d_{e.account.name}.{ident(e.field.name)}", False
            case ir.StructField():
                return f"{postfix(self.place(e=e.base, mutable=mutable)[0])}.{ident(e.name)}", False
            case ir.Index() if isinstance(e.base.type, DictType) and (mutable or is_place(e)):
                base = postfix(self.place(e=e.base, mutable=mutable)[0])
                return f"{base}.{'at_mut' if mutable else 'at'}(&{self.atom(e.index)}){at(e.span)}", True
            case ir.Index() if mutable:  # with settled indexes
                base = postfix(self.place(e=e.base, mutable=mutable)[0])
                return f"rt::item_mut({base}.as_mut_slice(), {self.index(e.index)}){at(e.span)}", True
            case ir.Index() if is_place(e):
                base = postfix(self.place(e.base)[0])
                return f"rt::item({base}.as_slice(), {self.index(e.index)}){at(e.span)}", True
            case ir.Index():
                return self.computed_item(e), False
            case ir.Unwrap() if mutable:
                return f"rt::some({postfix(self.place(e=e.value, mutable=mutable)[0])}.as_mut()){at(e.span)}", True
        return self.expr(e), False

    def computed_item(self, e: ir.Index) -> str:
        """A block that copies an item, where the list or an index is computed."""
        if is_variable(ir.root(e)) and has_effect(e):
            lines: list[str] = []
            pinned = self.pinned(e=e, lines=lines)  # evaluate the indexes before borrowing the list
            return f"{{ {' '.join(lines)} let item = {self.expr(pinned)}; item }}"
        if isinstance(e.base.type, DictType):
            return (f"{{ let items = {self.bare(e.base)}; let key = {self.bare(e.index)}; "
                    f"let item = *items.at(&key){at(e.span)}; item }}")
        return (f"{{ let items = {self.bare(e.base)}; "
                f"let item = *rt::item(items.as_slice(), {self.index(e.index)}){at(e.span)}; item }}")

    def index(self, e: ir.Expr) -> str:
        """An index; a negative constant counts from the end."""
        if isinstance(e, ir.IntConst) and e.value < 0:
            return f"rt::FromEnd({-e.value})"
        return self.bare(e)

    def replace(self, s: ir.Replace) -> None:
        """Python computes the values, the list and then the bounds."""
        if s.value is not None:
            self.emit(f"let value = {self.bare(s.value)};")
        items = self.settled(s.items)
        value = "value.as_slice()" if s.value is not None else "&[]"
        if isinstance(s.items.type, ArrayType):
            assert isinstance(s.start, ir.IntConst) and isinstance(s.stop, ir.IntConst)
            self.emit(
                f"{self.place(e=items, mutable=True)[0]}[{s.start.value}..{s.stop.value}].copy_from_slice({value});")
            return
        self.emit(f"let start = {self.bound(s.start)};")
        self.emit(f"let stop = {self.bound(s.stop)};")
        self.emit(f"{self.place(e=items, mutable=True)[0]}.replace(start, stop, {value}){at(s.span)};")

    def bound(self, e: ir.Expr | None) -> str:
        """A bound of a slice that may count from the end."""
        if e is None:
            return "None"
        return f"Some({e.value})" if isinstance(e, ir.IntConst) and -2**63 <= e.value < 2**63 else f"Some(rt::bound({self.bare(e)}))"

    def text_slice(self, e: ir.Slice) -> str:
        lines: list[str] = []
        if has_effect(e.value) or any(b is not None and has_effect(b) for b in (e.start, e.stop)):
            lines, text = [f"let text = {self.bare(e.value)};"], "text"
        else:
            text = postfix(self.place(e.value)[0])
        lines += [f"let start = {self.bound(e.start)};", f"let stop = {self.bound(e.stop)};"]
        size = e.type.max if isinstance(e.type, TextType) else 0
        return f"{{ {' '.join(lines)} rt::slice_text::<{size}>({text}.as_str(), start, stop, {e.step}){at(e.span)} }}"

    def slice(self, e: ir.Slice) -> str:
        if isinstance(e.type, TextType):
            return self.text_slice(e)
        item = rust_type(e.type.item)
        if isinstance(e.type, ArrayType):
            items = f"{postfix(self.place(e.value)[0])}.as_slice()"
            assert isinstance(e.start, ir.IntConst)
            if e.step != 1:
                return f"rt::slice_exactly_by::<{item}, {e.type.count}>({items}, {e.start.value}, {e.step})"
            return f"rt::slice_exactly::<{item}, {e.type.count}>({items}, {self.bare(e.start)})"
        # Python's order is: list, start, stop. A stored list is borrowed at the
        # end, because the bounds may read or change its account.
        lines: list[str] = []
        if is_variable(ir.root(e.value)):
            items = postfix(self.place(self.pinned(e=e.value, lines=lines))[0])
        else:
            lines.append(f"let items = {self.bare(e.value)};")
            items = "items"
        if not e.is_plain or e.start is None:
            lines += [f"let start = {self.bound(e.start)};", f"let stop = {self.bound(e.stop)};"]
            return f"{{ {' '.join(lines)} rt::slice_by::<{item}, {e.type.max}>({items}.as_slice(), start, stop, {e.step}) }}"
        lines.append(f"let start = {self.bare(e.start)};")
        lines.append(f"let stop = {self.bare(e.stop) if e.stop is not None else 'u64::MAX'};")
        return f"{{ {' '.join(lines)} rt::slice::<{item}, {e.type.max}>({items}.as_slice(), start, stop) }}"

    def compute(self, e: ir.Compute) -> str:
        """A block with the statements, that ends in the result."""
        writer = BodyWriter(source=self.source, constants=self.constants, loaded=self.loaded,
                            is_instruction=self.is_instruction)
        writer.has_comments = False  # they are all on the same line
        writer.indent = self.indent + 1
        writer.block(e.stmts)
        writer.emit(writer.bare(e.result))
        return "\n".join(["{", *writer.out, "    " * self.indent + "}"])

    def view_call(self, e: ir.ViewCall) -> str:
        """Borrows its arguments, unless one of them may change another."""
        generics = f"::<{e.generics}>" if e.generics else ""
        end = at(e.span) if e.can_fail else ""
        view = ".as_str()" if e.is_text else ".as_slice()"
        if len(e.args) + len(e.numbers) > 1 and any(has_effect(a) for a in [*e.args, *e.numbers]):
            lets = " ".join(f"let value_{i} = {self.bare(a)};" for i, a in enumerate([*e.args, *e.numbers]))
            values = [f"value_{i}{view}" for i in range(len(e.args))]
            values += [f"rt::bound(value_{len(e.args) + i})" for i in range(len(e.numbers))]
            return f"{{ {lets} rt::{e.name}{generics}({', '.join(values)}){end} }}"
        args = [string(a.value) if e.is_text and isinstance(a, ir.TextConst) else f"{postfix(self.place(a)[0])}{view}"
                for a in e.args]
        args += [str(n.value) if isinstance(n, ir.IntConst) and -2**63 <= n.value < 2**63 else f"rt::bound({self.bare(n)})"
                 for n in e.numbers]
        return f"rt::{e.name}{generics}({', '.join(args)}){end}"

    def join(self, e: ir.Join) -> str:
        """Python computes the separator first."""
        return (f"{{ let separator = {self.bare(e.separator)}; let parts = {self.bare(e.parts)}; "
                f"rt::join::<{e.type.max}, _>(separator.as_str(), parts.as_slice()){at(e.span)} }}")

    def padded(self, e: ir.Padded) -> str:
        value = self.bare(e.value)
        if isinstance(e.value.type, TextType):
            value = f"{postfix(self.place(e.value)[0])}.as_str()"
        return f"rt::{e.name}::<{e.type.max}>({value}, {e.options}){at(e.span)}"

    def pop(self, e: ir.Pop) -> str:
        lines: list[str] = []
        items = postfix(self.place(e=self.pinned(e=e.items, lines=lines), mutable=True)[0])
        is_dict = isinstance(e.items.type, (DictType, SetType))
        if is_dict and e.index is not None:
            lines.append(f"let key = {self.bare(e.index)};")
            return f"{{ {' '.join(lines)} {items}.remove(&key){at(e.span)} }}"
        index = self.index(e.index) if e.index is not None else ""
        if e.index is not None and not isinstance(e.index, _SIMPLE):  # it may read the list
            lines.append(f"let index = {index};")
            index = "index"
        text = f"{items}.pop(){at(e.span)}" if e.index is None else f"{items}.pop_at({index}){at(e.span)}"
        return f"{{ {' '.join([*lines, text])} }}" if lines else text

    def collection_new(self, e: ir.CollectionNew) -> str:
        zero = f"<{rust_type(e.type)} as rt::Value>::ZERO"
        if not e.keys:
            return zero
        steps: list[str] = []
        if isinstance(e.type, SetType):
            steps = [f"let key = {self.bare(key)}; set.add(key){at(key.span)};" for key in e.keys]
            return f"{{ let mut set = {zero}; {' '.join(steps)} set }}"
        for key, value in zip(e.keys, e.values):
            steps.append(f"let key = {self.bare(key)}; let value = {self.bare(value)}; dict.put(key, value){at(key.span)};")
        return f"{{ let mut dict = {zero}; {' '.join(steps)} dict }}"

    def expr(self, e: ir.Expr) -> str:
        """The value of ``e``. Compound expressions are parenthesised."""
        match e:
            case ir.IntConst():
                return integer(value=e.value, t=e.type)
            case ir.BoolConst():
                return "true" if e.value else "false"
            case ir.AddressConst():
                return self.constants.address(e.value)
            case ir.EnumConst():
                return f"{rust_type(e.type)}::{ident(e.variant)}"
            case ir.TextConst():
                return f"rt::Text::<{e.type.max}>::of({string(e.value)})"
            case ir.Format(parts=[part]) if not isinstance(part, str) and isinstance(part.type, TextType):
                return f"rt::fitted::<{e.type.max}>({postfix(self.place(part)[0])}.as_str()){at(e.span)}"
            case ir.Format():
                parts = "".join(f".text({string(p)})" if isinstance(p, str) else f".show({self.bare(p)})" for p in e.parts)
                return f"rt::Line::new(){parts}.to_text::<{e.type.max}>(){at(e.span)}"
            case ir.BytesConst():
                if isinstance(e.type, ListType):
                    return f"rt::List::<u8, {e.type.max}>::of({byte_string(e.value)})"
                return f"*{byte_string(e.value)}"
            case ir.NoneConst():
                return "None"
            case ir.Local() | ir.Arg() | ir.FieldRef() | ir.StructField() | ir.Index() | ir.ConstantList():
                text, is_ref = self.place(e)
                return f"*{text}" if is_ref else text
            case ir.StructNew():
                fields = ", ".join(f"{ident(n)}: {self.bare(v)}" for (n, _), v in zip(e.type.fields, e.values))
                return f"({rust_type(e.type)} {{ {fields} }})"
            case ir.ListNew():
                items = ", ".join(self.bare(i) for i in e.items)
                if isinstance(e.type, ListType):
                    return f"rt::List::<{rust_type(e.type.item)}, {e.type.max}>::of(&[{items}])"
                return f"[{items}]"
            case ir.Slice():
                return self.slice(e)
            case ir.FromBytes():
                data = postfix(self.place(e.data)[0])
                return f"rt::from_bytes::<{e.type.name}>({data}.as_slice(), {_bool(e.is_big)}){at(e.span)}"
            case ir.Copied():
                return self.expr(e.value)
            case ir.Compute():
                return self.compute(e)
            case ir.Zero():
                return f"<{rust_type(e.type)} as rt::Value>::ZERO"
            case ir.NotEmpty():
                return f"rt::not_empty({self.bare(e.value)}){at(e.span)}"
            case ir.Join():
                return self.join(e)
            case ir.Padded():
                return self.padded(e)
            case ir.ViewCall():
                return self.view_call(e)
            case ir.EnumNumber():
                enum = e.value.type
                assert isinstance(enum, EnumType)
                if not enum.numbers:
                    return f"({self.atom(e.value)} as u8)"
                values = ", ".join(f"{rust_type(enum)}::{ident(v)} => {integer(value=n, t=e.type)}"
                                   for v, n in zip(enum.variants, enum.values))
                return f"(match {self.bare(e.value)} {{ {values} }})"
            case ir.EnumOfNumber():
                number = self.bare(e.number)
                if e.type.numbers:
                    assert isinstance(e.number.type, IntType)
                    known = [(n, i) for i, n in enumerate(e.type.values) if e.number.type.fits(n)]
                    indexes = "".join(f"{n} => {i}, " for n, i in known)
                    number = f"match {number} {{ {indexes}_ => u8::MAX }}"  # which is never a variant
                elif e.number.type != U8:
                    number = f"rt::convert::<_, u8>({number}){at(e.span)}"
                return f"rt::variant::<{rust_type(e.type)}>({number}){at(e.span)}"
            case ir.NumberBytes():
                return f"rt::to_bytes::<{e.type.count}>({self.atom(e.number)}.into(), {_bool(e.is_big)}){at(e.span)}"
            case ir.Some():
                return f"Some({self.bare(e.value)})"
            case ir.Unwrap(value=ir.NoneConst()):
                return f"rt::some(None::<{rust_type(e.type)}>){at(e.span)}"
            case ir.Unwrap():
                return f"rt::some({self.bare(e.value)}){at(e.span)}"
            case ir.IsNone(value=ir.NoneConst()):
                return "true"
            case ir.IsNone():
                return f"{postfix(self.place(e.value)[0])}.is_none()"
            case ir.Length():
                return f"({postfix(self.place(e.value)[0])}.as_slice().len() as u64)"
            case ir.CollectionNew():
                return self.collection_new(e)
            case ir.CollectionCall():
                lets = [f"let value_{i} = {self.bare(arg)};" for i, arg in enumerate(e.args) if not isinstance(arg, _SIMPLE)]
                given = [self.bare(arg) if isinstance(arg, _SIMPLE) else f"value_{i}" for i, arg in enumerate(e.args)]
                items = postfix(self.place(e.items)[0])
                text = f"{items}.{e.name}({by_reference(args=e.args, texts=given)}){at(e.span) if e.can_fail else ''}"
                return f"{{ {' '.join([*lets, text])} }}" if lets else text
            case ir.Contains():
                item = self.bare(e.item)
                items = postfix(self.place(e.items)[0])
                if isinstance(e.items.type, (DictType, SetType)):
                    if has_effect(e.item) or has_effect(e.items):
                        return f"{{ let key = {item}; {items}.has(&key) }}"
                    return f"{items}.has(&{self.atom(e.item)})"
                if has_effect(e.item) or has_effect(e.items):
                    return f"{{ let item = {item}; {items}.as_slice().contains(&item) }}"
                return f"{items}.as_slice().contains(&{self.atom(e.item)})"
            case ir.Pop():
                return self.pop(e)
            case ir.Position():
                item = self.bare(e.item)
                items = postfix(self.place(e.items)[0])
                return f"{{ let item = {item}; rt::position({items}.as_slice(), &item){at(e.span)} }}"
            case ir.Count():
                item = self.bare(e.item)
                items = postfix(self.place(e.items)[0])
                return f"{{ let item = {item}; rt::count({items}.as_slice(), &item) }}"
            case ir.IsGiven():
                return is_given(e.account)
            case ir.KeyRef():
                return f"*a_{e.account.name}.address()"
            case ir.AccountInfo():
                return _INFO[e.info].format(f"a_{e.account.name}")
            case ir.TokenField():
                prefix = "mint" if e.account.kind is ir.AccountKind.MINT else "account"
                return f"rt::token::{prefix}_{e.name}(&a_{e.account.name}){at(e.span)}"
            case ir.ReadData():
                return f"rt::read::<{rust_type(e.type)}>(&a_{e.account.name}, {self.bare(e.offset)}){at(e.span)}"
            case ir.TransactionInfo():
                generic = f"::<{rust_type(e.type)}>" if e.name == "read" else ""
                args = ", ".join([f"&a_{e.account.name}", *(self.bare(a) for a in e.args)])
                return f"rt::transaction::{e.name}{generic}({args}){at(e.span)}"
            case ir.InstructionCalls():
                pairs = ", ".join(f"({p}, {self.bare(a)})" for p, a in zip(e.positions, e.addresses))
                return (f"rt::transaction::calls(&a_{e.account.name}, {self.bare(e.index)}, program_id, "
                        f"{byte_string(e.discriminator)}, &[{pairs}]){at(e.span)}")
            case ir.InstructionVerifies():
                message = self.encoded([(v, True) for v in e.message])
                return (f"rt::transaction::verifies(&a_{e.account.name}, {self.bare(e.index)}, "
                        f"&{self.atom(e.signer)}, {message}.as_slice()){at(e.span)}")
            case ir.ReturnedValue():
                return (f"rt::returned_value::<{rust_type(e.type)}, {e.type.size}>"
                        f"(a_{e.program.name}.address()){at(e.span)}")
            case ir.RuntimeCall():
                return self.runtime_call(e)
            case ir.Hash():
                return f"rt::{e.name}({self.encoded([(v, True) for v in e.values])}.as_slice())"
            case ir.FindAddress():
                return self.find_address(e)
            case ir.Call():
                return self.call(e)
            case ir.IntCall():
                first, *others = e.args
                if e.name == "abs":
                    return f"rt::abs({self.bare(first)}){at(e.span)}"
                if e.name == "isqrt":
                    return f"{self.atom(first)}.isqrt()"
                if e.name in ("mul_div", "mul_div_up"):
                    factors = ", ".join(self.bare(a) for a in e.args[:2])
                    return f"rt::{e.name}({factors}, {self.divisor(e.args[2])}){at(e.span)}"
                return f"{self.atom(first)}.{e.name}({self.bare(others[0])})"
            case ir.BinOp():
                if e.op in _CHECKED:
                    is_division = e.op in (ir.BinOpKind.FLOORDIV, ir.BinOpKind.MOD)
                    right = self.divisor(e.right) if is_division else self.bare(e.right)
                    return f"{self.atom(e.left)}.{_CHECKED[e.op]}({right}){at(e.span)}"
                if e.op is ir.BinOpKind.SHR:
                    return f"{self.atom(e.left)}.py_shr({self.bare(e.right)})"
                return f"({self.operand(self.expr(e.left))} {e.op.value} {self.operand(self.expr(e.right))})"
            case ir.Neg():
                return f"{self.atom(e.operand)}.py_neg(){at(e.span)}"
            case ir.Invert():
                return f"!{self.atom(e.operand)}"
            case ir.Compare():
                left = self.expr(e.left)
                if has_effect(e.right) and is_place(e.left):
                    left = f"{{ let left = {left}; left }}"  # copied before the right side changes it
                return f"({self.operand(left)} {e.op.value} {self.operand(self.expr(e.right))})"
            case ir.BoolOp():
                op = " && " if e.op == "and" else " || "
                return "(" + op.join(self.operand(self.expr(v)) for v in e.values) + ")"
            case ir.Not():
                return f"!{self.atom(e.operand)}"
            case ir.Convert():
                return f"rt::convert::<_, {e.type.name}>({self.bare(e.operand)}){at(e.span)}"
            case ir.IfExpr():
                return f"(if {self.bare(e.cond)} {{ {self.bare(e.then)} }} else {{ {self.bare(e.else_)} }})"

    def divisor(self, e: ir.Expr) -> str:
        """A number to divide by. ``rt::divisor`` keeps the division behind
        the check for zero; a constant needs none."""
        return self.bare(e) if isinstance(e, ir.IntConst) else f"rt::divisor({self.bare(e)})"

    def runtime_call(self, e: ir.RuntimeCall) -> str:
        if e.name == "program_id":
            return "*program_id"
        if e.name == "rest_length":
            return "(rest.len() as u64)"
        return f"rt::{e.name}({', '.join(self.bare(a) for a in e.args)}){at(e.span)}"

    def find_address(self, e: ir.FindAddress) -> str:
        """The seeds need variables, so this is a block expression."""
        writer = BodyWriter(source=self.source, constants=self.constants, loaded=self.loaded,
                            is_instruction=self.is_instruction)
        writer.indent = 0
        seeds = writer.seed_array(e.seeds)
        program = f"&{writer.bare(e.program)}" if e.program is not None else "program_id"
        return f"{{ {' '.join([*writer.out, f'rt::find_address({program}, &{seeds}){at(e.span)}'])} }}"

    def call(self, e: ir.Call) -> str:
        """A call to a function or method of the program."""
        f = e.function
        values = [a for a in e.args if not isinstance(a, ir.AccountParam)]
        if f.native is not None:
            return f"native::{f.native}::{native_ident(f.name)}({', '.join(self.bare(v) for v in values)}){at(e.span)}"
        # Evaluate computed arguments before borrowing account data.
        lets: list[str] = []
        changed: dict[int, ir.Expr] = {}
        args = ["program_id"]
        if e.receiver is not None:
            args += [f"a_{e.receiver.name}"] if f.uses_self_account else []
            args.append(f"&mut *d_{e.receiver.name}")
        for i, a in enumerate(e.args):
            if isinstance(a, ir.AccountParam):
                args.append(f"a_{a.name}")
                if a.account is not None and isinstance(p := f.params[i], ir.AccountParam) and p.account is not None:
                    args.append(f"&mut *d_{a.name}")
            elif isinstance(p := f.params[i], ir.DataParam) and p.is_changed:
                changed[len(args)] = self.changed_place(e=a, number=i, lets=lets)
                args.append("")
            elif isinstance(a, _SIMPLE):
                args.append(self.expr(a))
            else:
                lets.append(f"let value_{i} = {self.bare(a)}; ")
                args.append(f"value_{i}")
        accounts = [root.account.name for place in changed.values() if isinstance(root := ir.root(place), ir.FieldRef)]
        for name in sorted({name for name in accounts if accounts.count(name) > 1}):
            lets.append(f"let d_{name} = &mut *d_{name}; ")  # so that two of its fields can be borrowed
        for position, place in changed.items():
            text, is_ref = self.place(e=place, mutable=True)
            is_variable_ref = is_ref and isinstance(place, ir.Arg)
            args[position] = f"&mut *{text}" if is_variable_ref else text if is_ref else f"&mut {text}"
        args += [program_view(kind) for kind in f.programs]
        text = f"{function_name(f)}({', '.join(args)})?"
        return f"{{ {''.join(lets)}{text} }}" if lets else text

    def changed_place(self, e: ir.Expr, number: int, lets: list[str]) -> ir.Expr:
        """What a function changes: a place whose indexes are evaluated, or
        a new value in a variable."""
        if is_variable(ir.root(e)):
            return self.pinned(e=e, lines=lets)
        name = f"value_{number}"
        lets.append(f"let mut l_{name} = {self.bare(e)}; ")
        return ir.Local(name=name, type=e.type, span=e.span)

    def bare(self, e: ir.Expr) -> str:
        """``e`` in a position that needs no parentheses."""
        text = self.expr(e)
        is_group = text.startswith("(") and not text.startswith("(-") and _is_one_group(text)
        return text[1:-1] if is_group else text

    def atom(self, e: ir.Expr) -> str:
        """``e`` as the operand of a unary operator or receiver of a call."""
        return postfix(self.expr(e))

    @staticmethod
    def operand(text: str) -> str:
        """An operand of a binary operator. A block could be read as a statement."""
        return f"({text})" if text.startswith("{") else text


# ---- Helpers ---------------------------------------------------------------


def function_name(f: ir.Function) -> str:
    """The name in Rust. No two functions have the same."""
    if f.outer:
        return f"n{f.number}_{f.name}"
    version = f"v{f.number}" if f.number else ""  # of a function with `*args`
    owner = f.self_.account.name if f.self_ is not None and f.self_.account is not None else f.owner
    if owner is None:
        return f"{version}f_{f.name}"
    # The count tells where the class ends: `A.b_c` and `A_b.c` differ.
    return f"{version}m{owner.count('_') or ''}_{owner}_{f.name}"


def list_name(name: str) -> str:
    """The Rust constant of a list ``NAME``, or ``Class.NAME``."""
    cls, dot, constant = name.partition(".")
    return f"LIST{cls.count('_') or ''}_{cls}__{constant}" if dot else f"LIST_{name}"


def program_view(kind: ir.AccountKind) -> str:
    """The view of a program that the compiler added. No Python name can take
    its place."""
    return f"p_{kind.value}"


def view(p: ir.AccountParam) -> str:
    return program_view(p.kind) if p.implicit else f"a_{p.name}"


def data_type(p: ir.AccountParam) -> str:
    assert p.account is not None
    return f"types::{ident(p.account.name)}"


def load(p: ir.AccountParam) -> str:
    t = data_type(p)
    return f"rt::load::<{t}>(&a_{p.name}, program_id, &{t}::DISCRIMINATOR)"


def store(p: ir.AccountParam) -> str:
    return f"rt::store(&mut a_{p.name}, &{data_type(p)}::DISCRIMINATOR, d_{p.name})"


def pda_check(p: ir.AccountParam) -> str:
    """Checks that the account is at the address of its seeds."""
    return f"d_{p.name}.with_seeds(|seeds| rt::check_pda(&a_{p.name}, program_id, seeds, d_{p.name}.bump))"


def is_given(p: ir.AccountParam) -> str:
    """The test for an optional account."""
    return f"rt::is_given(&a_{p.name}, program_id)"


def if_given(p: ir.AccountParam, statement: str) -> str:
    """``statement``, which must not run without an optional account."""
    return f"if {is_given(p)} {{ {statement} }}" if p.optional else statement


def reload(p: ir.AccountParam) -> str:
    return f"rt::reload(&a_{p.name}, program_id, &{data_type(p)}::DISCRIMINATOR, d_{p.name})"


def place_name(span: Span) -> str:
    return f"{span.file}:{span.line}"


def at(span: Span, detail: str = "") -> str:
    """Report a failure at a line of the Python source, and return it."""
    return f".at({string(place_name(span) + (', ' + detail if detail else ''))})?"


class ConstantWriter(BodyWriter):
    """Writes the values of constant lists, which Rust computes when it compiles."""

    def expr(self, e: ir.Expr) -> str:
        if isinstance(e, ir.TextConst):
            return f"rt::Text::<{e.type.max}>::constant({string(e.value)})"
        if isinstance(e, ir.BytesConst) and isinstance(e.type, ListType):
            return f"rt::List::<u8, {e.type.max}>::of_bytes({byte_string(e.value)})"
        if isinstance(e, ir.CollectionNew) and isinstance(e.type, SetType):
            return f"rt::Set::constant([{', '.join(self.bare(key) for key in e.keys)}])"
        if isinstance(e, ir.CollectionNew):
            entries = [f"rt::Entry {{ key: {self.bare(k)}, value: {self.bare(v)} }}" for k, v in zip(e.keys, e.values)]
            return f"rt::Dict::constant([{', '.join(entries)}])"
        return super().expr(e)


def children(e: object) -> Iterator[ir.Expr]:
    """The direct parts of an expression."""
    for f in dataclasses.fields(e):  # type: ignore[arg-type]  # every IR node is a dataclass
        value: Any = getattr(e, f.name)
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, ir.Expr):
                yield item


def has_effect(e: ir.Expr) -> bool:
    """True if evaluating ``e`` may change something, or borrows the data of
    an account like a call does."""
    return isinstance(e, (ir.Call, ir.Pop, ir.Compute)) or any(has_effect(c) for c in children(e))


def by_reference(args: Sequence[ir.Expr], texts: Sequence[str]) -> str:
    """Arguments of a method of a dict or set: others of them by reference."""
    return ", ".join(f"&{text}" if isinstance(arg.type, (DictType, SetType)) else text for arg, text in zip(args, texts))


def has_indexes(e: ir.Expr) -> bool:
    """True if a place has indexes that need a variable."""
    match e:
        case ir.Index():
            return not isinstance(e.index, _SIMPLE) or has_indexes(e.base)
        case ir.StructField():
            return has_indexes(e.base)
        case ir.Unwrap():
            return has_indexes(e.value)
    return False


def is_variable(e: ir.Expr) -> bool:
    return isinstance(e, (ir.Local, ir.Arg, ir.FieldRef, ir.ConstantList))


def is_place(e: ir.Expr) -> bool:
    match e:
        case ir.StructField():
            return is_place(e.base)
        case ir.Index():
            return is_place(e.base) and not has_effect(e.index)
    return is_variable(e)


def postfix(text: str) -> str:
    """``text`` where ``.method()`` can follow it."""
    return f"({text})" if text[0] in "*!-{&" else text


def _bool(value: bool) -> str:
    return "true" if value else "false"


def _is_one_group(text: str) -> bool:
    """True for ``(a)`` but not for ``(a) + (b)``; ignores string literals."""
    depth = 0
    in_string = escaped = False
    for i, c in enumerate(text):
        if in_string:
            in_string = escaped or c != '"'
            escaped = c == "\\" and not escaped
            continue
        in_string = c == '"'
        depth += (c == "(") - (c == ")")
        if depth == 0:
            return i == len(text) - 1
    return False
