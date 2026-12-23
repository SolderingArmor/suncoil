"""Test program: the order in which Python evaluates things. ``next()``
counts, so a changed order gives another result."""

from typing import Annotated

from suncoil import Exactly, Init, Max, Mut, Payer, account, instruction, struct, u64


@struct
class Pair:
    a: u64
    b: u64


@account
class State:
    n: u64
    grid: Annotated[list[Annotated[list[u64], Exactly(3)]], Exactly(3)]
    items: Annotated[list[u64], Exactly(3)]
    lists: Annotated[list[Annotated[list[u64], Max(3)]], Exactly(3)]
    kept: Annotated[list[u64], Max(8)]
    pairs: Annotated[list[Pair], Max(3)]

    def next(self) -> u64:
        self.n += 1
        return self.n - 1

    def last(self) -> u64:
        return self.items[2]


@instruction
def make(payer: Payer, state: Init[State]) -> None:
    state.items = [10, 20, 30]


@instruction
def write_grid(state: Mut[State]) -> None:
    state.grid[state.next()][state.next()] = 9


@instruction
def read_grid(state: Mut[State]) -> u64:
    state.grid[0][1] = 7
    state.grid[1][0] = 8
    return state.grid[state.next()][state.next()]


@instruction
def value_before_index(state: Mut[State]) -> None:
    state.items[state.n] = state.next() + 5


@instruction
def index_before_added(state: Mut[State]) -> None:
    state.items[state.n] += state.next() + 1


@instruction
def index_before_appended(state: Mut[State]) -> None:
    state.lists[state.n].append(state.next() + 5)
    state.lists[state.n] += [state.next(), state.next()]


@instruction
def short_circuit(state: Mut[State], flag: bool) -> bool:
    state.lists[0].append(4)
    return flag and state.lists[state.next()].pop() == 4


@instruction
def index_in_a_condition(state: Mut[State]) -> u64:
    state.lists[0] = [1, 1]
    state.lists[1] = [1, 1]
    count: u64 = 0
    while count < 2 and state.lists[state.next()].pop() == 1:
        count += 1
    if count == 5:
        count = 0
    elif state.lists[state.next() - 2].pop() == 1:
        count += 10
    return count


@instruction
def index_reads_the_list(state: Mut[State]) -> None:
    state.kept = [1, 2, 3]
    state.kept[len(state.kept) - 1] = 5
    state.kept[len(state.kept) - 2] += state.kept[len(state.kept) - 1]
    state.items[state.last() - 30] = state.items[state.items[1] - 19]
    state.pairs.append(Pair(a=1, b=2))
    state.pairs[len(state.pairs) - 1].b += 5


@instruction
def list_with_itself(state: Mut[State]) -> None:
    items: Annotated[list[u64], Max(8)] = [1, 2]
    items += items
    state.kept = items
    state.kept += state.kept


@instruction
def keywords_in_order(state: Mut[State]) -> None:
    state.pairs.append(Pair(a=state.next(), b=state.next()))
    state.pairs.append(Pair(b=7, a=state.next()))


def three_from(state: Mut[State]) -> Annotated[list[u64], Exactly(3)]:
    start = state.next() * 10
    return [start, start + 1, start + 2]


@instruction
def slice_after_its_list(state: Mut[State]) -> None:
    """The list, then the start, then the end."""
    state.kept = three_from(state)[state.next():state.next() + 1]
    state.lists[1] = [5, 6, 7]
    state.n = 1
    state.lists[0] = state.lists[state.next()][state.next() - 1:state.next()]
