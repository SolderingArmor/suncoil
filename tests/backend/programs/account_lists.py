"""Test program: lists of accounts with a type."""

from suncoil import (
    Address, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of, instruction, require,
    transfer_lamports, u64,
)


@account
class Box:
    owner: Address
    number: u64
    value: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("box", self.owner, self.number)

    def add(self, amount: u64) -> None:
        self.value += amount


@account
class Total:
    value: u64


@instruction
def create(owner: Payer, box: Init[Box], number: u64) -> None:
    box.owner = owner.key
    box.number = number


@instruction
def create_total(owner: Payer, total: Init[Total]) -> None:
    total.value = 0


def double(box: Mut[Box]) -> None:
    box.value *= 2


@instruction
def add(owner: Signer, total: Mut[Total], boxes: list[Mut[Box]], amount: u64, stop_at: u64) -> u64:
    """Leaves a round in every possible way."""
    seen: u64 = 0
    for i, box in enumerate(boxes):
        require(condition=box.owner == owner.key, message="not your box")
        box.add(amount)
        seen += 1
        if box.number == 1:
            continue
        if box.number == 2:
            double(box)
            for _ in range(5):
                box.value += 1
                if box.value > stop_at:
                    return i
        if box.number == 3:
            break
    total.value = seen
    return 1000


@instruction
def read(boxes: list[Box]) -> u64:
    total: u64 = 0
    for box in boxes:
        total += box.value
    for box in boxes:
        total += box.number * 1000
    return total


@instruction
def summary(boxes: list[Mut[Box]], limit: u64) -> u64:
    """Loops that are part of an expression."""
    is_large = any(box.value > limit for box in boxes)
    if all(box.number < 9 for box in boxes) and is_large:
        return max(box.value for box in boxes) * 100 + u64(sum(box.value > limit for box in boxes))
    return sum(box.value for box in boxes if box.number != 1)


@instruction
def collect(owner: Mut[Signer], boxes: list[Mut[Box]], amount: u64) -> None:
    for box in boxes:
        require(condition=box.owner == owner.key, message="not your box")
        box.value += 1
        transfer_lamports(source=box, target=owner, amount=amount)


@instruction
def balances(mint: Mint, accounts: list[TokenAccount]) -> u64:
    total: u64 = 0
    for tokens in accounts:
        require(condition=tokens.mint == mint.key, message="wrong mint")
        total += tokens.amount
    first = accounts[0]
    return total * 10 + first.amount


@instruction
def count_votes(owners: list[Signer]) -> u64:
    votes: u64 = 0
    for i, voter in enumerate(owners):
        for j, other in enumerate(owners):
            require(condition=i == j or voter.key != other.key, message="voted twice")
        votes += 1
    return votes


@instruction
def mixed(total: Mut[Total], totals: list[Mut[Total]]) -> None:
    for other in totals:
        total.value += other.value
        other.value = 0
        require(condition=address_of(other) != address_of(total), message="impossible")
