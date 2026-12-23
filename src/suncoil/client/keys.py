"""Keypairs and signatures."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Protocol, Union

from solders.keypair import Keypair as _Keypair
from solders.pubkey import Pubkey
from solders.signature import Signature as _Signature

from .. import base58
from ..address import Address

DEFAULT_PATH = Path.home() / ".config" / "solana" / "id.json"
"""Where the Solana CLI keeps the default keypair."""


class Signature(bytes):
    """A 64-byte signature. A transaction is known by its first one."""

    def __new__(cls, value: str | bytes) -> Signature:
        data = base58.decode(value) if isinstance(value, str) else bytes(value)
        if len(data) != 64:
            raise ValueError(f"a signature has 64 bytes, not {len(data)}")
        return super().__new__(cls, data)

    def __str__(self) -> str:
        return base58.encode(self)

    def __repr__(self) -> str:
        return f'Signature("{self}")'

    def verify(self, address: Address, message: bytes) -> bool:
        """True if the keypair of ``address`` signed ``message``."""
        return _Signature.from_bytes(bytes(self)).verify(pubkey=Pubkey(bytes(address)), message_bytes=message)


class Keypair:
    """An address and the secret key that signs for it.

    ``Keypair()`` creates a new one. Its text form never shows the secret."""

    def __init__(self, secret: bytes | None = None) -> None:
        """``secret``: a 32-byte seed, or the 64 bytes of a keypair file."""
        if secret is None:
            self._keypair = _Keypair()
        elif len(secret) == 32:
            self._keypair = _Keypair.from_seed(secret)
        elif len(secret) == 64:
            self._keypair = _Keypair.from_bytes(secret)
        else:
            raise ValueError(f"a secret key has 32 or 64 bytes, not {len(secret)}")
        self.address = Address(bytes(self._keypair.pubkey()))

    @classmethod
    def load(cls, path: str | Path = DEFAULT_PATH) -> Keypair:
        """Read a keypair file of the Solana CLI, by default your own."""
        try:
            return cls(bytes(json.loads(Path(path).expanduser().read_text(encoding="utf-8"))))
        except (ValueError, TypeError):  # without the reason, which could show parts of the key
            raise ValueError(f"{path} is not a keypair file of the Solana CLI") from None

    @classmethod
    def from_base58(cls, text: str) -> Keypair:
        """Read a secret key as wallets export it."""
        return cls(base58.decode(text))

    def save(self, path: str | Path) -> None:
        """Write a keypair file that only you can read. An existing file is
        never overwritten: a lost key cannot be restored."""
        target = Path(path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path=target, flags=os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode=0o600)
        with os.fdopen(fd=descriptor, mode="w", encoding="utf-8") as file:
            json.dump(obj=list(self.secret), fp=file)

    @property
    def secret(self) -> bytes:
        """The 64 bytes of the keypair. Whoever has them controls the address."""
        return bytes(self._keypair)

    @property
    def public_key(self) -> Address:
        """The same as ``address``."""
        return self.address

    def sign(self, message: bytes) -> Signature:
        """Sign any bytes. Never sign what you do not understand: it could be
        a transaction."""
        return Signature(bytes(self._keypair.sign_message(message)))

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Keypair) and self.address == other.address

    def __hash__(self) -> int:
        return hash(self.address)

    def __repr__(self) -> str:
        return f"<Keypair {self.address}>"


class HasAddress(Protocol):
    """Anything with an address, such as a keypair or a program."""

    @property
    def address(self) -> Address: ...


AddressLike = Union[Address, HasAddress, str]
"""What functions accept as an address."""


def to_address(value: object, what: str = "") -> Address:
    """The address of anything that has one. ``what`` names it in errors."""
    if isinstance(value, Address):
        return value
    prefix = f"{what}: " if what else ""
    if isinstance(value, (str, bytes)):
        try:
            return Address(value)
        except ValueError as error:
            raise ValueError(f"{prefix}not a Solana address: {error}") from None
    address = getattr(value, "address", None)
    if isinstance(address, Address):
        return address
    raise TypeError(f"{prefix}expected an address or keypair, not {value!r}")
