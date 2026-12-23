"""Talk to Solana programs from Python: test them locally, call them on a
cluster, and work with keys, transactions and tokens.

    from suncoil.client import LocalChain

    chain = LocalChain()
    bank = chain.load("bank.py")
    alice = chain.wallet()
    bank.open(owner=alice)

``Cluster("devnet")`` has the same methods as ``LocalChain``.
"""

from __future__ import annotations

try:
    import solders as _solders  # noqa: F401  (signatures and the local chain)
except ImportError as error:
    raise ImportError('suncoil.client needs an extra package: uv add "suncoil[client]"') from error

from ..address import Address
from .chain import AccountInfo, Chain, Receipt, TransactionFailed
from .cluster import Cluster, RpcError, TransactionExpired
from .codec import Record
from .instructions import (
    AccountMeta, Instruction, compute_unit_limit, compute_unit_price, create_account, memo, signature_check,
    transfer,
)
from .keccak import keccak256
from .keys import Keypair, Signature
from .local import LocalChain
from .program import AccountType, Program
from .tokens import MintInfo, TokenAccountInfo, token_address
from .transactions import LookupTable, Transaction
from .units import LAMPORTS_PER_SOL, sol, to_sol

PublicKey = Address
"""Another name for ``Address``."""

__all__ = [
    "AccountInfo", "AccountMeta", "AccountType", "Address", "Chain", "Cluster", "Instruction", "Keypair",
    "LAMPORTS_PER_SOL", "LocalChain", "LookupTable", "MintInfo", "Program", "PublicKey", "Receipt", "Record",
    "RpcError", "Signature", "TokenAccountInfo", "Transaction", "TransactionExpired", "TransactionFailed",
    "compute_unit_limit", "compute_unit_price", "create_account", "keccak256", "memo", "signature_check", "sol", "to_sol", "token_address", "transfer",
]
