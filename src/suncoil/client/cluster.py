"""``Cluster``: a real chain, over JSON-RPC."""

from __future__ import annotations

import base64
import contextlib
import http.client
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import base58
from ..address import Address
from ..addresses import CLOCK_SYSVAR
from .chain import AccountInfo, Chain, Outcome, explain
from .keys import AddressLike, Keypair, Signature, to_address
from .transactions import Transaction

URLS = {
    "localhost": "http://127.0.0.1:8899",
    "devnet": "https://api.devnet.solana.com",
    "testnet": "https://api.testnet.solana.com",
    "mainnet": "https://api.mainnet-beta.solana.com",
}
_TOO_MANY_REQUESTS = 429
_SECONDS_BETWEEN_SENDING = 2


class RpcError(Exception):
    """The cluster could not answer a request.

    ``signature`` is set if a transaction was sent and its result is not
    known: it may have run. Look it up before you send it again."""

    def __init__(self, message: str, code: int | None = None, data: Any = None,
                 signature: Signature | None = None) -> None:
        super().__init__(message)
        self.signature = signature
        self.code = code
        self.data = data


class TransactionExpired(RpcError):
    """A transaction was not taken into a block in time, and never will be.
    It is safe to create it again."""


class Cluster(Chain):
    """A cluster by name (``"devnet"``, ``"testnet"``, ``"mainnet"``,
    ``"localhost"``) or RPC address. ``payer`` pays the transaction fees::

        cluster = Cluster("devnet", payer=Keypair.load())
    """

    def __init__(self, url: str = "localhost", payer: Keypair | None = None, commitment: str = "confirmed",
                 timeout: float = 60) -> None:
        super().__init__(payer)
        if url not in URLS and "://" not in url:
            raise ValueError(f"unknown cluster {url!r}: use {', '.join(URLS)} or the URL of an RPC server")
        self.url = URLS.get(url, url)
        self.commitment = commitment
        self.timeout = timeout
        self._rent: dict[int, int] = {}

    def request(self, method: str, *params: Any) -> Any:
        """Any call of Solana's JSON-RPC interface; gives its ``result``."""
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        request = urllib.request.Request(url=self.url, data=body,
                                         headers={"Content-Type": "application/json", "User-Agent": "suncoil"})
        for wait in (1, 2, 4, 8, None):
            try:
                with urllib.request.urlopen(url=request, timeout=self.timeout) as response:
                    answer = json.load(response)
                break
            except urllib.error.HTTPError as error:
                if error.code != _TOO_MANY_REQUESTS or wait is None:
                    raise RpcError(f"{method}: {self.url} answered {error.code} {error.reason}") from None
                time.sleep(wait)
            except json.JSONDecodeError:
                raise RpcError(f"{method}: {self.url} is not a Solana RPC server") from None
            except (OSError, http.client.HTTPException) as error:
                raise RpcError(f"{method}: cannot reach {self.url}: {getattr(error, 'reason', error)}") from None
        if "error" in answer:
            problem = answer["error"]
            raise RpcError(message=f"{method}: {problem.get('message')}", code=problem.get("code"),
                           data=problem.get("data"))
        return answer["result"]

    # ---- accounts ----

    def _options(self, **more: Any) -> dict[str, Any]:
        return {"commitment": self.commitment, **more}

    def account(self, address: AddressLike) -> AccountInfo | None:
        value = self.request("getAccountInfo", str(to_address(address)), self._options(encoding="base64"))["value"]
        return _info(value) if value is not None else None

    def program_accounts(self, program: AddressLike) -> dict[Address, AccountInfo]:
        found = self.request("getProgramAccounts", str(to_address(program)), self._options(encoding="base64"))
        return {Address(entry["pubkey"]): _info(entry["account"]) for entry in found}

    def minimum_balance(self, size: int) -> int:
        if size not in self._rent:
            self._rent[size] = self.request("getMinimumBalanceForRentExemption", size)
        return self._rent[size]

    def airdrop(self, address: AddressLike, lamports: int) -> None:
        signature = self.request("requestAirdrop", str(to_address(address)), lamports, self._options())
        self._wait(signature=signature, last_block=None)

    @property
    def time(self) -> int:
        clock = self.account(CLOCK_SYSVAR)
        assert clock is not None
        return int.from_bytes(bytes=clock.data[32:40], byteorder="little", signed=True)

    @property
    def slot(self) -> int:
        return int(self.request("getSlot", self._options()))

    # ---- transactions ----

    def latest_blockhash(self) -> bytes:
        return base58.decode(self.request("getLatestBlockhash", self._options())["value"]["blockhash"])

    def _run(self, transaction: Transaction, simulate: bool) -> Outcome:
        encoded = base64.b64encode(bytes(transaction)).decode()
        if simulate:
            options = self._options(encoding="base64", sigVerify=True)
            return _outcome(meta=self.request("simulateTransaction", encoded, options)["value"], logs="logs",
                            units="unitsConsumed")
        height = self.request("getBlockHeight", self._options())
        try:
            options = {"encoding": "base64", "preflightCommitment": self.commitment}
            signature = self.request("sendTransaction", encoded, options)
        except RpcError as error:
            # The cluster simulates first, and reports a failure this way.
            if isinstance(error.data, dict) and error.data.get("err") is not None:
                return _outcome(meta=error.data, logs="logs", units="unitsConsumed")
            if error.code is None:  # no answer, so it may have arrived
                raise _unknown_result(signature=transaction.signature, reason=str(error)) from None
            raise
        again = {"encoding": "base64", "skipPreflight": True}
        # A blockhash is valid for 150 blocks.
        self._wait(signature=signature, last_block=height + 150,
                   send_again=lambda: self.request("sendTransaction", encoded, again))
        options = self._options(encoding="base64", maxSupportedTransactionVersion=0)
        for _ in range(20):
            found = self.request("getTransaction", signature, options)
            if found is not None:
                return _outcome(meta=found["meta"], logs="logMessages", units="computeUnitsConsumed")
            time.sleep(0.5)
        raise _unknown_result(signature=transaction.signature,
                              reason="it is in a block, but the server does not have it yet")

    def _wait(self, signature: str, last_block: int | None, send_again: Callable[[], object] | None = None) -> None:
        """Wait until the transaction is in a block, or cannot be any more.
        Clusters can lose transactions, so it is sent again meanwhile; it
        still runs only once."""
        next_sending = time.monotonic() + _SECONDS_BETWEEN_SENDING
        deadline = time.monotonic() + max(self.timeout, 90)
        reached = ("confirmed", "finalized") if self.commitment != "finalized" else ("finalized",)
        is_expired = False
        while time.monotonic() < deadline:
            try:
                status = self.request("getSignatureStatuses", [signature])["value"][0]
                was_expired, is_expired = is_expired, status is None and last_block is not None and (
                    self.request("getBlockHeight", {"commitment": "finalized"}) > last_block)
            except RpcError:  # a short interruption; the transaction is on its way
                time.sleep(1)
                continue
            if status is not None and status["confirmationStatus"] in reached:
                return
            # Only after asking twice: the transaction may have run in the
            # last block that allowed it.
            if status is None and was_expired:
                raise TransactionExpired(f"transaction {signature} expired: it did not run, you can send it again")
            if status is None and send_again is not None and time.monotonic() > next_sending:
                with contextlib.suppress(RpcError):  # the status decides, not this
                    send_again()
                next_sending = time.monotonic() + _SECONDS_BETWEEN_SENDING
            time.sleep(0.4)
        raise _unknown_result(signature=Signature(signature), reason="it was not confirmed in time")

    # ---- programs ----

    def _deploy_source(self, path: Path, address: Address | None) -> tuple[dict[str, Any], Address]:
        from ..compiler.frontend import compile_file
        from ..compiler.idl import generate_idl
        from ..project import program_address

        program = compile_file(path)
        deployed = address or program_address(path)
        if deployed is None:
            raise ValueError(f"the address of {path.name} is not known: pass `address=...`, or run `suncoil deploy` first")
        return generate_idl(program=program, address=str(deployed)), deployed


def _unknown_result(signature: Signature, reason: str) -> RpcError:
    return RpcError(
        message=f"the result of transaction {signature} is not known: {reason}. It may have run: look it up "
                "before you send it again", signature=signature)


def _info(value: dict[str, Any]) -> AccountInfo:
    data = base64.b64decode(value["data"][0])
    return AccountInfo(lamports=value["lamports"], owner=Address(value["owner"]), data=data,
                       executable=value["executable"])


def _outcome(meta: dict[str, Any], logs: str, units: str) -> Outcome:
    returned = base64.b64decode(meta["returnData"]["data"][0]) if meta.get("returnData") else b""
    failure = meta.get("err")
    error: str | None = None
    code: int | None = None
    if failure is not None:
        # {"InsufficientFundsForRent": {"account_index": 0}}: the name is what counts.
        error = explain(failure if isinstance(failure, str) else next(iter(failure)))
        if isinstance(failure, dict) and "InstructionError" in failure:
            _, reason = failure["InstructionError"]
            code = reason.get("Custom") if isinstance(reason, dict) else None
            error = "the program failed" if code is not None else explain(reason if isinstance(reason, str) else next(iter(reason)))
    return Outcome(logs=meta.get(logs) or [], units=meta.get(units) or 0, fee=meta.get("fee") or 0, returned=returned,
                   error=error, code=code)
