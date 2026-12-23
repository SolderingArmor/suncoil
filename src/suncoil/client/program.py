"""``Program``: call a program by the names in its source."""

from __future__ import annotations

import difflib
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ..address import Address
from ..addresses import TOKEN_PROGRAM
from ..compiler.idl import with_own_types
from .chain import Chain, Receipt
from .codec import Codec, Record
from .instructions import AccountMeta, Instruction
from .keys import AddressLike, Keypair, to_address

if TYPE_CHECKING:
    from enum import Enum


class Program:
    """A client for one program, made from its IDL with ``chain.load(...)``.

    Every instruction is a method, and every account type an attribute::

        receipt = bank.deposit(owner=alice, amount=5)
        vault = bank.Vault.get(owner=alice)
        print(vault.balance)
    """

    def __init__(self, idl: dict[str, Any], chain: Chain, address: Address) -> None:
        self.idl = idl
        self.chain = chain
        self.address = address
        self.name = str(idl["metadata"]["name"])
        idl = with_own_types(idl)
        self.codec = Codec(idl.get("types", []))
        self.errors = {e["code"]: e.get("msg") or e["name"] for e in idl.get("errors", [])}
        extra = idl["metadata"].get("suncoil", {})
        self.instructions = {
            i["name"]: InstructionCall(program=self, idl=i, rest=extra.get("rest", {}).get(i["name"]))
            for i in idl["instructions"]}
        self.accounts = {
            a["name"]: AccountType(program=self, name=a["name"], discriminator=bytes(a["discriminator"]),
                                   seeds=extra.get("seeds", {}).get(a["name"]))
            for a in idl.get("accounts", [])}
        self._events = {bytes(e["discriminator"]): e["name"] for e in idl.get("events", [])}

    def __getattr__(self, name: str) -> Any:
        """An instruction, account type, ``Enum`` or struct of the program."""
        if name.startswith("__") or "codec" not in self.__dict__:
            raise AttributeError(name)
        if name in self.instructions:
            return self.instructions[name]
        if name in self.accounts:
            return self.accounts[name]
        if name in self.codec.enums:
            enum: type[Enum] = self.codec.enums[name]
            return enum
        if name in self.codec.types:
            return Record
        known = [*self.instructions, *self.accounts, *self.codec.types]
        raise AttributeError(f"{self.name} has no `{name}`{_suggestion(name=name, known=known)}")

    def __dir__(self) -> list[str]:
        return [*super().__dir__(), *self.instructions, *self.accounts, *self.codec.types]

    def __repr__(self) -> str:
        return f"<Program {self.name} at {self.address}>"

    def read_struct(self, address: AddressLike, name: str, offset: int = 0) -> Record:
        """A ``@struct`` in the data of an account, as ``read(account, offset,
        Post)`` gives it in a program: ``forum.read_struct(posts, "Post", 333)``."""
        account = self.chain.account(address)
        if account is None:
            raise LookupError(f"there is no account at {to_address(address)}")
        if name not in self.codec.types:
            raise LookupError(
                f"{self.name} has no struct `{name}`{_suggestion(name=name, known=list(self.codec.types))}")
        record, _ = self.codec.decode(t={"defined": {"name": name}}, data=account.data, offset=offset)
        assert isinstance(record, Record)
        return record

    def decode_event(self, data: bytes) -> Record | None:
        """An event from the log; its name is under ``"event"``."""
        name = self._events.get(data[:8])
        if name is None:
            return None
        fields, _ = self.codec.decode(t={"defined": {"name": name}}, data=data, offset=8)
        return Record({"event": name, **fields})


class InstructionCall:
    """An instruction of a program. Calling it sends a transaction."""

    def __init__(self, program: Program, idl: Mapping[str, Any], rest: Mapping[str, Any] | None) -> None:
        self._program = program
        self._idl = idl
        self._rest = rest
        self.__doc__ = "\n".join([self.usage, "", *idl.get("docs", [])]).strip()

    @property
    def usage(self) -> str:
        """The names to pass; those in brackets are found automatically."""
        names = [f"[{a['name']}]" if self._is_known(a) else a["name"] for a in self._idl["accounts"]]
        names += [f"{a['name']}: {_type_text(a['type'])}" for a in self._idl["args"]]
        names += [f"[{self._rest['name']}]"] if self._rest else []
        return f"{self._idl['name']}({', '.join(names)})"

    @staticmethod
    def _is_known(account: Mapping[str, Any]) -> bool:
        return account.get("optional") or "address" in account or "pda" in account or account["name"] == "token_program"

    @staticmethod
    def _is_missing(account: Mapping[str, Any], values: Mapping[str, Any]) -> bool:
        """True for an optional account that is not passed, or is None."""
        return bool(account.get("optional")) and values.get(account["name"]) is None

    def __call__(self, /, **values: Any) -> Receipt:
        """Send the instruction in a transaction of its own. Keypairs passed
        as accounts sign it. Two more options are ``signers=[keypair]`` for
        other signatures, and ``fee_payer=keypair``."""
        return self._send(given=values, simulate=False)

    def simulate(self, /, **values: Any) -> Receipt:
        """Run the instruction without changing the chain."""
        return self._send(given=values, simulate=True)

    def _names(self) -> list[str]:
        """The names of the program's own parameters."""
        names = [entry["name"] for entry in [*self._idl["accounts"], *self._idl["args"]]]
        return [*names, self._rest["name"]] if self._rest else names

    def _send(self, given: dict[str, Any], simulate: bool) -> Receipt:
        # A parameter of the program may have the name of an option, and then comes first.
        options = {name: given[name] for name in ("signers", "fee_payer") if name in given and name not in self._names()}
        values = {name: value for name, value in given.items() if name not in options}
        signers: Sequence[Keypair] = options.get("signers", ())
        fee_payer: Keypair | None = options.get("fee_payer")
        instruction = self.instruction(**values)
        chain = self._program.chain
        send = chain.simulate if simulate else chain.send
        receipt = send(instruction, signers=signers, fee_payer=fee_payer)
        returns = self._idl.get("returns")
        if returns is None or receipt.returned is None:
            return receipt
        # Solana cuts zero bytes at the end of returned data.
        returned, _ = self._program.codec.decode(t=returns, data=receipt.returned + bytes(1024))
        return Receipt(signature=receipt.signature, logs=receipt.logs, units=receipt.units, fee=receipt.fee,
                       events=receipt.events, returned=returned)

    def instruction(self, /, **values: Any) -> Instruction:
        """The instruction alone, to send several in one transaction:
        ``chain.send(bank.open.instruction(...), bank.deposit.instruction(...))``."""
        name = self._idl["name"]
        known = self._names()
        for given in values:
            if given not in known:
                raise TypeError(
                    f"{name} has no parameter `{given}`{_suggestion(name=given, known=known)}\nusage: {self.usage}")
        for arg in self._idl["args"]:
            if arg["name"] not in values:
                raise TypeError(f"{name} needs `{arg['name']}` ({_type_text(arg['type'])})\nusage: {self.usage}")
        codec = self._program.codec
        data = bytes(self._idl["discriminator"])
        for arg in self._idl["args"]:
            data += codec.encode(t=arg["type"], value=values[arg["name"]], what=arg["name"])
        accounts = [AccountMeta(address=address,
                                signer=bool(a.get("signer")) and not self._is_missing(account=a, values=values),
                                writable=bool(a.get("writable")) and not self._is_missing(account=a, values=values))
                    for a, address in zip(self._idl["accounts"], self._addresses(values).values())]
        if self._rest:
            for item in values.get(self._rest["name"], ()):
                accounts.append(item if isinstance(item, AccountMeta) else AccountMeta(
                    address=to_address(value=item, what=self._rest["name"]), signer=isinstance(item, Keypair),
                    writable=bool(self._rest["writable"])))
        flat = [v for value in values.values() for v in (value if isinstance(value, (list, tuple)) else [value])]
        return Instruction(program=self._program.address, accounts=accounts, data=data).with_keypairs(flat)

    def _addresses(self, values: Mapping[str, Any]) -> dict[str, Address]:
        """The address of every account, in order."""
        found: dict[str, Address] = {}
        pdas = {a["name"]: a["pda"] for a in self._idl["accounts"] if "pda" in a}

        def find_pda(name: str) -> None:
            for seed in pdas[name]["seeds"]:  # an address can depend on another one
                path = seed.get("path", "")
                if seed["kind"] == "account" and path in pdas and path not in found:
                    find_pda(path)
            found[name] = self._derive(pda=pdas[name], values=values, found=found, name=name)

        for a in self._idl["accounts"]:
            if self._is_missing(account=a, values=values):
                found[a["name"]] = self._program.address  # this stands for None
            elif a["name"] in values:
                found[a["name"]] = to_address(value=values[a["name"]], what=a["name"])
            elif "address" in a:
                found[a["name"]] = Address(a["address"])
        for a in self._idl["accounts"]:
            name = a["name"]
            if name in found:
                continue
            if "pda" in a:
                find_pda(name)
            elif name == "token_program":
                found[name] = TOKEN_PROGRAM  # another one can be passed
            else:
                hint = " (its address cannot be found automatically)" if not a.get("signer") else ""
                raise TypeError(f"{self._idl['name']} needs the account `{name}`{hint}\nusage: {self.usage}")
        return {a["name"]: found[a["name"]] for a in self._idl["accounts"]}

    def _derive(self, pda: Mapping[str, Any], values: Mapping[str, Any], found: Mapping[str, Address],
                name: str) -> Address:
        types = {a["name"]: a["type"] for a in self._idl["args"]}
        seeds: list[bytes] = []
        for seed in pda["seeds"]:
            path = seed.get("path", "")
            if seed["kind"] == "const":
                seeds.append(bytes(seed["value"]))
            elif seed["kind"] == "arg" and path in types:
                seeds.append(seed_bytes(codec=self._program.codec, t=types[path], value=values[path]))
            elif path in found:
                seeds.append(found[path])
            else:
                raise TypeError(f"{self._idl['name']} needs the account `{path or name}`\nusage: {self.usage}")
        program = pda.get("program")
        owner = Address(bytes(program["value"])) if program and program["kind"] == "const" else self._program.address
        return Address.derive(owner, *seeds)

    def __repr__(self) -> str:
        return f"<{self._program.name}.{self.usage}>"


class AccountType:
    """An ``@account`` class of a program: finds and reads its accounts."""

    def __init__(self, program: Program, name: str, discriminator: bytes, seeds: list[dict[str, Any]] | None) -> None:
        self._program = program
        self.name = name
        self.discriminator = discriminator
        self.seeds = seeds

    def address(self, /, **fields: Any) -> Address:
        """The address of the account with these seed fields:
        ``bank.Vault.address(owner=alice)``."""
        return self.find_address(**fields)[0]

    def find_address(self, /, **fields: Any) -> tuple[Address, int]:
        """The same address, and its bump."""
        if self.seeds is None:
            raise TypeError(f"{self.name} accounts have no seeds; use the address they were created with")
        names = [s["path"] for s in self.seeds if s["kind"] == "field"]
        if set(fields) != set(names):
            raise TypeError(f"{self.name}.address takes {', '.join(names) or 'no fields'}")
        seeds = [bytes(s["value"]) if s["kind"] == "const"
                 else seed_bytes(codec=self._program.codec, t=s["type"], value=fields[s["path"]]) for s in self.seeds]
        return Address.derive_with_bump(self._program.address, *seeds)

    def at(self, address: AddressLike) -> Record:
        """Read the account at ``address``."""
        account = self._program.chain.account(address)
        if account is None:
            raise LookupError(f"there is no {self.name} at {to_address(address)}")
        if account.owner != self._program.address or account.data[:8] != self.discriminator:
            raise ValueError(f"the account at {to_address(address)} is not a {self.name} of {self._program.name}")
        return self.decode(account.data)

    def get(self, /, **fields: Any) -> Record:
        """Read the account with these seed fields: ``bank.Vault.get(owner=alice)``."""
        return self.at(self.address(**fields))

    def exists(self, /, **fields: Any) -> bool:
        """True if the account with these seed fields exists."""
        account = self._program.chain.account(self.address(**fields))
        return account is not None and account.owner == self._program.address

    def all(self) -> dict[Address, Record]:
        """Every account of this type, by address."""
        accounts = self._program.chain.program_accounts(self._program.address)
        return {address: self.decode(account.data) for address, account in accounts.items()
                if account.data[:8] == self.discriminator}

    def decode(self, data: bytes) -> Record:
        """The fields in an account's data."""
        record, _ = self._program.codec.decode(t={"defined": {"name": self.name}}, data=data, offset=8)
        assert isinstance(record, Record)
        return record

    def encode(self, /, **fields: Any) -> bytes:
        """The data of an account with these fields, for ``set_account`` in
        tests. Text and lists with room to grow need padding with zeros."""
        return (self.discriminator
                + self._program.codec.encode(t={"defined": {"name": self.name}}, value=fields, what=self.name))

    def __repr__(self) -> str:
        return f"<account type {self.name} of {self._program.name}>"


def seed_bytes(codec: Codec, t: Any, value: Any) -> bytes:
    """A value as a seed: like Borsh, but text and bytes without length."""
    encoded = codec.encode(t=t, value=value, what="seed")
    return encoded[4:] if t in ("string", "bytes") else encoded


def _type_text(t: Any) -> str:
    if isinstance(t, str):
        return {"pubkey": "Address", "string": "str"}.get(t, t)
    (kind, inner), = t.items()
    if kind == "defined":
        return str(inner["name"] if isinstance(inner, Mapping) else inner)
    if kind == "option":
        return f"{_type_text(inner)} | None"
    if kind == "dict":
        return f"dict[{_type_text(inner[0])}, {_type_text(inner[1])}]"
    if kind == "set":
        return f"set[{_type_text(inner)}]"
    return f"list[{_type_text(inner[0] if kind == 'array' else inner)}]"


def _suggestion(name: str, known: Iterable[str]) -> str:
    close = difflib.get_close_matches(word=name, possibilities=list(known), n=1)
    return f"; did you mean `{close[0]}`?" if close else ""
