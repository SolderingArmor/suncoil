"""Tests for streams.py: 10 tokens per second, for 100 seconds."""

import random
from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, token_address

NOW = 1_800_000_000


@dataclass
class Job:
    chain: LocalChain
    program: Program
    boss: Keypair
    worker: Keypair
    mint: Address
    stream: Address
    safe: Address

    def take(self, receiver: Keypair | None = None, **changes: Address) -> int:
        receiver = receiver or self.worker
        accounts = {"stream": self.stream, "safe": self.safe, "target": token_address(owner=receiver, mint=self.mint),
                    **changes}
        returned = self.program.take(receiver=receiver, **accounts).returned
        self.chain.advance(slots=1)
        assert isinstance(returned, int)
        return returned

    def stop(self, sender: Keypair | None = None) -> int:
        sender = sender or self.boss
        returned = self.program.stop(sender=sender, stream=self.stream, safe=self.safe,
                                     target=token_address(owner=sender, mint=self.mint)).returned
        self.chain.advance(slots=1)
        assert isinstance(returned, int)
        return returned

    def extend(self, seconds: int) -> None:
        self.program.extend(sender=self.boss, stream=self.stream, safe=self.safe,
                            source=token_address(owner=self.boss, mint=self.mint), seconds=seconds)

    def close(self) -> None:
        self.program.close(sender=self.boss, stream=self.stream, safe=self.safe)
        self.chain.advance(slots=1)

    def has(self, person: Keypair) -> int:
        return self.chain.token_balance(mint=self.mint, owner=person)


@pytest.fixture
def job(chain: LocalChain) -> Job:
    chain.set_time(NOW)
    program = chain.load(Path(__file__).parents[1] / "streams.py")
    boss, worker = chain.wallet(), chain.wallet()
    mint = chain.create_mint(boss)
    source = chain.mint_tokens(mint=mint, owner=boss, authority=boss, amount=5000)
    chain.create_token_account(payer=worker, owner=worker, mint=mint)
    stream = program.Stream.address(sender=boss, receiver=worker, number=1)
    safe = token_address(owner=stream, mint=mint)
    program.create(sender=boss, receiver=worker, mint=mint, safe=safe, source=source, number=1, rate=10,
                   starts_at=NOW + 50, seconds=100)
    return Job(chain=chain, program=program, boss=boss, worker=worker, mint=mint, stream=stream, safe=safe)


def test_flow(job: Job) -> None:
    assert (job.has(job.boss), job.take()) == (4000, 0)
    job.chain.set_time(NOW + 51)
    assert (job.take(), job.take()) == (10, 0)
    job.chain.set_time(NOW + 149)
    assert job.take() == 980
    with pytest.raises(expected_exception=TransactionFailed, match="has not taken everything"):
        job.close()
    job.chain.set_time(NOW + 10_000)
    with pytest.raises(expected_exception=TransactionFailed, match="has not taken everything"):
        job.close()
    assert job.take() == 10
    job.close()
    assert job.chain.account(job.stream) is None and job.chain.account(job.safe) is None


def test_stop(job: Job) -> None:
    job.chain.set_time(NOW + 80)
    assert job.stop() == 700
    with pytest.raises(expected_exception=TransactionFailed, match="this stream has ended"):
        job.stop()
    job.chain.advance(seconds=1000, slots=1)
    assert job.take() == 300
    job.close()
    assert (job.has(job.boss), job.has(job.worker)) == (4700, 300)


def test_stop_before_the_start(job: Job) -> None:
    assert job.stop() == 1000
    job.chain.advance(seconds=1000, slots=1)
    assert job.take() == 0
    job.close()
    assert job.has(job.boss) == 5000


def test_extend(job: Job) -> None:
    job.extend(400)
    with pytest.raises(TransactionFailed):  # the sender does not have that much
        job.extend(1)
    job.chain.set_time(NOW + 550)
    with pytest.raises(expected_exception=TransactionFailed, match="this stream has ended"):
        job.extend(0)
    assert job.take() == 5000


def test_thieves(job: Job) -> None:
    job.chain.set_time(NOW + 100)
    mallory = job.chain.wallet()
    theirs = job.chain.mint_tokens(mint=job.mint, owner=mallory, authority=job.boss, amount=10)
    with pytest.raises(expected_exception=TransactionFailed, match="not your stream"):
        job.take(mallory)
    with pytest.raises(expected_exception=TransactionFailed, match="not your stream"):
        job.stop(mallory)
    with pytest.raises(expected_exception=TransactionFailed, match="not your stream"):
        job.stop(job.worker)
    job.program.create(sender=mallory, receiver=mallory.address, mint=job.mint, source=theirs, number=1, rate=1,
                       safe=token_address(owner=job.program.Stream.address(sender=mallory, receiver=mallory, number=1),
                                          mint=job.mint),
                       starts_at=NOW + 100, seconds=10)
    fake = job.program.Stream.address(sender=mallory, receiver=mallory, number=1)
    job.chain.advance(seconds=5, slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong safe"):
        job.take(receiver=mallory, stream=fake)


@pytest.mark.parametrize(
    argnames="change",
    argvalues=[{"rate": 0}, {"seconds": 0}, {"starts_at": NOW - 1}, {"rate": 2**60, "seconds": 2**10},
               {"seconds": 2**63}])
def test_wrong_numbers(job: Job, change: dict[str, int]) -> None:
    stream = job.program.Stream.address(sender=job.boss, receiver=job.worker, number=2)
    values = {"number": 2, "rate": 1, "starts_at": NOW, "seconds": 1, **change}
    with pytest.raises(TransactionFailed):
        job.program.create(sender=job.boss, receiver=job.worker.address, mint=job.mint,
                           safe=token_address(owner=stream, mint=job.mint),
                           source=token_address(owner=job.boss, mint=job.mint), **values)


@pytest.mark.parametrize(argnames="seed", argvalues=range(5))
def test_random_order(job: Job, seed: int) -> None:
    """The receiver gets 10 per second, whatever happens in which order."""
    rng = random.Random(seed)
    now, end = NOW, NOW + 150
    for _ in range(12):
        now += rng.randrange(25)
        job.chain.set_time(now)
        job.chain.advance(slots=1)
        action = rng.choice(["take", "take", "extend", "stop"])
        if action == "take":
            job.take()
        elif now >= end:
            continue
        elif action == "extend":
            job.extend(7)
            end += 7
        elif rng.random() < 0.3:
            job.stop()
            end = max(now, NOW + 50)
        flowed = 10 * max(0, min(now, end) - NOW - 50)
        assert job.has(job.worker) <= flowed
        assert job.has(job.worker) + job.has(job.boss) + job.chain.token_account(job.safe).amount == 5000
    job.chain.set_time(end)
    job.take()
    job.close()
    assert job.has(job.worker) == 10 * (end - NOW - 50)


def test_only_the_sender_makes_it_longer(job: Job) -> None:
    """Else the sender would have to wait longer for the rest."""
    job.chain.mint_tokens(mint=job.mint, owner=job.worker, authority=job.boss, amount=10)
    with pytest.raises(expected_exception=TransactionFailed, match="not your stream"):
        job.program.extend(sender=job.worker, stream=job.stream, safe=job.safe,
                           source=token_address(owner=job.worker, mint=job.mint), seconds=1)
