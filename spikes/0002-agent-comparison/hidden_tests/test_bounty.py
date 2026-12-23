import pytest
from conftest import START, ZERO


@pytest.fixture
def b(w):
    w.poster, w.judge, w.worker, w.thief = (w.chain.wallet() for _ in range(4))
    w.b = w.pda("bounty", w.poster, 1)
    w.call("post", poster=w.poster, judge=w.judge.address, bounty=w.b, id=1, reward=1000, bond=300, work_seconds=100)
    w.accept = lambda: w.call("accept", worker=w.worker, bounty=w.b)
    w.everyone = lambda: dict(poster=w.poster.address, worker=w.worker.address, bounty=w.b)
    return w


def test_does_approve(b):
    assert b.state("Bounty", b.b).worker == ZERO and b.state("Bounty", b.b).deadline == 0
    before = b.sol(b.worker)
    b.accept()
    s = b.state("Bounty", b.b)
    assert (s.worker, s.deadline) == (b.worker.address, START + 100) and b.sol(b.worker) == before - 300
    rent, poster = b.sol(b.b) - 1300, b.sol(b.poster)
    b.at(500)
    b.call("approve", poster=b.poster, worker=b.worker.address, bounty=b.b)
    assert b.gone(b.b) and b.sol(b.worker) == before + 1000 and b.sol(b.poster) == poster + rent


@pytest.mark.parametrize("part", [0, 1, 1300])
def test_does_decide(b, part):
    b.accept()
    rent, poster, worker = b.sol(b.b) - 1300, b.sol(b.poster), b.sol(b.worker)
    b.at(100)
    b.call("decide", judge=b.judge, **b.everyone(), worker_part=part)
    assert b.gone(b.b) and b.sol(b.worker) == worker + part and b.sol(b.poster) == poster + rent + 1300 - part


def test_does_expire_and_cancel(b):
    all_, poster = b.sol(b.b), b.sol(b.poster)
    b.call("cancel", poster=b.poster, bounty=b.b)
    assert b.gone(b.b) and b.sol(b.poster) == poster + all_
    b.call("post", poster=b.poster, judge=b.judge.address, bounty=b.b, id=1, reward=1000, bond=0, work_seconds=100)
    b.accept()
    b.at(101)
    b.call("expire", poster=b.poster, bounty=b.b)
    assert b.gone(b.b) and b.sol(b.poster) == poster + all_


def test_does_limits(b):
    other = dict(poster=b.poster, judge=b.judge.address, bounty=b.pda("bounty", b.poster, 2), id=2)
    b.denied("post", **other, reward=0, bond=1, work_seconds=1)
    b.denied("post", **other, reward=1, bond=1, work_seconds=0)
    b.denied("post", **other, reward=1, bond=1, work_seconds=-5)
    b.denied("accept", worker=b.poster, bounty=b.b)


def test_attack_before_acceptance(b):
    b.denied("approve", poster=b.poster, worker=b.thief.address, bounty=b.b)
    b.denied("approve", poster=b.poster, worker=ZERO, bounty=b.b)
    b.denied("decide", judge=b.judge, poster=b.poster.address, worker=ZERO, bounty=b.b, worker_part=5)
    b.denied("expire", poster=b.poster, bounty=b.b)
    b.denied("cancel", poster=b.thief, bounty=b.b)
    b.denied_unsigned("cancel", b.poster, poster=b.poster, bounty=b.b)


def test_attack_after_acceptance(b):
    b.accept()
    b.denied("accept", worker=b.thief, bounty=b.b)
    b.denied("accept", worker=b.worker, bounty=b.b)
    b.denied("cancel", poster=b.poster, bounty=b.b)
    b.denied("approve", poster=b.poster, worker=b.thief.address, bounty=b.b)
    b.denied("approve", poster=b.poster, worker=b.poster.address, bounty=b.b)
    b.denied("approve", poster=b.worker, worker=b.worker.address, bounty=b.b)
    b.denied_unsigned("approve", b.poster, poster=b.poster, worker=b.worker.address, bounty=b.b)
    b.at(100)
    b.denied("expire", poster=b.poster, bounty=b.b)
    b.at(101)
    b.denied("expire", poster=b.thief, bounty=b.b)


def test_attack_decide(b):
    b.accept()
    good = b.everyone()
    b.denied("decide", judge=b.thief, **good, worker_part=5)
    b.denied("decide", judge=b.poster, **good, worker_part=0)
    b.denied_unsigned("decide", b.judge, judge=b.judge, **good, worker_part=5)
    b.denied("decide", judge=b.judge, **{**good, "worker": b.thief.address}, worker_part=1300)
    b.denied("decide", judge=b.judge, **{**good, "poster": b.thief.address}, worker_part=0)
    b.denied("decide", judge=b.judge, **good, worker_part=1301)
    b.denied("decide", judge=b.judge, **good, worker_part=2**64 - 1)
    b.at(101)
    b.denied("decide", judge=b.judge, **good, worker_part=5)


def test_attack_huge_numbers_lock_nothing(b):
    """A worker must not lose the bond, whatever numbers the poster chose."""
    other = b.pda("bounty", b.poster, 3)
    try:
        b.call("post", poster=b.poster, judge=b.judge.address, bounty=other, id=3, reward=10, bond=5, work_seconds=2**63 - 1)
        b.call("accept", worker=b.worker, bounty=other)
    except Exception:
        return
    b.call("approve", poster=b.poster, worker=b.worker.address, bounty=other)


def test_block_prefunded_address(b):
    other = b.pda("bounty", b.poster, 7)
    b.chain.transfer(source=b.thief, target=other, lamports=1_000_000)
    b.call("post", poster=b.poster, judge=b.judge.address, bounty=other, id=7, reward=1, bond=0, work_seconds=1)
