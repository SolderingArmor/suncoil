"""Test program: Python names that are Rust keywords or primitive types."""

from suncoil import Init, Mut, Payer, Signer, account, instruction, u64


@account
class type:
    match: u64
    loop: bool
    u8: u64


@instruction
def new(self: Payer, impl: Init[type]) -> None:
    impl.loop = True


@instruction
def fn(s: Signer, impl: Mut[type], ref: u64) -> None:
    move = impl.match + ref
    impl.match = move
    impl.u8 = move * 2
    impl.loop = not impl.loop
