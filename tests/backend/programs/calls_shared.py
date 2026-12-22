"""Shared by the `calls` test program: constants, functions and accounts."""

from suncoil import Seed, account, u64

FEE: u64 = 21


@account
class Settings:
    fee: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("settings",)


def double(value: u64) -> u64:
    return value * 2
