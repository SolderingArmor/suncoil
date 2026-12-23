"""What a local chain and a cluster have in common."""

from __future__ import annotations

import base64
import re
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..address import Address
from ..addresses import TOKEN_PROGRAM
from ..project import read_idl
from . import tokens
from .codec import Record
from .instructions import Instruction, create_account, transfer
from .keys import AddressLike, Keypair, Signature, to_address
from .transactions import LookupTable, Transaction
from .units import sol

if TYPE_CHECKING:
    from .program import Program


@dataclass(frozen=True)
class AccountInfo:
    """An account as the chain stores it."""

    lamports: int
    owner: Address
    data: bytes = b""
    executable: bool = False


@dataclass(frozen=True)
class Receipt:
    """The result of a transaction."""

    signature: Signature
    logs: list[str] = field(repr=False)
    units: int  # compute units used
    fee: int  # lamports
    events: list[Record]  # events of loaded programs; ``event.name`` is under "event"
    returned: Any = None  # what the last instruction returned

    @property
    def printed(self) -> list[str]:
        """The lines that programs printed."""
        prefix = "Program log: "
        return [line.removeprefix(prefix) for line in self.logs if line.startswith(prefix)]


class TransactionFailed(Exception):
    """A transaction was rejected; nothing changed on the chain.

    ``message`` is the reason, ``place`` the line of the program that failed
    (``bank.py:25``), if known, ``code`` the error code of the program."""

    def __init__(self, message: str, code: int | None, place: str | None, logs: list[str],
                 signature: Signature | None = None) -> None:
        self.message = message
        self.code = code
        self.place = place
        self.logs = logs
        self.signature = signature
        text = f"{place}: {message}" if place else message
        if code is not None:
            text += f" (error {code})"
        if logs:
            text += "\n\nProgram logs:\n" + "\n".join(f"  {line}" for line in logs)
        super().__init__(text)


@dataclass(frozen=True)
class Outcome:
    """What a chain reports about a transaction."""

    logs: list[str]
    units: int
    fee: int
    returned: bytes
    error: str | None = None
    code: int | None = None


_REASONS = {
    "AccountNotFound": "the wallet that pays the fee has no SOL",
    "InsufficientFundsForFee": "the wallet that pays the fee has not enough SOL",
    "InsufficientFundsForRent": "an account would hold less SOL than the rent for its size",
    "ProgramAccountNotFound": "there is no program at this address: is it deployed on this chain?",
    "UnsupportedProgramId": "there is no program at this address: is it deployed on this chain?",
    "InvalidProgramForExecution": "there is no program at this address: is it deployed on this chain?",
    "MissingAccount": "the program uses an account that was not passed to it",
    "MissingRequiredSignature": "a signature is missing",
    "BlockhashNotFound": "the transaction is too old: create it again",
    "ComputationalBudgetExceeded": "the program needs more compute units: add compute_unit_limit(...)",
    "ProgramFailedToComplete": "the program crashed, or needs more compute units: see the logs",
}


def explain(reason: str) -> str:
    """A name from Solana, such as ``InsufficientFundsForRent``, in words."""
    if reason in _REASONS:
        return _REASONS[reason]
    if not reason.isidentifier():
        return reason
    return "".join(f" {c.lower()}" if c.isupper() else c for c in reason).strip()


class Chain(ABC):
    """A Solana chain: ``LocalChain`` or ``Cluster``."""

    def __init__(self, payer: Keypair | None) -> None:
        self.payer = payer
        """Pays transaction fees, unless ``send`` is told otherwise."""
        self.programs: dict[Address, Program] = {}
        """Loaded programs: their events and errors are decoded."""

    # ---- what each chain does in its own way ----

    @abstractmethod
    def account(self, address: AddressLike) -> AccountInfo | None:
        """The account at ``address``, or None if there is none."""

    @abstractmethod
    def program_accounts(self, program: AddressLike) -> dict[Address, AccountInfo]:
        """All accounts of a program."""

    @abstractmethod
    def latest_blockhash(self) -> bytes:
        """The value that proves that a transaction is recent."""

    @abstractmethod
    def minimum_balance(self, size: int) -> int:
        """The lamports an account with ``size`` bytes of data must hold."""

    @abstractmethod
    def airdrop(self, address: AddressLike, lamports: int) -> None:
        """Create lamports. Not possible on mainnet."""

    @property
    @abstractmethod
    def time(self) -> int:
        """The chain's clock, as Unix seconds."""

    @property
    @abstractmethod
    def slot(self) -> int:
        """The number of the current slot."""

    @abstractmethod
    def _run(self, transaction: Transaction, simulate: bool) -> Outcome: ...

    @abstractmethod
    def _deploy_source(self, path: Path, address: Address | None) -> tuple[dict[str, Any], Address]:
        """Make the program at ``path`` callable; returns its IDL and address."""

    # ---- transactions ----

    def send(self, *instructions: Instruction, signers: Sequence[Keypair] = (), fee_payer: Keypair | None = None,
             lookup_tables: Sequence[LookupTable] = ()) -> Receipt:
        """Send instructions in one transaction and wait for the result. The
        keypairs they were made with sign; ``signers`` adds others. Raises ``TransactionFailed`` if a program rejects it."""
        return self._send(instructions=instructions, signers=signers, fee_payer=fee_payer, lookup_tables=lookup_tables,
                          simulate=False)

    def simulate(self, *instructions: Instruction, signers: Sequence[Keypair] = (), fee_payer: Keypair | None = None,
                 lookup_tables: Sequence[LookupTable] = ()) -> Receipt:
        """Like ``send``, but nothing changes on the chain."""
        return self._send(instructions=instructions, signers=signers, fee_payer=fee_payer, lookup_tables=lookup_tables,
                          simulate=True)

    def _send(self, instructions: Sequence[Instruction], signers: Sequence[Keypair], fee_payer: Keypair | None,
              lookup_tables: Sequence[LookupTable], simulate: bool) -> Receipt:
        signers = [*signers, *(keypair for i in instructions for keypair in i.keypairs)]
        payer = fee_payer or self.payer or (signers[0] if signers else None)
        if payer is None:
            raise ValueError("nobody pays the fee: pass `fee_payer=keypair`, or create the chain with `payer=keypair`")
        transaction = Transaction(instructions=instructions, fee_payer=payer, blockhash=self.latest_blockhash(),
                                  lookup_tables=lookup_tables)
        needed = {k.address: k for k in [payer, *signers]}
        transaction.sign(*(k for k in needed.values() if k.address in transaction.signers))
        return self.send_transaction(transaction=transaction, simulate=simulate)

    def send_transaction(self, transaction: Transaction, simulate: bool = False) -> Receipt:
        """Send a transaction that is signed already."""
        signature = transaction.signature
        outcome = self._run(transaction=transaction, simulate=simulate)
        if outcome.error is not None:
            raise self._failure(outcome=outcome, signature=signature)
        events, _ = self._read_logs(outcome.logs)
        return Receipt(signature=signature, logs=outcome.logs, units=outcome.units, fee=outcome.fee, events=events,
                       returned=outcome.returned or None)

    def _read_logs(self, logs: list[str]) -> tuple[list[Record], Address | None]:
        """The events of loaded programs, and the program that failed first."""
        events: list[Record] = []
        failed: Address | None = None
        running: list[Address] = []
        for line in logs:
            if match := re.match(pattern=r"Program (\w+) invoke \[\d+\]$", string=line):
                running.append(Address(match[1]))
            elif re.match(pattern=r"Program \w+ (success|failed: .*)$", string=line) and running:
                stopped = running.pop()
                if " failed: " in line and failed is None:
                    failed = stopped
            elif line.startswith("Program data: ") and running and running[-1] in self.programs:
                parts = [base64.b64decode(part) for part in line.removeprefix("Program data: ").split()]
                event = self.programs[running[-1]].decode_event(b"".join(parts))
                if event is not None:
                    events.append(event)
        return events, failed

    def _failure(self, outcome: Outcome, signature: Signature) -> TransactionFailed:
        _, failed = self._read_logs(outcome.logs)
        message = outcome.error or "failed"
        place: str | None = None
        logged = [line.removeprefix("Program log: ") for line in outcome.logs if line.startswith("Program log: ")]
        # Suncoil programs log "bank.py:25: message" before they stop.
        match = re.match(pattern=r"([\w-]+\.py:\d+)(?:, [^:]*)?: (.*)", string=logged[-1]) if logged else None
        if failed in self.programs and match:
            place, message = match[1], match[2]
        elif failed in self.programs and outcome.code is not None and logged:
            message = logged[-1]
        elif outcome.code is not None:
            # Other programs usually log the reason right before they stop.
            steps = re.compile(r"Program \w+ (invoke|consumed|success|failed|return)")
            reasons = [line.removeprefix("Program log: ") for line in outcome.logs if not steps.match(line)]
            message = reasons[-1] if reasons else message
        known = self.programs[failed].errors.get(outcome.code or 0) if failed in self.programs else None
        return TransactionFailed(message=known or message, code=outcome.code, place=place, logs=outcome.logs,
                                 signature=signature)

    # ---- programs ----

    def load(self, program: str | Path | dict[str, Any], address: AddressLike | None = None) -> Program:
        """A client for a program: a Suncoil source file (``"bank.py"``), or
        the IDL of any Anchor-compatible program (a ``.json`` file or its
        content). A local chain also builds and deploys source files."""
        from .program import Program

        wanted = to_address(address) if address is not None else None
        if not isinstance(program, dict) and Path(program).suffix == ".py":
            idl, wanted = self._deploy_source(path=Path(program), address=wanted)
        elif isinstance(program, dict):
            idl = program
        else:
            idl = read_idl(Path(program))
        if wanted is None and not idl.get("address"):
            raise ValueError("the IDL has no address: pass `address=...`")
        loaded = Program(idl=idl, chain=self, address=wanted or Address(idl["address"]))
        self.programs[loaded.address] = loaded
        return loaded

    # ---- wallets and lamports ----

    def balance(self, address: AddressLike) -> int:
        """The lamports at ``address``."""
        account = self.account(address)
        return account.lamports if account is not None else 0

    def wallet(self, lamports: int = sol(100)) -> Keypair:
        """A new keypair with some lamports, for tests."""
        keypair = Keypair()
        if lamports:
            self.airdrop(address=keypair, lamports=lamports)
        return keypair

    def transfer(self, source: Keypair, target: AddressLike, lamports: int) -> Receipt:
        """Send lamports from a wallet to any address."""
        return self.send(transfer(source=source, target=target, lamports=lamports))

    # ---- tokens ----

    def create_mint(self, authority: Keypair, decimals: int = 9, *, mint: Keypair | None = None,
                    freeze_authority: AddressLike | None = None, token_program: AddressLike = TOKEN_PROGRAM) -> Address:
        """Create a new token. ``authority`` may mint, and pays the rent."""
        keypair = mint or Keypair()
        rent = self.minimum_balance(tokens.MINT_SIZE)
        self.send(
            create_account(payer=authority, account=keypair, lamports=rent, size=tokens.MINT_SIZE, owner=token_program),
            tokens.initialize_mint(mint=keypair, authority=authority, decimals=decimals,
                                   freeze_authority=freeze_authority, token_program=token_program),
        )
        return keypair.address

    def create_token_account(self, payer: Keypair, owner: AddressLike, mint: AddressLike) -> Address:
        """The token account of ``owner`` for ``mint``, created if missing."""
        program = self._token_program(mint)
        self.send(tokens.create_token_account(payer=payer, owner=owner, mint=mint, token_program=program))
        return tokens.token_address(owner=owner, mint=mint, token_program=program)

    def mint_tokens(self, mint: AddressLike, owner: AddressLike, authority: Keypair, amount: int) -> Address:
        """Create tokens for ``owner``, and the token account if missing."""
        program = self._token_program(mint)
        account = tokens.token_address(owner=owner, mint=mint, token_program=program)
        self.send(
            tokens.create_token_account(payer=authority, owner=owner, mint=mint, token_program=program),
            tokens.mint_tokens(mint=mint, target=account, authority=authority, amount=amount, token_program=program),
        )
        return account

    def transfer_tokens(self, mint: AddressLike, source: Keypair, target: AddressLike, amount: int) -> Receipt:
        """Send tokens to a wallet, whose token account is created if missing."""
        program = self._token_program(mint)
        source_account, target_account = (tokens.token_address(owner=o, mint=mint, token_program=program)
                                          for o in (source, target))
        return self.send(
            tokens.create_token_account(payer=source, owner=target, mint=mint, token_program=program),
            tokens.transfer_tokens(source=source_account, target=target_account, authority=source, amount=amount,
                                   token_program=program),
        )

    def token_balance(self, mint: AddressLike, owner: AddressLike) -> int:
        """The tokens in the associated token account of ``owner``."""
        account = self.account(tokens.token_address(owner=owner, mint=mint, token_program=self._token_program(mint)))
        return tokens.TokenAccountInfo.decode(account.data).amount if account is not None else 0

    def token_account(self, address: AddressLike) -> tokens.TokenAccountInfo:
        """The content of a token account."""
        return tokens.TokenAccountInfo.decode(self._data(address))

    def mint(self, address: AddressLike) -> tokens.MintInfo:
        """The content of a mint."""
        return tokens.MintInfo.decode(self._data(address))

    def _data(self, address: AddressLike) -> bytes:
        account = self.account(address)
        if account is None:
            raise LookupError(f"there is no account at {to_address(address)}")
        return account.data

    def _token_program(self, mint: AddressLike) -> Address:
        account = self.account(mint)
        if account is None:
            raise LookupError(f"there is no mint at {to_address(mint)}")
        return account.owner
