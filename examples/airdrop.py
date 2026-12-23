"""An airdrop for any number of people. Only one hash is stored on chain: the
root of a Merkle tree of all (address, amount) pairs. Everybody claims with a
short proof that their pair is in the tree."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Exactly, Init, Max, Mint, Mut, Payer, Seed, TokenAccount, account, address_of,
    create_token_account, instruction, require, sha256, transfer_tokens, u32, u64,
)

MAX_DEPTH: u32 = 20  # enough for a million people


@account
class Airdrop:
    creator: Address
    mint: Address
    root: Annotated[bytes, Exactly(32)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("airdrop", self.creator, self.mint)


@account
class Claimed:
    """Exists if somebody has claimed, so nobody can claim twice."""

    airdrop: Address
    receiver: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("claimed", self.airdrop, self.receiver)


@instruction
def create(creator: Payer, airdrop: Init[Airdrop], mint: Mint, safe: Mut[AnyAccount],
           root: Annotated[bytes, Exactly(32)]) -> None:
    """Send the tokens to ``safe`` afterwards, like to any other account."""
    airdrop.creator = creator.key
    airdrop.mint = mint.key
    airdrop.root = root
    create_token_account(payer=creator, account=safe, owner=airdrop, mint=mint)


@instruction
def claim(
    receiver: Payer, airdrop: Airdrop, claimed: Init[Claimed], safe: Mut[TokenAccount], target: Mut[TokenAccount],
    amount: u64, position: u32, proof: Annotated[list[Annotated[bytes, Exactly(32)]], Max(MAX_DEPTH)],
) -> None:
    # "leaf" and "node" keep the two kinds of hashes apart: nobody can pass
    # an inner node of the tree as a pair.
    current = sha256("leaf", receiver.key, amount)
    place = position
    for neighbour in proof:
        if place % 2 == 0:
            current = sha256("node", current, neighbour)
        else:
            current = sha256("node", neighbour, current)
        place //= 2
    require(condition=current == airdrop.root, message="this is not in the airdrop")

    claimed.airdrop = address_of(airdrop)
    claimed.receiver = receiver.key
    require(condition=safe.owner == address_of(airdrop) and safe.mint == airdrop.mint, message="wrong safe")
    transfer_tokens(source=safe, target=target, authority=airdrop, amount=amount)
