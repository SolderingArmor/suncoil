"""Test program: calls to other programs, raw data, events, logs, time."""

from enum import Enum
from typing import Annotated

from calls_shared import FEE, Settings, double

from suncoil import (
    Address, AnyAccount, At, Init, Max, Mut, Payer, Program, Seed, Signer, account, address_of, current_epoch,
    current_slot, discriminator, emit, event, instruction, invoke, keccak256, now, raw, read, readonly, require,
    resize, returned_value, rust, struct, u8, u32, u64, i64, write,
)
from suncoil.addresses import MEMO_PROGRAM, SYSTEM_PROGRAM


class Mood(Enum):
    CALM = 0
    WILD = 1


@event
class Happened:
    who: Address
    amount: u64
    mood: Mood
    note: Annotated[str, Max(16)]


@struct
class Header:
    magic: u32
    count: u64


@account
class State:
    owner: Address
    value: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("state", self.owner)


@rust("calls_native.rs")
def integer_root(value: u64) -> u64:
    raise NotImplementedError


@instruction
def setup(owner: Payer, state: Init[State], settings: Init[Settings]) -> None:
    state.owner = owner.key
    state.value = double(FEE)
    settings.fee = FEE


@instruction
def report(who: Signer, amount: u64, mood: Mood) -> None:
    emit(Happened(who=who.key, amount=amount, mood=mood, note="hello"))
    print("amount", amount, f"mood={mood} big={amount > 5}")
    print(who.key)


@instruction
def clock() -> i64:
    require(condition=current_slot() > 0 or current_epoch() == 0, message="no clock")
    return now()


@instruction
def root(value: u64) -> u64:
    return integer_root(value)


@instruction
def pay_by_invoke(source: Mut[Signer], target: Mut[AnyAccount], system: Annotated[Program, At(SYSTEM_PROGRAM)],
                  amount: u64) -> None:
    invoke(program=system, accounts=[source, target], data=(u32(2), amount))


@instruction
def say(memo: Annotated[Program, At(MEMO_PROGRAM)], text: Annotated[str, Max(32)], signers: list[AnyAccount]) -> None:
    invoke(program=memo, accounts=[*signers], data=raw(text))


@instruction
def pot_by_invoke(player: Signer, pot: Mut[AnyAccount], target: Mut[AnyAccount], system: Program, amount: u64) -> None:
    invoke(program=system, accounts=[pot, target], data=(u32(2), amount), authority=pot, seeds=("pot", player.key))


@instruction
def bump(owner: Signer, state: Mut[State], amount: u64) -> u64:
    require(condition=state.owner == owner.key, message="not yours")
    state.value += amount
    return state.value


@instruction
def call_myself(owner: Signer, state: Mut[State], me: Program, amount: u64) -> None:
    state.value += 1
    invoke(program=me, accounts=[owner, state], data=(discriminator("global:bump"), amount))
    require(condition=returned_value(program=me, type=u64) == state.value, message="sees the change made by the call")
    state.value += 1


@instruction
def needs_signature(authority: Signer) -> None:
    print("signed by", authority.key)


@instruction
def sign_as_state(state: State, me: Program) -> None:
    invoke(program=me, accounts=[readonly(state)], data=discriminator("global:needs_signature"), authority=state)


@instruction
def raw_data(payer: Payer, buffer: Mut[AnyAccount], count: u64) -> u64:
    write(account=buffer, offset=0, value=Header(magic=7, count=count))
    resize(account=buffer, size=20)
    write(account=buffer, offset=12, value=count + 1)
    header = read(account=buffer, offset=0, type=Header)
    require(condition=header.magic == 7 and header.count == count, message="header")
    return read(account=buffer, offset=12, type=u64)


@instruction
def write_several(buffer: Mut[AnyAccount], text: Annotated[str, Max(32)]) -> None:
    write(account=buffer, offset=1, value=(u8(7), raw(text), text, raw(b"\xff"), Header(magic=1, count=2)))


@instruction
def read_outside(buffer: AnyAccount, offset: u64) -> u8:
    return read(account=buffer, offset=offset, type=u8)


@instruction
def eth_hash(text: Annotated[str, Max(32)]) -> Annotated[bytes, Max(32)]:
    digest = keccak256(text)
    out: Annotated[bytes, Max(32)] = b""
    for byte in digest:
        out += bytes([byte])
    return out
