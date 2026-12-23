"""Tests for mining.py: real mining, stolen numbers and the difficulty."""

from dataclasses import replace
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, keccak256, token_address

MINUTE = 60


class Mine:
    def __init__(self, chain: LocalChain, program: Program, zero_bits: int = 2) -> None:
        self.chain, self.program, self.coin = chain, program, Keypair()
        program.create(creator=chain.wallet(), coin=self.coin, zero_bits=zero_bits)
        self.address: Address = program.Mine.address(coin=self.coin.address)

    def miner(self) -> Keypair:
        miner = self.chain.wallet()
        self.chain.create_token_account(miner, miner, self.coin.address)
        return miner

    def find(self, miner: Keypair, is_good: bool = True) -> int:
        state = self.program.Mine.at(self.address)
        number = 0
        while True:
            hash = keccak256(state.last_hash + bytes(miner.address) + number.to_bytes(8, "little"))
            if (int.from_bytes(hash[:16], "big") < state.target) == is_good:
                return number
            number += 1

    def submit(self, miner: Keypair, number: int) -> int:
        returned = self.program.submit(miner=miner, mine=self.address, coin=self.coin.address,
                                       coins_to=token_address(miner, self.coin.address), number=number).returned
        self.chain.advance(slots=1)
        return int(returned)

    def set_blocks(self, blocks: int) -> None:
        account = self.chain.account(self.address)
        assert account is not None
        data = account.data[:40] + blocks.to_bytes(8, "little") + account.data[48:]
        self.chain.set_account(self.address, replace(account, data=data))
        assert self.program.Mine.at(self.address).blocks == blocks


@pytest.fixture
def mine(chain: LocalChain) -> Mine:
    chain.set_time(1_800_000_000)
    return Mine(chain, chain.load(Path(__file__).parents[1] / "mining.py"))


def test_mining(mine: Mine) -> None:
    ann, bob = mine.miner(), mine.miner()
    assert mine.submit(ann, mine.find(ann)) == 50_000_000
    assert mine.chain.token_balance(mine.coin.address, ann) == 50_000_000
    with pytest.raises(TransactionFailed, match="the hash is too large"):
        mine.submit(bob, mine.find(bob, is_good=False))


def test_nothing_can_be_reused(mine: Mine) -> None:
    ann, mallory = mine.miner(), mine.miner()
    number = mine.find(ann)
    while number == mine.find(mallory):  # by chance good for both
        mine.submit(ann, number)
        number = mine.find(ann)
    # A number is only good for the miner who found it, and only once.
    state = mine.program.Mine.at(mine.address)
    stolen = keccak256(state.last_hash + bytes(mallory.address) + number.to_bytes(8, "little"))
    if int.from_bytes(stolen[:16], "big") >= state.target:
        with pytest.raises(TransactionFailed, match="the hash is too large"):
            mine.submit(mallory, number)
    mine.submit(ann, number)
    assert mine.program.Mine.at(mine.address).last_hash != state.last_hash


@pytest.mark.parametrize(("seconds", "change"), [(0, 1 / 4), (30, 1 / 2), (60, 1), (90, 3 / 2), (1000, 4)])
def test_the_difficulty(chain: LocalChain, mine: Mine, seconds: int, change: float) -> None:
    mine = Mine(chain, mine.program, zero_bits=5)
    ann = mine.miner()
    before = mine.program.Mine.at(mine.address).target
    for _ in range(20):
        chain.advance(seconds=seconds)
        assert mine.program.Mine.at(mine.address).target == before
        mine.submit(ann, mine.find(ann))
    after = mine.program.Mine.at(mine.address).target
    assert after == pytest.approx(before * change, rel=1e-9)
    assert mine.program.Mine.at(mine.address).period_started_at == chain.time


def test_the_reward_ends(mine: Mine) -> None:
    ann = mine.miner()
    for blocks, reward in ((99_999, 50_000_000), (100_000, 25_000_000), (25 * 100_000 + 1, 1), (26 * 100_000 + 1, 0),
                           (64 * 100_000 + 1, 0), (2**63, 0)):
        mine.set_blocks(blocks)
        assert mine.submit(ann, mine.find(ann)) == reward


def test_nobody_else_can_mint(mine: Mine) -> None:
    mint = mine.chain.mint(mine.coin.address)
    assert mint.mint_authority == mine.address and mint.supply == 0
    mallory = mine.miner()
    other = Mine(mine.chain, mine.program)
    with pytest.raises(TransactionFailed, match="wrong coin"):
        mine.program.submit(miner=mallory, mine=other.address, coin=mine.coin.address, number=0,
                            coins_to=token_address(mallory, mine.coin.address))
    for zero_bits in (0, 1, 65):
        with pytest.raises(TransactionFailed, match="too easy, or too hard"):
            Mine(mine.chain, mine.program, zero_bits)
