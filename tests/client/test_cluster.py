"""``suncoil deploy`` and ``Cluster`` against a real validator on this
computer (``solana-test-validator``)."""

from __future__ import annotations

import socket
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from suncoil.client import Cluster, Instruction, Keypair, Program, RpcError, TransactionFailed, sol
from suncoil.compiler.build import find_cargo_build_sbf, find_tool
from suncoil.compiler.cli import main
from suncoil.compiler.new import create

VALIDATOR = find_tool("solana-test-validator")
pytestmark = pytest.mark.skipif(condition=VALIDATOR is None or find_cargo_build_sbf() is None,
                                reason="Solana CLI not installed")


def free_port() -> int:
    """A port with a free one after it, which the validator uses too."""
    while True:
        with socket.socket() as first, socket.socket() as second:
            first.bind(("127.0.0.1", 0))
            port: int = first.getsockname()[1]
            try:
                second.bind(("127.0.0.1", port + 1))
            except OSError:
                continue
            return port


@pytest.fixture(scope="module")
def cluster(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Cluster]:
    assert VALIDATOR is not None
    folder = tmp_path_factory.mktemp("validator")
    rpc_port = free_port()
    log = (folder / "output.txt").open("w")
    process = subprocess.Popen(
        args=[VALIDATOR, "--ledger", str(folder / "ledger"), "--rpc-port", str(rpc_port), "--faucet-port",
              str(free_port()), "--gossip-port", str(free_port()), "--quiet"], stdout=log, stderr=log)
    chain = Cluster(f"http://127.0.0.1:{rpc_port}")
    try:
        for _ in range(120):
            try:
                if chain.request("getHealth") == "ok" and chain.slot > 0:
                    break
            except RpcError:
                pass  # not started yet
            time.sleep(0.25)
        else:
            pytest.fail((folder / "output.txt").read_text())
        chain.payer = chain.wallet(sol(50))
        yield chain
    finally:
        process.terminate()
        process.wait(timeout=20)
        log.close()


@pytest.fixture(scope="module")
def project(cluster: Cluster, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A new project, deployed."""
    folder = create(name="bank", template="vault", parent=tmp_path_factory.mktemp("projects"))
    assert cluster.payer is not None
    cluster.payer.save(folder / "keys" / "payer-keypair.json")
    assert deploy(project=folder, cluster=cluster) == 0
    return folder


def deploy(project: Path, cluster: Cluster) -> int:
    return main(["deploy", str(project / "bank.py"), "--cluster", cluster.url, "--keypair",
                 str(project / "keys/payer-keypair.json")])


@pytest.fixture(scope="module")
def bank(cluster: Cluster, project: Path) -> Program:
    return cluster.load(project / "bank.py")


def test_program_on_a_cluster(cluster: Cluster, bank: Program) -> None:
    alice, mallory = cluster.wallet(sol(5)), cluster.wallet(sol(1))
    bank.open(owner=alice)
    receipt = bank.deposit(owner=alice, amount=sol(2))
    assert receipt.units > 0 and receipt.fee > 0 and receipt.logs
    vault = bank.Vault.address(owner=alice)
    assert bank.Vault.get(owner=alice).balance == sol(2)
    assert list(bank.Vault.all()) == [vault]
    with pytest.raises(expected_exception=TransactionFailed, match="not your vault") as caught:
        bank.withdraw(owner=mallory, vault=vault, amount=1)
    assert (caught.value.code, caught.value.place) == (6000, "bank.py:32")
    assert bank.withdraw.simulate(owner=alice, amount=1).units > 0
    assert bank.Vault.get(owner=alice).balance == sol(2)


def test_several_instructions_at_once(cluster: Cluster, bank: Program) -> None:
    alice = cluster.wallet(sol(5))
    steps: list[Instruction] = [bank.open.instruction(owner=alice), bank.deposit.instruction(owner=alice, amount=7)]
    cluster.send(*steps, signers=[alice])
    assert bank.Vault.get(owner=alice).balance == 7


def test_tokens_on_a_cluster(cluster: Cluster) -> None:
    alice = cluster.wallet(sol(2))
    mint = cluster.create_mint(authority=alice, decimals=0)
    cluster.mint_tokens(mint=mint, owner=alice, authority=alice, amount=10)
    cluster.transfer_tokens(mint=mint, source=alice, target=Keypair(), amount=4)
    assert cluster.token_balance(mint=mint, owner=alice) == 6
    assert abs(cluster.time - time.time()) < 60


def test_upgrade_keeps_address_and_data(cluster: Cluster, project: Path, bank: Program) -> None:
    alice = cluster.wallet(sol(5))
    bank.open(owner=alice)
    program = project / "bank.py"
    program.write_text(program.read_text().replace("vault.balance += amount", "vault.balance += amount * 2"))
    assert deploy(project=project, cluster=cluster) == 0
    upgraded = cluster.load(program)
    assert upgraded.address == bank.address
    upgraded.deposit(owner=alice, amount=1)
    assert upgraded.Vault.get(owner=alice).balance == 2


def test_errors(cluster: Cluster) -> None:
    with pytest.raises(expected_exception=RpcError, match="Method not found"):
        cluster.request("getNothing")
    with pytest.raises(expected_exception=RpcError, match="cannot reach"):
        Cluster(f"http://127.0.0.1:{free_port()}").slot
    with pytest.raises(expected_exception=TransactionFailed, match="insufficient lamports"):
        cluster.transfer(source=cluster.wallet(sol(1)), target=Keypair(), lamports=sol(3))
