"""Test program: Python names that mean something in Rust or in the generated
code, and characters that Rust rejects in comments: ‮."""

from suncoil import Init, Mut, Payer, Signer, account, instruction, struct, u64


@account
class type:
    match: u64
    loop: bool
    u8: u64


@struct
class rt:
    types: u64


@struct
class types:
    rt: rt


@struct
class Iterator:
    Option: u64


@struct
class Iterator_:
    Option_: types


@account
class Pool:
    fee: u64

    def fee_add(self) -> None:
        self.fee += 1


@account
class Pool_fee:
    fee: u64

    def add(self) -> None:
        self.fee += 10


@instruction
def pools(payer: Payer, a: Init[Pool], b: Init[Pool_fee]) -> None:
    a.fee_add()
    b.add()


@instruction
def structs(events: u64) -> u64:
    inner = Iterator_(Option_=types(rt=rt(types=events)))  # ‮ reversed
    return inner.Option_.rt.types + Iterator(Option=1).Option


@instruction
def new(self: Payer, impl: Init[type]) -> None:
    impl.loop = True


@instruction
def fn(s: Signer, impl: Mut[type], ref: u64) -> None:
    move = impl.match + ref
    impl.match = move
    impl.u8 = move * 2
    impl.loop = not impl.loop
