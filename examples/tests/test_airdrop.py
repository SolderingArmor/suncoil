"""Tests for airdrop.py, with the code that builds the tree and the proofs."""

from hashlib import sha256
from pathlib import Path

import pytest

from suncoil.client import Address, LocalChain, TransactionFailed, token_address


def leaf(receiver: Address, amount: int) -> bytes:
    return sha256(b"leaf" + receiver + amount.to_bytes(8, "little")).digest()


def parents(hashes: list[bytes]) -> list[bytes]:
    """The next level of the tree; the last hash is repeated if it is alone."""
    even = hashes if len(hashes) % 2 == 0 else [*hashes, hashes[-1]]
    return [sha256(b"node" + even[i] + even[i + 1]).digest() for i in range(0, len(even), 2)]


def root_and_proof(leaves: list[bytes], position: int) -> tuple[bytes, list[bytes]]:
    """The proof for one leaf: its neighbour on every level."""
    level, proof = leaves, []
    while len(level) > 1:
        neighbour = position ^ 1
        proof.append(level[neighbour] if neighbour < len(level) else level[position])
        level, position = parents(level), position // 2
    return level[0], proof


def test_airdrop(chain: LocalChain) -> None:
    airdrop = chain.load(Path(__file__).parents[1] / "airdrop.py")
    creator, people = chain.wallet(), [chain.wallet() for _ in range(5)]
    mint = chain.create_mint(creator)
    leaves = [leaf(person.address, 100 + i) for i, person in enumerate(people)]
    address = airdrop.Airdrop.address(creator=creator, mint=mint)
    safe = token_address(address, mint)
    airdrop.create(creator=creator, mint=mint, safe=safe, root=root_and_proof(leaves, 0)[0])
    chain.mint_tokens(mint, address, creator, 1000)

    for i, person in enumerate(people):
        target = chain.create_token_account(person, person, mint)
        proof = root_and_proof(leaves, i)[1]
        with pytest.raises(TransactionFailed, match="not in the airdrop"):
            airdrop.claim(receiver=person, airdrop=address, safe=safe, target=target, amount=999, position=i,
                          proof=proof)
        airdrop.claim(receiver=person, airdrop=address, safe=safe, target=target, amount=100 + i, position=i,
                      proof=proof)
        assert chain.token_balance(mint, person) == 100 + i
        with pytest.raises(TransactionFailed, match="account `claimed`"):  # it exists already
            airdrop.claim(receiver=person, airdrop=address, safe=safe, target=target, amount=100 + i, position=i,
                          proof=proof)
