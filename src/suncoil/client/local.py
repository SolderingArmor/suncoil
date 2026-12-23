"""``LocalChain``: a Solana chain inside the Python process, for tests."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from solders.account import Account
from solders.litesvm import LiteSVM
from solders.pubkey import Pubkey
from solders.transaction_metadata import FailedTransactionMetadata, SimulatedTransactionInfo

from ..address import Address
from ..addresses import SYSTEM_PROGRAM
from .chain import AccountInfo, Chain, Outcome, Receipt, explain
from .instructions import Instruction
from .keys import AddressLike, Keypair, to_address
from .transactions import LookupTable, Transaction
from .units import sol

if TYPE_CHECKING:
    from .attacks import Attacker


class LocalChain(Chain):
    """A new, empty chain. It starts in milliseconds and runs programs with
    the same virtual machine as a validator (LiteSVM). SPL Token, Token-2022
    and the associated token program are there from the start.

    A wallet of its own pays the fees, so balances in tests are exact."""

    def __init__(self) -> None:
        super().__init__(Keypair())
        self.vm = LiteSVM()
        self.attacker: Attacker | None = None
        """The underlying LiteSVM, for what this class does not cover."""
        self._code: bytes | None = None  # of the last program that was deployed
        assert self.payer is not None
        self.airdrop(address=self.payer, lamports=sol(1_000_000))

    # ---- accounts ----

    def account(self, address: AddressLike) -> AccountInfo | None:
        found = self.vm.get_account(_pubkey(address))
        return _info(found) if found is not None else None

    def program_accounts(self, program: AddressLike) -> dict[Address, AccountInfo]:
        return {Address(bytes(a)): _info(found) for a, found in self.vm.get_program_accounts(_pubkey(program))}

    def set_account(self, address: AddressLike, account: AccountInfo) -> None:
        """Put any account on the chain, for example a copy from mainnet or a
        forged one to test the program's checks."""
        owner = Pubkey(bytes(account.owner))
        self.vm.set_account(
            address=_pubkey(address),
            account=Account(lamports=account.lamports, data=account.data, owner=owner, executable=account.executable))

    def minimum_balance(self, size: int) -> int:
        return self.vm.minimum_balance_for_rent_exemption(size)

    def airdrop(self, address: AddressLike, lamports: int) -> None:
        account = self.account(address) or AccountInfo(lamports=0, owner=SYSTEM_PROGRAM)
        self.set_account(address=address, account=replace(account, lamports=account.lamports + lamports))

    # ---- time ----

    @property
    def time(self) -> int:
        return self.vm.get_clock().unix_timestamp

    @property
    def slot(self) -> int:
        return self.vm.get_clock().slot

    def set_time(self, unix_seconds: int) -> None:
        """Set the clock that programs read with ``now()``."""
        clock = self.vm.get_clock()
        clock.unix_timestamp = unix_seconds
        self.vm.set_clock(clock)

    def advance(self, seconds: int = 0, slots: int = 0) -> None:
        """Let time pass."""
        if slots:
            self.vm.warp_to_slot(self.slot + slots)
        self.set_time(self.time + seconds)

    # ---- transactions ----

    def _send(self, instructions: Sequence[Instruction], signers: Sequence[Keypair], fee_payer: Keypair | None,
              lookup_tables: Sequence[LookupTable], simulate: bool) -> Receipt:
        if self.attacker is not None and not simulate:
            self.attacker.attack(instructions=instructions, signers=signers, fee_payer=fee_payer,
                                 lookup_tables=lookup_tables)
        return super()._send(instructions=instructions, signers=signers, fee_payer=fee_payer,
                             lookup_tables=lookup_tables, simulate=simulate)

    def latest_blockhash(self) -> bytes:
        return bytes(self.vm.latest_blockhash())

    def _run(self, transaction: Transaction, simulate: bool) -> Outcome:
        sent = transaction.to_solders()
        result = self.vm.simulate_transaction(sent) if simulate else self.vm.send_transaction(sent)
        # Allows sending the same transaction again.
        self.vm.expire_blockhash()
        meta = result if not isinstance(result, (FailedTransactionMetadata, SimulatedTransactionInfo)) else result.meta()
        returned = bytes(meta.return_data().data)
        error: str | None = None
        code: int | None = None
        if isinstance(result, FailedTransactionMetadata):
            failure: Any = result.err()
            inner: Any = getattr(failure, "err", failure)
            code = getattr(inner, "code", None)
            error = "the program failed" if code is not None else explain(_name(inner))
        return Outcome(logs=list(meta.logs()), units=meta.compute_units_consumed(), fee=meta.fee(), returned=returned,
                       error=error, code=code)

    # ---- programs ----

    def deploy(self, path: str | Path, address: AddressLike | None = None) -> Address:
        """Put a compiled program (``.so``) on the chain."""
        target = to_address(address) if address is not None else Keypair().address
        self._code = Path(path).read_bytes()
        self.vm.add_program(program_id=Pubkey(bytes(target)), program_bytes=self._code)
        return target

    def become_program(self, address: AddressLike) -> None:
        """Deploy a program at the address of a wallet, which keeps its
        lamports. Its owner can do this at any time, to block payments to it:
        test that nobody else loses something then. Load a program first."""
        if self._code is None:
            raise ValueError("load a program first: its code is used for the new one")
        lamports = self.balance(address)
        self.vm.add_program(program_id=_pubkey(address), program_bytes=self._code)
        account = self.account(address)
        assert account is not None
        self.set_account(address=address, account=replace(account, lamports=max(lamports, account.lamports)))

    def _deploy_source(self, path: Path, address: Address | None) -> tuple[dict[str, Any], Address]:
        from ..compiler.build import build, output_folder
        from ..compiler.frontend import compile_file
        from ..compiler.idl import generate_idl

        program = compile_file(path)
        result = build(program=program, out=output_folder(path))
        deployed = self.deploy(path=result.so_path, address=address)
        return generate_idl(program=program, address=str(deployed)), deployed


def _pubkey(address: AddressLike) -> Pubkey:
    return Pubkey(bytes(to_address(address)))


def _info(account: Account) -> AccountInfo:
    return AccountInfo(lamports=account.lamports, owner=Address(bytes(account.owner)), data=bytes(account.data),
                       executable=account.executable)


def _name(failure: object) -> str:
    """``InstructionErrorFieldless.MissingRequiredSignature`` without the
    first part; for errors with details, the name of the class."""
    text = str(failure).rsplit(sep=".", maxsplit=1)[-1]
    return text if text.isidentifier() else type(failure).__name__.removeprefix("TransactionError")
