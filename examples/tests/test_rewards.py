"""Tests for rewards.py, with the code that builds the tree and the proofs."""

import random
from hashlib import sha256
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, token_address

HOUR = 3600


class Tree:
    """A Merkle tree of what everybody has earned since the beginning."""

    def __init__(self, rewards: Address, earned: dict[Address, int]) -> None:
        self.earned = earned
        self.leaves = {person: sha256(b"leaf" + rewards + person + amount.to_bytes(
            length=8, byteorder="little")).digest()
                       for person, amount in earned.items()}
        self.levels = [sorted(self.leaves.values())]
        while len(self.levels[-1]) > 1:
            level = self.levels[-1]
            pairs = [level[i:i + 2] for i in range(0, len(level), 2)]
            self.levels.append([node(*pair) if len(pair) == 2 else pair[0] for pair in pairs])

    @property
    def root(self) -> bytes:
        return self.levels[-1][0]

    def proof(self, person: Address) -> list[bytes]:
        found, current = [], self.leaves[person]
        for level in self.levels[:-1]:
            position = level.index(current)
            if position ^ 1 < len(level):  # the last one of an odd level goes up alone
                neighbour = level[position ^ 1]
                found.append(neighbour)
                current = node(a=current, b=neighbour)
        return found


def node(a: bytes, b: bytes) -> bytes:
    return sha256(b"node" + min(a, b) + max(a, b)).digest()


class Distribution:
    """The program with one distribution of a new token."""

    def __init__(self, chain: LocalChain) -> None:
        self.chain = chain
        self.program: Program = chain.load(Path(__file__).parents[1] / "rewards.py")
        self.distributor, self.guardian = chain.wallet(), chain.wallet()
        self.mint = chain.create_mint(self.distributor)
        self.address = self.program.Rewards.address(distributor=self.distributor, mint=self.mint)
        self.safe = token_address(owner=self.address, mint=self.mint)
        self.program.create(distributor=self.distributor, mint=self.mint, safe=self.safe, guardian=self.guardian.address)
        chain.mint_tokens(mint=self.mint, owner=self.address, authority=self.distributor, amount=10**12)

    def propose(self, tree: Tree, wait: int = HOUR) -> None:
        self.program.propose(distributor=self.distributor, rewards=self.address, root=tree.root)
        self.chain.advance(seconds=wait)

    def claim(self, person: Keypair, tree: Tree, earned: int | None = None, payer: Keypair | None = None,
              target: Address | None = None) -> int:
        claimed = self.program.Claimed.address(rewards=self.address, person=person)
        target = target or self.chain.create_token_account(payer=person, owner=person, mint=self.mint)
        returned = self.program.claim(
            payer=payer or person, rewards=self.address, claimed=claimed, safe=self.safe, target=target,
            person=person.address, earned=tree.earned[person.address] if earned is None else earned,
            proof=tree.proof(person.address)).returned
        assert isinstance(returned, int)
        return returned


@pytest.fixture
def rewards(chain: LocalChain) -> Distribution:
    return Distribution(chain)


def test_many_periods(rewards: Distribution) -> None:
    """People claim at random times; in the end everybody has everything."""
    rng = random.Random(5)
    chain, people = rewards.chain, [rewards.chain.wallet() for _ in range(9)]
    earned = {person.address: 0 for person in people}
    got = {person.address: 0 for person in people}
    for period in range(1, 6):
        for person in people:
            earned[person.address] += rng.randrange(start=1, stop=1000)
        tree = Tree(rewards=rewards.address, earned=dict(earned))
        rewards.propose(tree)
        for person in people if period == 5 else rng.sample(population=people, k=4):
            amount = rewards.claim(person=person, tree=tree)
            assert amount == earned[person.address] - got[person.address]
            got[person.address] += amount
            chain.advance(slots=1)
            with pytest.raises(expected_exception=TransactionFailed, match="nothing new"):
                rewards.claim(person=person, tree=tree)
        assert rewards.program.Rewards.at(rewards.address).period == period
    assert {p.address: chain.token_balance(mint=rewards.mint, owner=p) for p in people} == earned


@pytest.mark.parametrize(argnames="size", argvalues=[1, 2, 3, 4, 5, 7, 8, 13])
def test_trees_of_every_shape(rewards: Distribution, size: int) -> None:
    people = [rewards.chain.wallet() for _ in range(size)]
    tree = Tree(rewards=rewards.address, earned={person.address: 10 + i for i, person in enumerate(people)})
    rewards.propose(tree)
    assert [rewards.claim(person=person, tree=tree) for person in people] == [10 + i for i in range(size)]


def test_wrong_claims(rewards: Distribution) -> None:
    chain = rewards.chain
    alice, bob, mallory = chain.wallet(), chain.wallet(), chain.wallet()
    tree = Tree(rewards=rewards.address, earned={alice.address: 100, bob.address: 200})
    rewards.propose(tree)
    with pytest.raises(expected_exception=TransactionFailed, match="not in the tree"):
        rewards.claim(person=alice, tree=tree, earned=101)
    forged = Tree(rewards=rewards.address, earned={mallory.address: 10**9, bob.address: 200})
    with pytest.raises(expected_exception=TransactionFailed, match="not in the tree"):
        rewards.claim(person=mallory, tree=forged)
    other = Tree(rewards=mallory.address,
                 earned={alice.address: 100, bob.address: 200})  # made for another distribution
    with pytest.raises(expected_exception=TransactionFailed, match="not in the tree"):
        rewards.claim(person=alice, tree=other)
    theirs = chain.create_token_account(payer=mallory, owner=mallory, mint=rewards.mint)
    with pytest.raises(expected_exception=TransactionFailed, match="not the tokens of this person"):
        rewards.claim(person=alice, tree=tree, payer=mallory, target=theirs)
    assert rewards.claim(person=alice, tree=tree, payer=mallory) == 100  # a gift: Mallory pays, Alice gets it
    assert chain.token_balance(mint=rewards.mint, owner=alice) == 100


def test_wrong_safes(rewards: Distribution) -> None:
    chain, alice, mallory = rewards.chain, rewards.chain.wallet(), rewards.chain.wallet()
    tree = Tree(rewards=rewards.address, earned={alice.address: 100})
    rewards.propose(tree)

    def claim(mint: Address, safe: Address) -> None:
        rewards.program.claim(payer=mallory, rewards=rewards.address, safe=safe, person=alice.address, earned=100,
                              target=chain.create_token_account(payer=mallory, owner=alice, mint=mint),
                              proof=tree.proof(alice.address))

    # Alice would get a worthless coin, and her claim would be used up.
    coin = chain.create_mint(mallory)
    worthless = chain.mint_tokens(mint=coin, owner=rewards.address, authority=mallory, amount=100)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong safe"):
        claim(mint=coin, safe=worthless)
    others = chain.mint_tokens(mint=rewards.mint, owner=mallory, authority=rewards.distributor, amount=100)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong safe"):
        claim(mint=rewards.mint, safe=others)
    claim(mint=rewards.mint, safe=rewards.safe)
    assert chain.token_balance(mint=rewards.mint, owner=alice) == 100


def test_new_roots_wait(rewards: Distribution) -> None:
    alice, mallory = rewards.chain.wallet(), rewards.chain.wallet()
    good, bad = (Tree(rewards=rewards.address, earned={alice.address: n}) for n in (50, 10**11))
    rewards.propose(good)
    rewards.propose(tree=bad, wait=HOUR - 10)
    with pytest.raises(expected_exception=TransactionFailed, match="not in the tree"):
        rewards.claim(person=alice, tree=bad)
    with pytest.raises(expected_exception=TransactionFailed, match="only the guardian"):
        rewards.program.reject(guardian=mallory, rewards=rewards.address)
    rewards.program.reject(guardian=rewards.guardian, rewards=rewards.address)
    rewards.chain.advance(seconds=HOUR)
    with pytest.raises(expected_exception=TransactionFailed, match="not in the tree"):
        rewards.claim(person=alice, tree=bad)
    assert rewards.claim(person=alice, tree=good) == 50
    with pytest.raises(expected_exception=TransactionFailed, match="only the distributor"):
        rewards.program.propose(distributor=mallory, rewards=rewards.address, root=bad.root)
