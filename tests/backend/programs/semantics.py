"""Test program: language semantics checked against Python in LiteSVM."""

from suncoil import Address, Init, Mut, Payer, Signer, account, instruction, require, i8, i64, u8, u64


@account
class Results:
    owner: Address
    wide: i64
    narrow: i8
    small: u8
    flag: bool
    last: u64


@instruction
def create(owner: Payer, results: Init[Results]) -> None:
    results.owner = owner.key


@instruction
def calc_i64(results: Mut[Results], op: u8, a: i64, b: i64) -> None:
    if op == 0:
        results.wide = a + b
    elif op == 1:
        results.wide = a - b
    elif op == 2:
        results.wide = a * b
    elif op == 3:
        results.wide = a // b
    elif op == 4:
        results.wide = a % b
    else:
        results.wide = -a


@instruction
def calc_i8(results: Mut[Results], op: u8, a: i8, b: i8) -> None:
    if op == 0:
        results.narrow = a + b
    elif op == 1:
        results.narrow = a - b
    elif op == 2:
        results.narrow = a * b
    elif op == 3:
        results.narrow = a // b
    elif op == 4:
        results.narrow = a % b
    else:
        results.narrow = -a


@instruction
def calc_u8(results: Mut[Results], op: u8, a: u8, b: u8) -> None:
    if op == 0:
        results.small = a + b
    elif op == 1:
        results.small = a - b
    elif op == 2:
        results.small = a * b
    elif op == 3:
        results.small = a // b
    else:
        results.small = a % b


@instruction
def convert(results: Mut[Results], v: i64) -> None:
    results.small = u8(v)
    results.wide = i64(results.small) * 2


@instruction
def logic(results: Mut[Results], a: u64, b: u64, f: bool) -> None:
    total: u64 = a if f else b
    results.flag = total > 100 and not f or a == b
    results.last = total


@instruction
def early_return(results: Mut[Results], x: u64) -> None:
    results.last = x
    if x > 10:
        return
    results.last = 0


@instruction
def guarded(owner: Signer, results: Mut[Results]) -> None:
    require(condition=results.owner == owner.key, message="not the owner")
    results.last += 1


@instruction
def copy(source: Results, target: Mut[Results]) -> None:
    target.last = source.last
