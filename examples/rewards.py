"""Rewards for many people, again and again. Each period the distributor
publishes one hash: the root of a Merkle tree with everything each person has
earned since the beginning. People claim the difference to what they already
got, so a missed period is never lost and each claim needs one proof."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Exactly, Init, InitIfNeeded, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    create_token_account, emit, event, i64, instruction, now, require, sha256, transfer_tokens, u32, u64,
)

MAX_DEPTH: u32 = 24  # enough for 16 million people
DELAY: i64 = 60 * 60  # before a new root counts, so others can check it


@account
class Rewards:
    distributor: Address
    guardian: Address  # can stop a wrong root
    mint: Address
    root: Annotated[bytes, Exactly(32)]
    next_root: Annotated[bytes, Exactly(32)]
    next_from: i64
    period: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("rewards", self.distributor, self.mint)


@account
class Claimed:
    """What one person got so far."""

    rewards: Address
    person: Address
    total: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("claimed", self.rewards, self.person)


@event
class RootProposed:
    period: u64
    root: Annotated[bytes, Exactly(32)]


@instruction
def create(distributor: Payer, rewards: Init[Rewards], mint: Mint, safe: Mut[AnyAccount], guardian: Address) -> None:
    """Fill ``safe`` at any time, with a normal transfer."""
    rewards.distributor = distributor.key
    rewards.guardian = guardian
    rewards.mint = mint.key
    create_token_account(payer=distributor, account=safe, owner=rewards, mint=mint)


@instruction
def propose(distributor: Signer, rewards: Mut[Rewards], root: Annotated[bytes, Exactly(32)]) -> None:
    require(condition=rewards.distributor == distributor.key, message="only the distributor")
    accept_waiting_root(rewards)
    rewards.next_root = root
    rewards.next_from = now() + DELAY
    emit(RootProposed(period=rewards.period + 1, root=root))


@instruction
def reject(guardian: Signer, rewards: Mut[Rewards]) -> None:
    """The proposed root is wrong. The old one stays."""
    require(condition=rewards.guardian == guardian.key, message="only the guardian")
    accept_waiting_root(rewards)
    rewards.next_from = 0


def accept_waiting_root(rewards: Mut[Rewards]) -> None:
    """A proposed root counts from its time on, without another transaction."""
    if rewards.next_from != 0 and now() >= rewards.next_from:
        rewards.root = rewards.next_root
        rewards.next_from = 0
        rewards.period += 1


@instruction
def claim(
    payer: Payer, rewards: Mut[Rewards], claimed: InitIfNeeded[Claimed], safe: Mut[TokenAccount],
    target: Mut[TokenAccount], person: Address, earned: u64,
    proof: Annotated[list[Annotated[bytes, Exactly(32)]], Max(MAX_DEPTH)],
) -> u64:
    """Anybody can pay for a claim, but the tokens go to ``person``."""
    accept_waiting_root(rewards)
    require(condition=is_in_tree(root=rewards.root, person=person, rewards=address_of(rewards), earned=earned,
                                 proof=proof), message="not in the tree")
    require(condition=target.owner == person, message="these are not the tokens of this person")
    require(condition=safe.owner == address_of(rewards) and safe.mint == rewards.mint, message="wrong safe")

    claimed.rewards = address_of(rewards)
    claimed.person = person
    require(condition=earned > claimed.total, message="nothing new")
    amount = earned - claimed.total
    claimed.total = earned
    transfer_tokens(source=safe, target=target, authority=rewards, amount=amount)
    return amount


def is_in_tree(
    root: Annotated[bytes, Exactly(32)], person: Address, rewards: Address, earned: u64,
    proof: Annotated[list[Annotated[bytes, Exactly(32)]], Max(MAX_DEPTH)],
) -> bool:
    """Neighbours are hashed in the order of their value, so a proof does not
    need to say who is left and who is right."""
    current = sha256("leaf", rewards, person, earned)
    for neighbour in proof:
        if is_smaller(a=current, b=neighbour):
            current = sha256("node", current, neighbour)
        else:
            current = sha256("node", neighbour, current)
    return current == root


def is_smaller(a: Annotated[bytes, Exactly(32)], b: Annotated[bytes, Exactly(32)]) -> bool:
    for i in range(32):
        if a[i] != b[i]:
            return a[i] < b[i]
    return False
