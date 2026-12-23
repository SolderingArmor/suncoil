"""A counter that only its authority can increment."""

from suncoil import Address, Init, Mut, Payer, Signer, account, instruction, require, u64


@account
class Counter:
    authority: Address
    count: u64


@instruction
def initialize(authority: Payer, counter: Init[Counter]) -> None:
    counter.authority = authority.key
    counter.count = 0


@instruction
def increment(authority: Signer, counter: Mut[Counter], amount: u64) -> None:
    require(condition=counter.authority == authority.key, message="only the authority can increment")
    counter.count += amount
