"""A loop with a division by a number that it does not change. The division
must stay behind the condition around it, because it fails if the number is 0."""

from typing import Annotated

from suncoil import Init, Max, Mut, Payer, account, instruction, mul_div, u8, u64


@account
class State:
    flag: bool
    count: u64
    numbers: Annotated[list[u64], Max(4)]
    text: Annotated[str, Max(60)]


@instruction
def create(user: Payer, state: Init[State], flag: bool) -> None:
    state.flag = flag
    state.count = 1
    state.numbers.append(1)


@instruction
def scale(state: Mut[State], x: u64) -> None:
    rounds: u8 = 0
    while rounds < 4:
        rounds += 1
        if state.flag:
            state.count *= mul_div(a=u64(2), b=u64(2), divisor=x)
        else:
            state.text += f"{state.numbers[0]}-{state.flag}"
