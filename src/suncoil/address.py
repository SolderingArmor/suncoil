"""``Address``: a Solana address, also called a public key."""

from __future__ import annotations

import hashlib

from . import base58

MAX_SEEDS = 16
MAX_SEED_LENGTH = 32

# The curve of Solana's keys, ed25519: -x² + y² = 1 + D·x²·y² modulo P.
_P = 2**255 - 19
_D = -121665 * pow(base=121666, exp=-1, mod=_P) % _P


class Address(bytes):
    """A 32-byte Solana address (public key).

    Write it as text, ``Address("So11111111111111111111111111111111111111112")``;
    ``str(address)`` gives the text back."""

    def __new__(cls, value: str | bytes) -> Address:
        data = base58.decode_address(value) if isinstance(value, str) else bytes(value)
        if len(data) != 32:
            raise ValueError(f"an address has 32 bytes, not {len(data)}")
        return super().__new__(cls, data)

    def __str__(self) -> str:
        return base58.encode(self)

    def __repr__(self) -> str:
        return f'Address("{self}")'

    @property
    def is_on_curve(self) -> bool:
        """True if a keypair can exist for this address; program-derived
        addresses are never on the curve."""
        y = int.from_bytes(bytes=self, byteorder="little") & ((1 << 255) - 1)
        x_squared = (y * y - 1) * pow(base=_D * y * y + 1, exp=-1, mod=_P) % _P
        return x_squared == 0 or pow(base=x_squared, exp=(_P - 1) // 2, mod=_P) == 1

    @classmethod
    def derive(cls, program: Address, *seeds: str | bytes) -> Address:
        """The program-derived address (PDA) of ``seeds``."""
        return cls.derive_with_bump(program, *seeds)[0]

    @classmethod
    def derive_with_bump(cls, program: Address, *seeds: str | bytes) -> tuple[Address, int]:
        """The PDA of ``seeds``, and its canonical bump: the largest last
        seed that gives an address without a keypair."""
        encoded = [seed.encode() if isinstance(seed, str) else bytes(seed) for seed in seeds]
        if len(encoded) >= MAX_SEEDS:
            raise ValueError(f"at most {MAX_SEEDS - 1} seeds are possible")
        for seed in encoded:
            if len(seed) > MAX_SEED_LENGTH:
                raise ValueError(f"a seed has at most {MAX_SEED_LENGTH} bytes, not {len(seed)}")
        for bump in range(255, -1, -1):
            data = b"".join(encoded) + bytes([bump]) + program + b"ProgramDerivedAddress"
            address = cls(hashlib.sha256(data).digest())
            if not address.is_on_curve:
                return address, bump
        raise ValueError("no address exists for these seeds")
