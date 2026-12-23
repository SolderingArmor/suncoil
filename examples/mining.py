"""A coin that is mined like Bitcoin: whoever finds a number whose hash is
small enough gets new coins. If too many are found, it becomes harder, and
the reward halves again and again."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Exactly, Init, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    create_mint, event, emit, i64, instruction, keccak256, mint_tokens, mul_div, now, require, u64, u128,
)

BLOCKS_PER_PERIOD: u64 = 20  # then the difficulty changes
SECONDS_PER_BLOCK: i64 = 60
BLOCKS_PER_REWARD: u64 = 100_000  # then the reward halves
FIRST_REWARD: u64 = 50_000_000
EASIEST: u128 = 2 ** 126 - 1  # every fourth hash is small enough

Hash = Annotated[bytes, Exactly(32)]


@event
class Found:
    number: u64
    miner: Address
    reward: u64


@account
class Mine:
    coin: Address
    blocks: u64
    last_hash: Hash
    target: u128  # the first half of a hash must be smaller
    period_started_at: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("mine", self.coin)

    @property
    def reward(self) -> u64:
        halvings = self.blocks // BLOCKS_PER_REWARD
        return FIRST_REWARD >> halvings if halvings < 64 else 0

    def change_difficulty(self) -> None:
        """Like Bitcoin: by the time that the period took, at most four times
        harder or easier at once."""
        expected = i64(BLOCKS_PER_PERIOD) * SECONDS_PER_BLOCK
        took = max(expected // 4, min(expected * 4, now() - self.period_started_at))
        self.target = min(EASIEST, mul_div(a=self.target, b=u128(took), divisor=u128(expected)))
        self.period_started_at = now()


@instruction
def create(creator: Payer, mine: Init[Mine], coin: Mut[Signer], zero_bits: u64) -> None:
    """``coin`` is a new keypair. ``zero_bits`` is the difficulty to begin
    with: how many bits of a hash have to be zero."""
    require(condition=2 <= zero_bits <= 64, message="too easy, or too hard")
    create_mint(payer=creator, mint=coin, authority=address_of(mine), decimals=6)
    mine.coin = coin.key
    mine.last_hash = keccak256("the first block", coin.key)
    mine.target = EASIEST >> (zero_bits - 2)
    mine.period_started_at = now()


@instruction
def submit(miner: Signer, mine: Mut[Mine], coin: Mut[Mint], coins_to: Mut[TokenAccount], number: u64) -> u64:
    """The hash contains the miner, so nobody can steal a number that was
    found, and the last hash, so nobody can search in advance."""
    require(condition=coin.key == mine.coin, message="wrong coin")
    hash = keccak256(mine.last_hash, miner.key, number)
    require(condition=u128.from_bytes(bytes=hash[:16], byteorder="big") < mine.target, message="the hash is too large")
    reward = mine.reward
    mine.blocks += 1
    mine.last_hash = hash
    if mine.blocks % BLOCKS_PER_PERIOD == 0:
        mine.change_difficulty()
    emit(Found(number=mine.blocks, miner=miner.key, reward=reward))
    if reward > 0:
        mint_tokens(mint=coin, target=coins_to, authority=mine, amount=reward)
    return reward
