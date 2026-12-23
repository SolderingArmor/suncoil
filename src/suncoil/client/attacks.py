"""``pytest --attack``: attacks programs while their usual tests run.

Before a transaction that works, the attacker tries changed ones: a signature
is missing, somebody else signs, an account is forged or belongs to somebody
else, or its data and the arguments are damaged. All of them are simulated, so
the tests see nothing of it.

Some changes must never work, whatever the program does. If one does, that is
a problem. Others can be right: anybody may send some instructions, and a
transfer can go to any wallet. They are listed, for a person to read."""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from ..address import Address
from ..addresses import SYSTEM_PROGRAM, TOKEN_2022_PROGRAM, TOKEN_PROGRAM
from .chain import AccountInfo, TransactionFailed
from .instructions import AccountMeta, Instruction
from .keys import Keypair
from .units import sol

if TYPE_CHECKING:
    from .local import LocalChain
    from .program import Program

ROUNDS = 5
"""So many transactions with each instruction are attacked."""

DAMAGES = 6
"""So many times the data of each account and the arguments are damaged."""

TOKEN_OWNER = slice(32, 64)
"""Where the owner is in the data of a token account."""

TOKEN_MINT = slice(0, 32)
TOKEN_ACCOUNT_SIZE = 165

SYSVAR_OWNER = Address("Sysvar1111111111111111111111111111111111111")
"""Owns what Solana itself writes, like the time. Nobody can forge that."""


@dataclass
class Report:
    """What the attacks of all tests have found."""

    attacks: int = 0
    problems: dict[str, str] = field(default_factory=dict)
    """What must never work, and how it was found."""
    worked: set[str] = field(default_factory=set)
    """What worked and can be right."""
    known: set[str] | None = None
    """What somebody has read and accepted before."""
    rounds: Counter[tuple[str, str]] = field(default_factory=Counter)
    signers: dict[str, set[str]] = field(default_factory=dict)
    """Who signs each instruction."""

    @property
    def new(self) -> set[str]:
        """What worked and is not known, if there is a list."""
        return set() if self.known is None else self.worked - self.known

    def lines(self) -> list[str]:
        """The report as text."""
        found = [f"{self.attacks} changed transactions with {len(self.rounds)} instructions"]
        worked = self.worked if self.known is None else self.new
        if self.known is not None and not worked:
            found.append(f"{len(self.worked)} worked, all of them known")
        open_ones = {line for line in worked if self.is_open(line)}
        if open_ones:
            found += ["", "Nobody in particular has to sign, and the account can be of anybody. Who gets the money?"]
            found += [f"  {line}" for line in sorted(open_ones)]
        if worked - open_ones:
            found += ["", "These worked, too. Is that right for each of them?"]
            found += [f"  {line}" for line in sorted(worked - open_ones)]
        if self.problems:
            found += ["", "These must never work:"]
            for problem, reason in sorted(self.problems.items()):
                found += [f"  {problem}", *(f"      {line}" for line in reason.splitlines())]
        return found


    def is_open(self, line: str) -> bool:
        """True if a stranger can send the instruction, for an account of
        their own."""
        name, _, text = line.partition(": ")
        is_account = text.startswith(("any wallet", "tokens of anybody"))
        return is_account and all(f"{name}: anybody can be `{signer}`" in self.worked for signer in self.signers.get(name, ()))


@dataclass
class Attempt:
    """A changed instruction."""

    text: str
    instruction: Instruction
    signers: Sequence[Keypair] = ()
    accounts: dict[Address, AccountInfo] = field(default_factory=dict)
    is_problem: bool = False  # if it works


class Attacker:
    """Attacks the transactions of one chain."""

    def __init__(self, chain: LocalChain, report: Report) -> None:
        self.chain = chain
        self.report = report
        self.random = random.Random(0)
        self.is_busy = False
        self.stranger = Keypair(bytes([7]) * 32)
        self.foreign_program = Keypair(bytes([8]) * 32).address

    def attack(self, instructions: Sequence[Instruction], signers: Sequence[Keypair], fee_payer: Keypair | None,
               lookup_tables: Sequence[Any]) -> None:
        """Tries changes of a transaction that is about to be sent."""
        if self.is_busy or lookup_tables:
            return
        self.is_busy = True
        try:
            for index, instruction in enumerate(instructions):
                program = self.chain.programs.get(instruction.program)
                idl = instruction_idl(program=program, instruction=instruction) if program is not None else None
                if program is None or idl is None:
                    continue
                key = (str(program.idl["metadata"]["name"]), str(idl["name"]))
                sender = Sender(chain=self.chain, instructions=instructions, index=index, signers=signers,
                                fee_payer=fee_payer)
                if self.report.rounds[key] >= ROUNDS or not sender.works(Attempt(text="", instruction=instruction)):
                    continue
                self.report.rounds[key] += 1
                self.report.signers[".".join(key)] = {account["name"] for account in idl["accounts"] if account.get("signer")}
                for attempt in [*self.attempts(sender=sender, idl=idl), *self.worthless_tokens(sender=sender, idl=idl)]:
                    self.judge(sender=sender, name=".".join(key), attempt=attempt)
                for attempt in self.damages(sender=sender, count=len(program.idl["instructions"])):
                    self.look_for_crash(sender=sender, name=".".join(key), attempt=attempt)
        finally:
            self.is_busy = False

    def judge(self, sender: Sender, name: str, attempt: Attempt) -> None:
        self.report.attacks += 1
        if not sender.works(attempt):
            return
        if attempt.is_problem:
            self.report.problems.setdefault(f"{name}: {attempt.text}", "")
        else:
            self.report.worked.add(f"{name}: {attempt.text}")

    def look_for_crash(self, sender: Sender, name: str, attempt: Attempt) -> None:
        """Damaged data may be refused or accepted, but a program must never
        read outside of it or stop without a reason."""
        self.report.attacks += 1
        try:
            sender.send(attempt)
        except TransactionFailed as failure:
            is_expensive = any("exceeded CUs" in line or "exceeded maximum" in line for line in failure.logs)
            if failure.code is None and "the program crashed" in str(failure) and not is_expensive:
                self.report.problems.setdefault(f"{name}: {attempt.text} crashes it", str(failure))

    # ---- changes that a program should notice ----

    def attempts(self, sender: Sender, idl: dict[str, Any]) -> Iterator[Attempt]:
        """Changes one account at a time."""
        accounts = sender.instruction.accounts
        names = [account["name"] for account in idl["accounts"]]
        for place, account in enumerate(accounts):
            is_named = place < len(names)
            name = names[place] if is_named else f"account {place + 1}"
            is_fixed = is_named and "address" in idl["accounts"][place]
            if account.address == sender.instruction.program or is_fixed:
                continue
            info = self.chain.account(account.address)
            if info is not None and (info.executable or info.owner == SYSVAR_OWNER):
                continue
            is_declared = is_named and bool(idl["accounts"][place].get("signer"))
            if account.signer:
                yield from self.other_signers(sender=sender, place=place, name=name, is_declared=is_declared)
            elif info is not None:
                yield from self.other_accounts(sender=sender, place=place, name=name, info=info)

    def other_signers(self, sender: Sender, place: int, name: str, is_declared: bool) -> Iterator[Attempt]:
        """Without the signature, and with the one of a stranger."""
        account = sender.instruction.accounts[place]
        if is_declared and not sender.signs_elsewhere(address=account.address, place=place):
            yield Attempt(text=f"`{name}` does not have to sign",
                          instruction=sender.changed(place=place, account=replace(account, signer=False)),
                          is_problem=True)
        info = self.chain.account(account.address)
        if info is not None:
            rich = {self.stranger.address: AccountInfo(lamports=sol(1000), owner=SYSTEM_PROGRAM)}
            yield Attempt(
                text=f"anybody can be `{name}`",
                instruction=sender.changed(place=place, account=replace(account, address=self.stranger.address)),
                signers=[self.stranger], accounts=rich)

    def other_accounts(self, sender: Sender, place: int, name: str, info: AccountInfo) -> Iterator[Attempt]:
        """An account of a stranger, or a forged one."""
        account = sender.instruction.accounts[place]
        address = Keypair(self.random.randbytes(32)).address
        changed = sender.changed(place=place, account=replace(account, address=address))
        if info.owner == SYSTEM_PROGRAM and not info.data:
            yield Attempt(text=f"any wallet can be `{name}`", instruction=changed, accounts={address: info})
            return
        if info.data:
            yield Attempt(text=f"a copy that belongs to another program can be `{name}`", instruction=changed,
                          accounts={address: replace(info, owner=self.foreign_program)})
        if is_token_account(info):
            if not is_of_wallet(info):  # people may use any of their own
                yield Attempt(text=f"another token account of the same owner can be `{name}`", instruction=changed,
                              accounts={address: info})
            data = bytearray(info.data)
            data[TOKEN_OWNER] = bytes(self.stranger.address)
            yield Attempt(text=f"tokens of anybody can be `{name}`", instruction=changed,
                          accounts={address: replace(info, data=bytes(data))})
        if info.owner == sender.instruction.program and self.belongs_to_others(sender=sender, address=account.address):
            used = {other.address for other in sender.instruction.accounts}
            others = [other for other, found in self.chain.program_accounts(info.owner).items()
                      if other not in used and found.data[:8] == info.data[:8]]
            for other in others[:3]:
                yield Attempt(text=f"another one can be `{name}`",
                              instruction=sender.changed(place=place, account=replace(account, address=other)))
            for other, twin in self.twins(program=sender.instruction.program, free=address, info=info):
                yield Attempt(text=f"another one can be `{name}`",
                              instruction=sender.changed(place=place, account=replace(account, address=other)),
                              accounts={other: twin})

    def belongs_to_others(self, sender: Sender, address: Address) -> bool:
        """True if there are more accounts of the program, which must fit
        together. A single one can always be another one."""
        for account in sender.instruction.accounts:
            info = self.chain.account(account.address)
            if info is None or account.address == address:
                continue
            if info.owner == sender.instruction.program or (is_token_account(info) and not is_of_wallet(info)):
                return True
        return False

    def twins(self, program: Address, free: Address, info: AccountInfo) -> Iterator[tuple[Address, AccountInfo]]:
        """Accounts that a stranger could have made: with the same content,
        except for one part of the seeds, because the address must fit."""
        known = self.chain.programs[program]
        kind = next((kind for kind in known.accounts.values() if kind.discriminator == info.data[:8]), None)
        if kind is None:
            return
        seeds = [seed for seed in kind.seeds or [] if seed["kind"] == "field"]
        if not seeds:
            yield free, info
            return
        record = kind.decode(info.data)
        for seed in seeds:
            path = seed["path"]
            old = record.get(path) if "." not in path else None
            other = self.other_value(old)
            if other is None:
                continue
            fields = {**record, path: other}
            address, bump = kind.find_address(**{name: fields[name] for name in (s["path"] for s in seeds) if name in fields})
            if "bump" in fields:
                fields["bump"] = bump
            data = kind.encode(**fields)
            yield address, replace(info, data=data + bytes(max(len(info.data) - len(data), 0)))

    def other_value(self, value: object) -> object:
        """Another value of the same type, or None."""
        if isinstance(value, Address):
            return self.stranger.address
        if isinstance(value, int) and not isinstance(value, bool):
            return value ^ 1
        return None

    def worthless_tokens(self, sender: Sender, idl: dict[str, Any]) -> Iterator[Attempt]:
        """Everybody can make a mint. All accounts of wallets have its tokens
        instead of the real ones; those of programs stay as they are."""
        accounts = {account.address: self.chain.account(account.address) for account in sender.instruction.accounts}
        tokens = {address: info for address, info in accounts.items() if info is not None and is_token_account(info)}
        for mint in dict.fromkeys(bytes(info.data[TOKEN_MINT]) for info in tokens.values()):
            real = self.chain.account(Address(mint))
            if real is None:
                continue
            forged = Keypair(self.random.randbytes(32)).address
            changed = {forged: real}
            for address, info in tokens.items():
                if info.data[TOKEN_MINT] == mint and is_of_wallet(info):
                    changed[address] = replace(info, data=bytes(forged) + info.data[32:])
            if len(changed) == 1:
                continue
            metas = [replace(meta, address=forged) if meta.address == mint else meta for meta in sender.instruction.accounts]
            names = [entry["name"] for entry in idl["accounts"]]
            places = [names[i] if i < len(names) else f"account {i + 1}" for i, meta in enumerate(sender.instruction.accounts)
                      if meta.address in changed or meta.address == mint]
            text = ", ".join(f"`{place}`" for place in places)
            yield Attempt(text=f"worthless tokens can be in {text}",
                          instruction=replace(sender.instruction, accounts=metas), accounts=changed)

    # ---- damaged data ----

    def damages(self, sender: Sender, count: int) -> Iterator[Attempt]:
        """Random bytes in the arguments and in the program's accounts."""
        instruction = sender.instruction
        for _ in range(DAMAGES):
            yield Attempt(
                text="a damaged argument",
                instruction=replace(instruction, data=instruction.data[:8] + self.damaged(instruction.data[8:])))
        for account in instruction.accounts:
            info = self.chain.account(account.address)
            if info is None or info.executable or not info.data or info.owner in (SYSTEM_PROGRAM, SYSVAR_OWNER):
                continue
            for _ in range(DAMAGES):
                yield Attempt(text="a damaged account", instruction=instruction,
                              accounts={account.address: replace(info, data=self.damaged(info.data))})

    def damaged(self, data: bytes) -> bytes:
        """Some bytes are others, or the end is missing, or there is more."""
        chosen = self.random.randrange(8)
        if chosen == 0:
            return data[:self.random.randrange(len(data) + 1)]
        if chosen == 1:
            return data + self.random.randbytes(self.random.randrange(start=1, stop=40))
        damaged = bytearray(data)
        for _ in range(self.random.randrange(start=1, stop=6) if data else 0):
            place = self.random.randrange(len(data))
            size = self.random.choice([1, 1, 2, 4, 8])
            damaged[place:place + size] = self.random.choice([b"\xff" * size, bytes(size), self.random.randbytes(size)])[:len(data) - place]
        return bytes(damaged)


class Sender:
    """Simulates a transaction with one changed instruction."""

    def __init__(self, chain: LocalChain, instructions: Sequence[Instruction], index: int, signers: Sequence[Keypair],
                 fee_payer: Keypair | None) -> None:
        self.chain = chain
        self.instructions = list(instructions)
        self.index = index
        self.signers = signers
        self.fee_payer = fee_payer

    @property
    def instruction(self) -> Instruction:
        return self.instructions[self.index]

    def changed(self, place: int, account: AccountMeta) -> Instruction:
        """The instruction with another account at ``place``."""
        accounts = list(self.instruction.accounts)
        accounts[place] = account
        return replace(self.instruction, accounts=accounts)

    def signs_elsewhere(self, address: Address, place: int) -> bool:
        """True if the transaction has this signature for another reason."""
        payer = self.fee_payer or self.chain.payer
        others = [account for i, instruction in enumerate(self.instructions) for j, account in enumerate(instruction.accounts)
                  if (i, j) != (self.index, place)]
        is_payer = payer is not None and payer.address == address
        return is_payer or any(account.address == address and account.signer for account in others)

    def works(self, attempt: Attempt) -> bool:
        """True if the changed transaction succeeds."""
        try:
            self.send(attempt)
        except TransactionFailed:
            return False
        return True

    def send(self, attempt: Attempt) -> None:
        """Simulates it, with other accounts on the chain for a moment."""
        before = {address: self.chain.account(address) for address in attempt.accounts}
        for address, info in attempt.accounts.items():
            self.chain.set_account(address=address, account=info)
        instructions = [*self.instructions[:self.index], attempt.instruction, *self.instructions[self.index + 1:]]
        try:
            self.chain.simulate(*instructions, signers=[*self.signers, *attempt.signers], fee_payer=self.fee_payer)
        finally:
            for address, old in before.items():
                self.chain.set_account(address=address, account=old or AccountInfo(lamports=0, owner=SYSTEM_PROGRAM))


def is_token_account(info: AccountInfo) -> bool:
    """True for an account that holds tokens; mints are shorter."""
    is_long_enough = len(info.data) == TOKEN_ACCOUNT_SIZE or (len(info.data) > TOKEN_ACCOUNT_SIZE and info.data[TOKEN_ACCOUNT_SIZE] == 2)
    return info.owner in (TOKEN_PROGRAM, TOKEN_2022_PROGRAM) and is_long_enough


def is_of_wallet(info: AccountInfo) -> bool:
    """True if a person owns the token account, not a program."""
    return Address(info.data[TOKEN_OWNER]).is_on_curve


def instruction_idl(program: Program, instruction: Instruction) -> dict[str, Any] | None:
    """The description of an instruction, by the first bytes of its data."""
    for idl in program.idl["instructions"]:
        if instruction.data.startswith(bytes(idl["discriminator"])):
            found: dict[str, Any] = idl
            return found
    return None
