"""Friends share the costs of a trip. Who pays for something says who it was
for; in the end, `next_payment` tells who pays whom. The sum of all balances
is always zero, which a `with` block checks for every change. The friends trust
each other: nobody has to confirm an expense, and nobody is forced to pay."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from suncoil import (
    Address, Init, Max, Mut, Payer, Seed, Signer, Wallet, account, close_account, emit, event, i64, instruction,
    require, struct, transfer_lamports, u8, u64,
)

MAX_FRIENDS: u8 = 10

Friends = Annotated[set[Address], Max(MAX_FRIENDS)]


@account
class Trip:
    host: Address
    name: Annotated[str, Max(32)]
    balances: Annotated[dict[Address, i64], Max(MAX_FRIENDS)]  # more than 0: gets money back

    def seeds(self) -> tuple[Seed, ...]:
        return ("trip", self.host, self.name)

    def move(self, amount: i64, *, giver: Address, taker: Address) -> None:
        """``giver`` has done something for ``taker``."""
        require(condition=giver in self.balances and taker in self.balances, message="not on this trip")
        self.balances[giver] += amount
        self.balances[taker] -= amount


@struct
class Transfer:
    debtor: Address
    creditor: Address
    amount: u64


@event
class Spent:
    payer: Address
    what: Annotated[str, Max(32)]
    amount: u64


@contextmanager
def balanced(trip: Mut[Trip]) -> Iterator[None]:
    """No money appears or gets lost in the block."""
    yield
    if sum(trip.balances.values()) != 0:
        raise ArithmeticError("the balances do not add up")


@instruction
def start(host: Payer, trip: Init[Trip], name: Annotated[str, Max(32)], friends: Friends) -> None:
    trip.host = host.key
    trip.name = name
    trip.balances = {friend: 0 for friend in friends | {host.key}}


@instruction
def add_friend(host: Signer, trip: Mut[Trip], friend: Address) -> None:
    require(condition=trip.host == host.key, message="only the host")
    trip.balances.setdefault(friend, 0)


@instruction
def spend(payer: Signer, trip: Mut[Trip], what: Annotated[str, Max(32)], amount: u64, friends: Friends) -> None:
    """The payer has bought something for these friends, who may include the
    payer. What cannot be shared equally is on the first of them."""
    require(condition=amount > 0 and len(friends) > 0, message="nothing to share")
    share, rest = divmod(i64(amount), i64(len(friends)))
    with balanced(trip):
        for i, friend in enumerate(friends):
            trip.move(amount=share + (rest if i == 0 else 0), giver=payer.key, taker=friend)
    emit(Spent(payer=payer.key, what=what, amount=amount))


@instruction
def next_payment(trip: Trip) -> Transfer:
    """Who owes most pays who gets most. After at most nine such payments,
    nobody owes anything."""
    debtor = min(trip.balances, key=lambda friend: trip.balances[friend])
    creditor = max(trip.balances, key=lambda friend: trip.balances[friend])
    return Transfer(debtor=debtor, creditor=creditor, amount=u64(min(-trip.balances[debtor], trip.balances[creditor])))


@instruction
def settle(debtor: Mut[Signer], trip: Mut[Trip], creditor: Mut[Wallet], amount: u64) -> None:
    owed = -trip.balances.get(debtor.key, 0)
    due = trip.balances.get(creditor.key, 0)
    require(condition=0 < i64(amount) <= min(owed, due), message="more than is owed")
    with balanced(trip):
        trip.move(amount=i64(amount), giver=debtor.key, taker=creditor.key)
    transfer_lamports(source=debtor, target=creditor, amount=amount)


@instruction
def end(host: Mut[Signer], trip: Mut[Trip]) -> None:
    require(condition=trip.host == host.key, message="only the host")
    require(condition=all(balance == 0 for balance in trip.balances.values()), message="somebody still owes money")
    close_account(account=trip, target=host)
