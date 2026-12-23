"""Keccak-256, as ``keccak256`` in programs and on Ethereum. Python's
``hashlib.sha3_256`` is the later standard, which gives other hashes."""

from __future__ import annotations

_LANES = 25
_LANE_MASK = (1 << 64) - 1
_BLOCK = 136  # bytes per round of input, for a hash of 32 bytes
_ROTATIONS = (1, 3, 6, 10, 15, 21, 28, 36, 45, 55, 2, 14, 27, 41, 56, 8, 25, 43, 62, 18, 39, 61, 20, 44)
_ORDER = (10, 7, 11, 17, 18, 3, 5, 16, 8, 21, 24, 4, 15, 23, 19, 13, 12, 2, 20, 14, 22, 9, 6, 1)


def _round_constants() -> list[int]:
    """The 24 constants, from a shift register of 8 bits as in the standard."""
    constants: list[int] = []
    register = 1
    for _ in range(24):
        constant = 0
        for power in range(7):
            if register & 1:
                constant |= 1 << ((1 << power) - 1)
            register <<= 1
            if register & 0x100:
                register ^= 0x171
        constants.append(constant)
    return constants


_CONSTANTS = _round_constants()


def _rotated(lane: int, count: int) -> int:
    return (lane << count | lane >> (64 - count)) & _LANE_MASK


def _permute(state: list[int]) -> None:
    """Mixes the 25 numbers of the state: 24 rounds of Keccak-f[1600]."""
    for constant in _CONSTANTS:
        parities = [state[x] ^ state[x + 5] ^ state[x + 10] ^ state[x + 15] ^ state[x + 20] for x in range(5)]
        for i in range(_LANES):
            state[i] ^= parities[(i + 4) % 5] ^ _rotated(lane=parities[(i + 1) % 5], count=1)
        moving = state[1]
        for position, count in zip(_ORDER, _ROTATIONS):
            state[position], moving = _rotated(lane=moving, count=count), state[position]
        for y in range(0, _LANES, 5):
            row = state[y:y + 5]
            for x in range(5):
                state[y + x] = row[x] ^ (~row[(x + 1) % 5] & row[(x + 2) % 5])
        state[0] ^= constant


def keccak256(*parts: bytes) -> bytes:
    """The Keccak-256 hash of all parts together, like ``keccak256(...)`` in a
    program for bytes. Numbers have to be converted before:
    ``number.to_bytes(8, "little")`` for a ``u64``."""
    message = bytearray(b"".join(parts))
    message.append(1)
    message.extend(bytes(-len(message) % _BLOCK))
    message[-1] |= 0x80
    state = [0] * _LANES
    for start in range(0, len(message), _BLOCK):
        for i in range(_BLOCK // 8):
            place = start + i * 8
            state[i] ^= int.from_bytes(bytes=message[place:place + 8], byteorder="little")
        _permute(state)
    return b"".join(lane.to_bytes(length=8, byteorder="little") for lane in state[:4])
