"""``suncoil deploy``: build a program and put it on a cluster."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from ..project import ensure_program_keypair, program_keypair_path
from .build import TOOLS_VERSION, BuildError, build, find_tool, output_folder
from .doctor import check_toolchain_once
from .frontend import compile_file

_MAINNET = "mainnet-beta"
_CLUSTERS = {"mainnet": _MAINNET, _MAINNET: _MAINNET, "devnet": "devnet", "testnet": "testnet",
             "localhost": "localhost"}
_SECONDS_UNTIL_ACTIVE = 2
"""A new version of a program runs from the slot after its deployment, and
in between the program cannot be called."""


def deploy(path: Path, cluster: str, payer: Path | None, confirmed: bool) -> int:
    """Deploy the program at ``path``, or upgrade it if it is there already."""
    solana = find_tool("solana")
    if solana is None:
        raise BuildError("`solana` not found: install the Solana CLI (https://solana.com/docs/intro/installation)")
    if cluster not in _CLUSTERS and "://" not in cluster:
        raise BuildError(f"unknown cluster `{cluster}`: use {', '.join(_CLUSTERS)} or the URL of an RPC server")
    program = compile_file(path)
    result = build(program=program, out=output_folder(path))
    check_toolchain_once(TOOLS_VERSION)
    keypair = program_keypair_path(path)
    is_new = not keypair.is_file()
    address = ensure_program_keypair(path)
    if is_new:
        print(f"created {keypair}: back it up, it decides the program's address")

    url = _CLUSTERS.get(cluster, cluster)
    is_mainnet = "mainnet" in url
    size = result.so_path.stat().st_size
    print(f"deploying {path.name} ({size:,} bytes) to {cluster} at {address}", flush=True)
    if is_mainnet and not confirmed and not _confirm():
        print("nothing was deployed")
        return 1
    command = [solana, "program", "deploy", str(result.so_path), "--program-id", str(keypair), "--url", url]
    if url == "localhost" or "127.0.0.1" in url:
        command.append("--use-rpc")  # a busy local validator loses what is sent to it directly
    if payer is not None:
        command += ["--keypair", str(payer.expanduser())]
    status = subprocess.run(command).returncode
    if status != 0:
        if url in ("devnet", "testnet", "localhost"):
            print(f"If the problem is missing SOL: solana airdrop 2 --url {url}", file=sys.stderr)
        return status
    time.sleep(_SECONDS_UNTIL_ACTIVE)
    if url in _CLUSTERS.values() and url != "localhost":
        suffix = "" if is_mainnet else f"?cluster={url}"
        print(f"https://explorer.solana.com/address/{address}{suffix}")
    return 0


def _confirm() -> bool:
    if not sys.stdin.isatty():
        raise BuildError("deploying to mainnet spends real SOL: add --yes to confirm")
    return input("This spends real SOL. Type `mainnet` to go on: ").strip() == "mainnet"
