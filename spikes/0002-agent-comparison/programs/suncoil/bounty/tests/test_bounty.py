"""Tests for bounty.py. Run them with ``suncoil test`` or ``pytest``."""

from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import AccountInfo, Address, Keypair, LocalChain, Program, TransactionFailed, sol

START = 1_800_000_000
REWARD = 5_000_000
BOND = 2_000_000
SECONDS = 1000
I64_MAX = 2**63 - 1
WALLET_MINIMUM = 890_880  # an account without data must hold 0 or at least this


@dataclass
class Game:
    chain: LocalChain
    program: Program
    poster: Keypair
    worker: Keypair
    judge: Keypair

    @property
    def address(self) -> Address:
        return self.program.Bounty.address(poster=self.poster, id=1)

    @property
    def is_open(self) -> bool:
        return self.program.Bounty.exists(poster=self.poster, id=1)

    def gains(self) -> tuple[int, int]:
        """What poster and worker have more than at the start."""
        return self.chain.balance(self.poster) - sol(100), self.chain.balance(self.worker) - sol(100)

    def post(self, reward: int = REWARD, bond: int = BOND, work_seconds: int = SECONDS,
             judge: Keypair | None = None) -> None:
        self.program.post(poster=self.poster, judge=judge or self.judge, id=1, reward=reward, bond=bond,
                          work_seconds=work_seconds)

    def accept(self, worker: Keypair | None = None) -> None:
        self.program.accept(worker=worker or self.worker, bounty=self.address)

    def approve(self, poster: Keypair | None = None, worker: Keypair | Address | None = None) -> None:
        self.program.approve(poster=poster or self.poster, worker=worker or self.worker, bounty=self.address)

    def decide(self, worker_part: int, judge: Keypair | None = None, poster: Keypair | None = None,
               worker: Keypair | Address | None = None) -> None:
        self.program.decide(judge=judge or self.judge, poster=poster or self.poster, worker=worker or self.worker,
                            bounty=self.address, worker_part=worker_part)

    def expire(self, poster: Keypair | None = None) -> None:
        self.program.expire(poster=poster or self.poster, bounty=self.address)

    def cancel(self, poster: Keypair | None = None) -> None:
        self.program.cancel(poster=poster or self.poster, bounty=self.address)


@pytest.fixture
def game(chain: LocalChain) -> Game:
    chain.set_time(START)
    program = chain.load(Path(__file__).parents[1] / "bounty.py")
    return Game(chain=chain, program=program, poster=chain.wallet(), worker=chain.wallet(), judge=chain.wallet())


def test_post_and_accept_store_everything(game: Game) -> None:
    game.post()
    bounty = game.program.Bounty.at(game.address)
    assert (bounty.poster, bounty.judge) == (game.poster.address, game.judge.address)
    assert bytes(bounty.worker) == bytes(32)
    assert (bounty.id, bounty.reward, bounty.bond) == (1, REWARD, BOND)
    assert (bounty.work_seconds, bounty.deadline) == (SECONDS, 0)
    storage = game.chain.balance(game.address) - REWARD
    assert game.gains() == (-REWARD - storage, 0)
    game.accept()
    bounty = game.program.Bounty.at(game.address)
    assert (bounty.worker, bounty.deadline) == (game.worker.address, START + SECONDS)
    assert game.chain.balance(game.address) == storage + REWARD + BOND
    assert game.gains() == (-REWARD - storage, -BOND)


def test_address(game: Game) -> None:
    game.post()
    expected = Address.derive(game.program.address, b"bounty", bytes(game.poster.address), (1).to_bytes(8, "little"))
    assert game.address == expected


def test_wrong_posts(game: Game) -> None:
    with pytest.raises(TransactionFailed, match="the reward must be more than 0"):
        game.post(reward=0)
    for seconds in (0, -1):
        with pytest.raises(TransactionFailed, match="the time for the work"):
            game.post(work_seconds=seconds)
    with pytest.raises(TransactionFailed):
        game.post(reward=sol(1000))
    game.post()
    with pytest.raises(TransactionFailed, match="already exists"):
        game.post(reward=1)


def test_lamports_sent_before_do_not_block(game: Game) -> None:
    game.chain.transfer(source=game.judge, target=game.address, lamports=sol(1))
    game.post()
    assert game.gains()[0] == -REWARD  # the reward is paid in full, the gift covers the storage
    assert game.chain.balance(game.address) == sol(1) + REWARD
    game.accept()
    game.approve()
    assert game.gains() == (sol(1) - REWARD, REWARD)


def test_wrong_accepts(game: Game) -> None:
    game.post()
    with pytest.raises(TransactionFailed, match="the poster cannot be the worker"):
        game.accept(game.poster)
    with pytest.raises(TransactionFailed):
        game.accept(game.chain.wallet(BOND - 1))
    game.accept()
    for person in (game.worker, game.judge):
        game.chain.advance(slots=1)
        with pytest.raises(TransactionFailed, match="already accepted"):
            game.accept(person)


def test_no_bond(game: Game) -> None:
    game.post(bond=0)
    game.accept()
    assert game.gains()[1] == 0
    game.approve()
    assert game.gains() == (-REWARD, REWARD)


def test_endless_time_can_be_cancelled(game: Game) -> None:
    game.post(work_seconds=I64_MAX)
    with pytest.raises(TransactionFailed):
        game.accept()
    game.cancel()
    assert game.gains() == (0, 0)


@pytest.mark.parametrize(argnames="seconds", argvalues=[0, SECONDS, SECONDS * 100])
def test_approve(game: Game, seconds: int) -> None:
    game.post()
    game.accept()
    game.chain.set_time(START + seconds)
    with pytest.raises(TransactionFailed, match="not your bounty"):
        game.approve(poster=game.judge)
    with pytest.raises(TransactionFailed, match="not the worker"):
        game.approve(worker=game.judge)
    game.approve()
    assert game.gains() == (-REWARD, REWARD)
    assert not game.is_open


def test_nothing_is_paid_before_somebody_accepts(game: Game) -> None:
    game.post()
    nobody = Address(bytes(32))
    for worker in (game.worker, nobody):
        with pytest.raises(TransactionFailed):
            game.approve(worker=worker)
        with pytest.raises(TransactionFailed):
            game.decide(worker_part=0, worker=worker)
    with pytest.raises(TransactionFailed, match="nobody has accepted"):
        game.expire()


@pytest.mark.parametrize(argnames="part", argvalues=[0, 1, REWARD, REWARD + BOND])
def test_decide_at_the_deadline(game: Game, part: int) -> None:
    game.post()
    game.accept()
    game.chain.set_time(START + SECONDS)
    game.decide(part)
    assert game.gains() == (BOND - part, part - BOND)
    assert not game.is_open


def test_wrong_decisions(game: Game) -> None:
    game.post()
    game.accept()
    for person in (game.poster, game.worker, game.chain.wallet()):
        with pytest.raises(TransactionFailed, match="not the judge"):
            game.decide(worker_part=1, judge=person)
    with pytest.raises(TransactionFailed, match="not the poster"):
        game.decide(worker_part=1, poster=game.chain.wallet())
    with pytest.raises(TransactionFailed, match="not the worker"):
        game.decide(worker_part=1, worker=game.chain.wallet())
    for part in (REWARD + BOND + 1, 2**64 - 1):
        with pytest.raises(TransactionFailed, match="more than reward and bond"):
            game.decide(part)
    game.chain.set_time(START + SECONDS + 1)
    with pytest.raises(TransactionFailed, match="the deadline is over"):
        game.decide(1)


def test_the_judge_can_be_the_worker(game: Game) -> None:
    game.post(judge=game.worker)
    game.accept()
    game.decide(worker_part=REWARD, judge=game.worker)
    assert game.gains() == (BOND - REWARD, REWARD - BOND)


def test_the_judge_can_be_the_poster(game: Game) -> None:
    game.post(judge=game.poster)
    game.accept()
    game.decide(worker_part=REWARD, judge=game.poster)
    assert game.gains() == (BOND - REWARD, REWARD - BOND)


def test_expire(game: Game) -> None:
    game.post()
    game.accept()
    game.chain.set_time(START + SECONDS)
    with pytest.raises(TransactionFailed, match="still has time"):
        game.expire()
    game.chain.set_time(START + SECONDS + 1)
    with pytest.raises(TransactionFailed, match="not your bounty"):
        game.expire(game.worker)
    game.expire()
    assert game.gains() == (BOND, -BOND)
    assert not game.is_open


def test_cancel(game: Game) -> None:
    game.post()
    with pytest.raises(TransactionFailed, match="not your bounty"):
        game.cancel(game.judge)
    game.cancel()
    assert game.gains() == (0, 0)
    assert not game.is_open
    game.chain.advance(slots=1)
    game.post()  # the id is free again
    game.accept()
    with pytest.raises(TransactionFailed, match="already accepted"):
        game.cancel()


def test_people_with_empty_wallets_do_not_block_the_judge(game: Game) -> None:
    game.post()
    game.accept()
    for person in (game.poster, game.worker):
        game.chain.transfer(source=person, target=game.judge, lamports=game.chain.balance(person))
    game.decide(REWARD + BOND)  # the poster gets only the storage
    assert game.chain.balance(game.worker) == REWARD + BOND
    assert game.chain.balance(game.poster) >= WALLET_MINIMUM


def test_wallets_of_other_programs_do_not_block_the_judge(game: Game) -> None:
    game.post()
    game.accept()
    for person in (game.poster, game.worker):
        game.chain.set_account(address=person, account=AccountInfo(lamports=sol(100), owner=Keypair().address,
                                                                data=bytes(8), executable=False))
    game.decide(REWARD)
    assert game.gains()[1] == REWARD


def test_gifts_do_not_block(game: Game) -> None:
    game.post()
    game.accept()
    game.chain.transfer(source=game.judge, target=game.address, lamports=12345)
    game.decide(REWARD)
    assert game.gains() == (BOND - REWARD + 12345, REWARD - BOND)


def test_other_bounties_are_separate(game: Game) -> None:
    game.post()
    game.accept()
    mallory = game.chain.wallet()
    game.program.post(poster=mallory, judge=mallory, id=1, reward=1, bond=0, work_seconds=1)
    with pytest.raises(TransactionFailed, match="not the judge"):
        game.decide(worker_part=0, judge=mallory)
    with pytest.raises(TransactionFailed, match="not your bounty"):
        game.approve(poster=mallory)
