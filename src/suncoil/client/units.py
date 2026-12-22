"""SOL and lamports."""

from __future__ import annotations

from decimal import Decimal

LAMPORTS_PER_SOL = 1_000_000_000


def sol(amount: int | float | str | Decimal) -> int:
    """SOL as lamports: ``sol(1.5)`` is 1500000000."""
    lamports = Decimal(str(amount)) * LAMPORTS_PER_SOL
    if lamports != int(lamports):
        raise ValueError(f"{amount} SOL is not a whole number of lamports")
    return int(lamports)


def to_sol(lamports: int) -> Decimal:
    """Lamports as an exact amount of SOL."""
    return Decimal(lamports) / LAMPORTS_PER_SOL
