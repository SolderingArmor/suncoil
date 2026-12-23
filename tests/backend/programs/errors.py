"""``raise`` in programs, and the errors of calls."""

from suncoil import Address, Init, Mut, Payer, Seed, Signer, account, instruction, transfer_lamports, u64


@account
class Box:
    owner: Address
    count: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("box", self.owner)


def half(value: u64) -> u64:
    if value % 2 == 0:
        return value // 2
    raise ArithmeticError("odd")


@instruction
def make(owner: Payer, box: Init[Box]) -> None:
    box.owner = owner.key


@instruction
def put(owner: Signer, box: Mut[Box], count: u64) -> u64:
    if box.owner != owner.key:
        raise PermissionError("not yours")
    for i in range(count):
        if i == 9:
            raise ValueError("too many")
    box.count = half(count)
    return box.count


@instruction
def spend(owner: Mut[Signer], box: Mut[Box], amount: u64) -> None:
    box.count += 1
    transfer_lamports(source=owner, target=box, amount=amount)


@instruction
def spin(rounds: u64) -> None:
    print("hello")
    i: u64 = 0
    while i < rounds:
        i += 1
        print(i)
