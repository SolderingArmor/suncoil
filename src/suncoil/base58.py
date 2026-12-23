"""Base58, the text form of Solana addresses."""

from __future__ import annotations

ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def encode(data: bytes) -> str:
    number = int.from_bytes(bytes=data, byteorder="big")
    digits = ""
    while number:
        number, digit = divmod(number, 58)
        digits = ALPHABET[digit] + digits
    leading_zeros = len(data) - len(data.lstrip(b"\0"))
    return "1" * leading_zeros + digits


def decode(text: str) -> bytes:
    """Raises ``ValueError`` if ``text`` is not Base58."""
    number = 0
    for character in text:
        digit = ALPHABET.find(character)
        if digit < 0:
            raise ValueError(f"`{character}` is not a Base58 character")
        number = number * 58 + digit
    leading_zeros = len(text) - len(text.lstrip("1"))
    return bytes(leading_zeros) + number.to_bytes(length=(number.bit_length() + 7) // 8, byteorder="big")


def decode_address(text: str) -> bytes:
    """Decodes a 32-byte address. Raises ``ValueError`` if it is not one."""
    data = decode(text)
    if len(data) != 32:
        raise ValueError(f"an address has 32 bytes, this text has {len(data)}")
    return data
