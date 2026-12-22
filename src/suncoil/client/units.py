"""SOL and lamports."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

LAMPORTS_PER_SOL = 1_000_000_000
"""1 SOL is 1,000,000,000 lamports."""


def sol(amount: int | float | str | Decimal) -> int:
    """SOL as lamports: ``sol(1.5)`` is 1500000000."""
    try:
        lamports = Decimal(str(amount)) * LAMPORTS_PER_SOL
    except InvalidOperation:
        raise ValueError(f"{amount!r} is not a number") from None
    if not lamports.is_finite() or lamports != int(lamports):
        raise ValueError(f"{amount} SOL is not a whole number of lamports")
    return int(lamports)


def to_sol(lamports: int) -> Decimal:
    """Lamports as an exact amount of SOL."""
    return Decimal(lamports) / LAMPORTS_PER_SOL
