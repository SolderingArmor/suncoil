"""A public notary: proves that a document existed at some time, for the price
of a transaction. A single account holds any number of entries, as it only
stores the root of a Merkle tree and what is needed to add to it. The entries
themselves are events; anybody can collect them and make proofs."""

from typing import Annotated

from suncoil import (
    Address, Exactly, Init, Max, Mut, Payer, Seed, Signer, account, address_of, emit, event, i64, instruction, now, require,
    sha256, u32, u64,
)

DEPTH: u32 = 24  # room for 16 million entries
RECENT: u32 = 16  # proofs stay valid while others add entries
# Entries and nodes start with a different byte, so a node cannot be passed
# off as an entry.
ENTRY: Annotated[bytes, Exactly(1)] = b"\x00"
NODE: Annotated[bytes, Exactly(1)] = b"\x01"

Hash = Annotated[bytes, Exactly(32)]


@account
class Log:
    creator: Address
    name: Annotated[str, Max(32)]
    count: u64
    left: Annotated[list[Hash], Exactly(DEPTH)]  # the last complete node of each level that is a left one
    empty: Annotated[list[Hash], Exactly(DEPTH)]  # the node of each level without any entry
    roots: Annotated[list[Hash], Max(RECENT)]  # the newest comes last

    def seeds(self) -> tuple[Seed, ...]:
        return ("log", self.creator, self.name)

    def add(self, entry: Hash) -> None:
        require(condition=self.count < 1 << DEPTH, message="this log is full")
        node, place = entry, self.count
        for level in range(DEPTH):
            if place % 2 == 0:
                self.left[level] = node
                node = sha256(NODE, node, self.empty[level])
            else:
                node = sha256(NODE, self.left[level], node)
            place //= 2
        self.count += 1
        if len(self.roots) == u64(RECENT):
            del self.roots[0]
        self.roots.append(node)


@event
class Added:
    log: Address
    number: u64
    document: Hash
    author: Address
    time: i64


def entry_of(document: Hash, author: Address, time: i64) -> Hash:
    return sha256(ENTRY, document, author, time)


@instruction
def create(creator: Payer, log: Init[Log], name: Annotated[str, Max(32)]) -> None:
    log.creator = creator.key
    log.name = name
    node: Hash = bytes(32)
    for level in range(DEPTH):
        log.empty[level] = node
        node = sha256(NODE, node, node)


@instruction
def add(author: Signer, log: Mut[Log], document: Hash) -> u64:
    """``document`` is the hash of a file. Returns the number of the entry."""
    number = log.count
    log.add(entry_of(document=document, author=author.key, time=now()))
    emit(Added(log=address_of(log), number=number, document=document, author=author.key, time=now()))
    return number


@instruction
def check(
    log: Log, document: Hash, author: Address, time: i64, number: u64, proof: Annotated[list[Hash], Exactly(DEPTH)],
) -> None:
    """Fails unless ``author`` has added ``document`` at ``time``. Other
    programs can call this."""
    require(condition=number < log.count, message="there is no such entry")
    node, place = entry_of(document=document, author=author, time=time), number
    for other in proof:
        node = sha256(NODE, node, other) if place % 2 == 0 else sha256(NODE, other, node)
        place //= 2
    require(condition=node in log.roots, message="this is not in the log")
