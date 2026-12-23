"""A lottery whose winner nobody can choose. The number comes from two parts:
a secret that the operator fixes, as a hash, before the first ticket is sold,
and the hash of the first block after the sale, which nobody knows before.

The operator could keep the secret if they do not like the result. Then all
players get their money back, and share the operator's bond. So the bond
should be larger than what an operator could win."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, At, Exactly, Init, Max, Mut, Payer, Seed, Signer, account, close_account, current_slot,
    instruction, read, require, sha256, transfer_lamports, u32, u64,
)

Hash = Annotated[bytes, Exactly(32)]
SLOT_HASHES: Address = Address("SysvarS1otHashes111111111111111111111111111")  # of the last 512 slots
MAX_TICKETS: u32 = 200
PATIENCE: u64 = 10_000  # slots for the operator to draw, about an hour


@account
class Lottery:
    operator: Address
    id: u64
    secret_hash: Hash
    price: u64
    bond: u64
    last_slot: u64  # of the sale
    luck: Hash | None
    tickets: Annotated[list[Address], Max(MAX_TICKETS)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("lottery", self.operator, self.id)


@instruction
def open_lottery(
    operator: Payer, lottery: Init[Lottery], id: u64, secret_hash: Hash, price: u64, bond: u64, last_slot: u64,
) -> None:
    """``secret_hash`` is the SHA-256 of 32 random bytes."""
    require(price > 0, "tickets need a price")
    require(last_slot > current_slot(), "the sale must end in the future")
    lottery.operator = operator.key
    lottery.id = id
    lottery.secret_hash = secret_hash
    lottery.price = price
    lottery.bond = bond
    lottery.last_slot = last_slot
    transfer_lamports(source=operator, target=lottery, amount=bond)


@instruction
def buy(player: Mut[Signer], lottery: Mut[Lottery]) -> None:
    require(current_slot() <= lottery.last_slot, "the sale is over")
    lottery.tickets.append(player.key)
    transfer_lamports(source=player, target=lottery, amount=lottery.price)


@instruction
def find_luck(lottery: Mut[Lottery], slot_hashes: Annotated[AnyAccount, At(SLOT_HASHES)]) -> None:
    """Anybody sends this within some minutes after the sale. It always takes
    the first block after the sale, so nobody can wait for a better one."""
    require(lottery.luck is None, "done already")
    count = read(account=slot_hashes, offset=0, type=u64)
    # Each entry has a slot and its hash, the newest one first.
    first: u64 = 0
    end = count
    while first < end:
        middle = (first + end) // 2
        if read(account=slot_hashes, offset=8 + 40 * middle, type=u64) > lottery.last_slot:
            first = middle + 1
        else:
            end = middle
    require(first > 0, "the sale is not over")
    require(first < count, "too late: the block is not in the list any more")
    lottery.luck = read(account=slot_hashes, offset=8 + 40 * (first - 1) + 8, type=Hash)


@instruction
def draw(lottery: Mut[Lottery], operator: Mut[AnyAccount], winner: Mut[AnyAccount], secret: Hash) -> None:
    """Clients compute the winner before, in the same way."""
    require(operator.key == lottery.operator, "wrong operator")
    require(sha256(secret) == lottery.secret_hash, "wrong secret")
    require(current_slot() <= lottery.last_slot + PATIENCE, "too late, the players get their money back")
    count = len(lottery.tickets)
    require(count > 0, "no tickets were sold")
    if lottery.luck is None:
        raise ValueError("send `find_luck` first")
    luck: Hash = lottery.luck
    number = u64.from_bytes(bytes=sha256(secret, luck)[:8], byteorder="little") % count
    require(winner.key == lottery.tickets[number], "somebody else has won")
    transfer_lamports(source=lottery, target=winner, amount=lottery.price * count)
    close_account(account=lottery, target=operator)


@instruction
def refund(lottery: Mut[Lottery], player: Mut[AnyAccount]) -> None:
    """If there was no draw: pays back the last ticket, with its part of the
    bond. Anybody can send this, once for each ticket."""
    require(current_slot() > lottery.last_slot + PATIENCE, "the operator still has time")
    part = lottery.bond // len(lottery.tickets)
    require(player.key == lottery.tickets.pop(), "not the owner of the last ticket")
    lottery.bond -= part
    transfer_lamports(source=lottery, target=player, amount=lottery.price + part)


@instruction
def close(operator: Mut[Signer], lottery: Mut[Lottery]) -> None:
    """After a sale without tickets, or when all are paid back."""
    require(lottery.operator == operator.key, "not your lottery")
    require(current_slot() > lottery.last_slot and len(lottery.tickets) == 0, "there are tickets")
    close_account(account=lottery, target=operator)
