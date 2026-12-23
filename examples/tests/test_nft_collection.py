"""Tests for nft_collection.py."""

from pathlib import Path

import pytest

from suncoil.addresses import TOKEN_2022_PROGRAM
from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol, token_address

DAY = 24 * 60 * 60


class Cats:
    """A collection of three cats."""

    def __init__(self, chain: LocalChain) -> None:
        self.chain = chain
        self.program: Program = chain.load(Path(__file__).parents[1] / "nft_collection.py")
        self.creator, reward = chain.wallet(), Keypair()
        self.reward = reward.address
        self.address = self.program.Collection.address(creator=self.creator, symbol="CAT")
        self.program.create(creator=self.creator, collection=self.address, reward_mint=reward, name="Cat", symbol="CAT",
                            folder="https://example.com/cats/", price=sol(2), limit=3, per_day=10)

    def mint(self, buyer: Keypair) -> Address:
        nft = Keypair()
        self.program.mint(buyer=buyer, collection=self.address, creator=self.creator.address, nft=nft,
                          tokens=self.tokens(owner=buyer, nft=nft.address))
        return nft.address

    def tokens(self, owner: Keypair, nft: Address) -> Address:
        return token_address(owner=owner, mint=nft, token_program=TOKEN_2022_PROGRAM)

    def stake(self, owner: Keypair, nft: Address) -> None:
        self.program.stake(owner=owner, collection=self.address, nft=nft, tokens=self.tokens(owner=owner, nft=nft))

    def unstake(self, owner: Keypair, nft: Address, holder: Keypair | None = None) -> object:
        return self.program.unstake(
            owner=owner, collection=self.address, stake=self.program.Stake.address(nft=nft), nft=nft,
            tokens=self.tokens(owner=holder or owner, nft=nft), reward_mint=self.reward,
            rewards=token_address(owner=owner, mint=self.reward)).returned


@pytest.fixture
def cats(chain: LocalChain) -> Cats:
    return Cats(chain)


def test_mint(cats: Cats) -> None:
    chain, alice = cats.chain, cats.chain.wallet()
    before = chain.balance(cats.creator)
    nfts = [cats.mint(alice) for _ in range(3)]
    assert chain.balance(cats.creator) == before + 3 * sol(2)
    for number, nft in enumerate(nfts, start=1):
        info = chain.mint(nft)
        assert (info.supply, info.decimals, info.mint_authority, info.freeze_authority) == (1, 0, None, cats.address)
        account = chain.account(nft)
        assert account is not None
        assert f"Cat #{number}".encode() in account.data
        assert f"https://example.com/cats/{number}.json".encode() in account.data
        assert chain.token_balance(mint=nft, owner=alice) == 1
    with pytest.raises(expected_exception=TransactionFailed, match="sold out"):
        cats.mint(alice)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong creator"):
        cats.program.mint(buyer=alice, collection=cats.address, creator=alice.address, nft=Keypair(),
                          tokens=cats.tokens(owner=alice, nft=nfts[0]))


def test_stake(cats: Cats) -> None:
    chain, alice, bob = cats.chain, cats.chain.wallet(), cats.chain.wallet()
    nft = cats.mint(alice)
    cats.stake(owner=alice, nft=nft)
    with pytest.raises(TransactionFailed):  # the NFT is still in the wallet, but frozen
        chain.transfer_tokens(mint=nft, source=alice, target=bob, amount=1)
    with pytest.raises(TransactionFailed):
        cats.stake(owner=alice, nft=nft)
    chain.advance(seconds=3 * DAY + 100)
    with pytest.raises(expected_exception=TransactionFailed, match="not your stake"):
        cats.unstake(owner=bob, nft=nft, holder=alice)
    assert cats.unstake(owner=alice, nft=nft) == 30
    assert chain.token_balance(mint=cats.reward, owner=alice) == 30
    with pytest.raises(TransactionFailed):
        cats.unstake(owner=alice, nft=nft)
    chain.transfer_tokens(mint=nft, source=alice, target=bob, amount=1)
    cats.stake(owner=bob, nft=nft)
    assert cats.unstake(owner=bob, nft=nft) == 0


def test_stake_of_another_collection(cats: Cats) -> None:
    mallory = cats.chain.wallet()
    fake = cats.chain.create_mint(authority=mallory, decimals=0)
    tokens = cats.chain.mint_tokens(mint=fake, owner=mallory, authority=mallory, amount=1)
    with pytest.raises(expected_exception=TransactionFailed, match="not from this collection"):
        cats.program.stake(owner=mallory, collection=cats.address, nft=fake, tokens=tokens)


def test_rewards_of_another_mint(cats: Cats) -> None:
    chain, alice = cats.chain, cats.chain.wallet()
    nft = cats.mint(alice)
    cats.stake(owner=alice, nft=nft)
    # Anybody can create a mint and make the collection its authority.
    other_mint, reward_account = Keypair().address, chain.account(cats.reward)
    assert reward_account is not None
    chain.set_account(address=other_mint, account=reward_account)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong reward"):
        cats.program.unstake(
            owner=alice, collection=cats.address, stake=cats.program.Stake.address(nft=nft), nft=nft,
            tokens=cats.tokens(owner=alice, nft=nft), reward_mint=other_mint,
            rewards=token_address(owner=alice, mint=other_mint))
