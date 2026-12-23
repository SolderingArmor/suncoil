"""Errors of clusters, without a cluster: its answers are made up here."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from suncoil import base58
from suncoil.client import (
    Cluster, Keypair, LocalChain, RpcError, TransactionExpired, TransactionFailed, sol, transfer,
)
from suncoil.project import ProjectError


class FakeCluster(Cluster):
    """Answers with ``answers[method]``: a value, an error, or a list of
    them, of which the last one stays."""

    def __init__(self, **answers: Any) -> None:
        super().__init__(url="http://localhost:1", payer=Keypair())
        self.asked: list[str] = []
        self.answers = {"getLatestBlockhash": {"value": {"blockhash": base58.encode(bytes(32))}},
                        "getBlockHeight": 100, "sendTransaction": base58.encode(bytes(64)), **answers}

    def request(self, method: str, *params: Any) -> Any:
        self.asked.append(method)
        answer = self.answers[method]
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def pay(self) -> None:
        assert self.payer is not None
        self.send(transfer(source=self.payer, target=Keypair(), lamports=1))


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Time passes only when somebody sleeps."""
    clock = [0.0]
    monkeypatch.setattr(target=time, name="monotonic", value=lambda: clock[0])
    monkeypatch.setattr(target=time, name="sleep", value=lambda seconds: clock.__setitem__(0, clock[0] + seconds))


CONFIRMED = {"value": [{"confirmationStatus": "confirmed"}]}
UNKNOWN = {"value": [None]}
DONE = {"meta": {"err": None, "fee": 5000}}


def test_lost_transaction_expires() -> None:
    cluster = FakeCluster(getSignatureStatuses=UNKNOWN, getBlockHeight=[100, 251])
    with pytest.raises(expected_exception=TransactionExpired, match="did not run, you can send it again") as failure:
        cluster.pay()
    assert failure.value.signature is None


def test_transaction_in_the_last_block() -> None:
    """It is found when asking once more, so it is not reported as expired."""
    cluster = FakeCluster(getSignatureStatuses=[UNKNOWN, CONFIRMED], getBlockHeight=[100, 251], getTransaction=DONE)
    cluster.pay()


def test_unknown_result() -> None:
    """Sending it again could pay twice."""
    cluster = FakeCluster(getSignatureStatuses=UNKNOWN)
    with pytest.raises(expected_exception=RpcError,
                       match="It may have run: look it up before you send it again") as failure:
        cluster.pay()
    assert failure.value.signature is not None
    assert not isinstance(failure.value, TransactionExpired)
    assert cluster.asked.count("sendTransaction") > 10, "sends the same transaction again meanwhile"


def test_no_answer_to_sending() -> None:
    cluster = FakeCluster(sendTransaction=RpcError("connection lost"))
    with pytest.raises(expected_exception=RpcError, match="connection lost. It may have run") as failure:
        cluster.pay()
    assert failure.value.signature is not None


def test_interruption_while_waiting() -> None:
    cluster = FakeCluster(getSignatureStatuses=[RpcError("connection lost"), CONFIRMED], getTransaction=DONE)
    cluster.pay()


@pytest.mark.parametrize(argnames="reason, text", argvalues=[
    ("AccountNotFound", "the wallet that pays the fee has no SOL"),
    ({"InsufficientFundsForRent": {"account_index": 0}}, "less SOL than the rent"),
    ({"InstructionError": [0, "ProgramFailedToComplete"]}, "needs more compute units"),
    ({"InstructionError": [0, {"Custom": 7}]}, r"the program failed \(error 7\)"),
    ({"InstructionError": [0, "InvalidAccountData"]}, "invalid account data"),
])
def test_rejected(reason: object, text: str) -> None:
    cluster = FakeCluster(sendTransaction=RpcError(message="simulation failed", code=-32002,
                                                   data={"err": reason, "logs": []}))
    with pytest.raises(expected_exception=TransactionFailed, match=text):
        cluster.pay()


def test_wrong_cluster() -> None:
    with pytest.raises(expected_exception=ValueError, match="unknown cluster 'devnett': use localhost, devnet"):
        Cluster("devnett")


def test_amounts() -> None:
    for wrong in ("abc", "nan", "inf", "0.0000000001"):
        with pytest.raises(ValueError):
            sol(wrong)


def test_broken_keypair_files_stay_secret(tmp_path: Path) -> None:
    path = tmp_path / "id.json"
    for content in ("[1, 2]", "[123456", '"secret"', "[999]"):
        path.write_text(content)
        with pytest.raises(expected_exception=ValueError, match="is not a keypair file") as failure:
            Keypair.load(path)
        assert "secret" not in str(failure.value) and "123456" not in str(failure.value)


def test_wrong_idl(tmp_path: Path, chain: LocalChain) -> None:
    path = tmp_path / "x.json"
    path.write_text(json.dumps({"name": "old"}))
    with pytest.raises(expected_exception=ProjectError, match="is not an IDL"):
        chain.load(path)
