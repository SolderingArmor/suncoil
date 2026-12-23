"""Tests for crowdfunding.py: what happens if the goal is reached, or missed."""

from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol

START = 1_800_000_000
END = START + 3600


@pytest.fixture
def crowdfunding(chain: LocalChain) -> Program:
    chain.set_time(START)
    return chain.load(Path(__file__).parents[1] / "crowdfunding.py")


@pytest.fixture
def creator(chain: LocalChain) -> Keypair:
    return chain.wallet(sol(10))


@pytest.fixture
def campaign(crowdfunding: Program, creator: Keypair) -> Address:
    crowdfunding.start(creator=creator, id=1, goal=sol(5), ends_at=END)
    address: Address = crowdfunding.Campaign.address(creator=creator, id=1)
    return address


def test_goal_reached(chain: LocalChain, crowdfunding: Program, creator: Keypair, campaign: Address) -> None:
    alice = chain.wallet(sol(10))
    crowdfunding.back(backer=alice, campaign=campaign, amount=sol(2))
    crowdfunding.back(backer=alice, campaign=campaign, amount=sol(4))
    assert crowdfunding.Pledge.get(campaign=campaign, backer=alice).amount == sol(6)
    with pytest.raises(expected_exception=TransactionFailed, match="still running"):
        crowdfunding.collect(creator=creator, campaign=campaign)

    chain.set_time(END)
    before = chain.balance(creator)
    crowdfunding.collect(creator=creator, campaign=campaign)
    assert chain.balance(creator) == before + sol(6)
    with pytest.raises(expected_exception=TransactionFailed, match="already collected"):
        crowdfunding.collect(creator=creator, campaign=campaign)
    crowdfunding.leave(backer=alice, campaign=campaign)
    assert chain.balance(alice) == sol(4)


def test_goal_missed(chain: LocalChain, crowdfunding: Program, creator: Keypair, campaign: Address) -> None:
    alice, bob = chain.wallet(sol(10)), chain.wallet(sol(10))
    crowdfunding.back(backer=alice, campaign=campaign, amount=sol(1))
    crowdfunding.back(backer=bob, campaign=campaign, amount=sol(3))
    chain.set_time(END)
    with pytest.raises(expected_exception=TransactionFailed, match="the goal was not reached"):
        crowdfunding.collect(creator=creator, campaign=campaign)
    with pytest.raises(expected_exception=TransactionFailed, match="the campaign has ended"):
        crowdfunding.back(backer=alice, campaign=campaign, amount=1)
    crowdfunding.leave(backer=alice, campaign=campaign)
    crowdfunding.leave(backer=bob, campaign=campaign)
    assert chain.balance(alice) == chain.balance(bob) == sol(10)


def test_nobody_takes_the_pledge_of_others(chain: LocalChain, crowdfunding: Program, campaign: Address) -> None:
    alice, mallory = chain.wallet(), chain.wallet()
    crowdfunding.back(backer=alice, campaign=campaign, amount=sol(1))
    chain.set_time(END)
    pledge = crowdfunding.Pledge.address(campaign=campaign, backer=alice)
    with pytest.raises(expected_exception=TransactionFailed, match="not your pledge"):
        crowdfunding.leave(backer=mallory, campaign=campaign, pledge=pledge)


def test_wrong_campaigns(crowdfunding: Program, creator: Keypair) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="the goal must be positive"):
        crowdfunding.start(creator=creator, id=1, goal=0, ends_at=END)
    with pytest.raises(expected_exception=TransactionFailed, match="the end is in the past"):
        crowdfunding.start(creator=creator, id=1, goal=1, ends_at=START)
    crowdfunding.start(creator=creator, id=1, goal=1, ends_at=START + 1)


def test_nobody_leaves_before_the_end(chain: LocalChain, crowdfunding: Program, campaign: Address) -> None:
    alice = chain.wallet(sol(10))
    crowdfunding.back(backer=alice, campaign=campaign, amount=sol(1))
    chain.set_time(END - 1)
    with pytest.raises(expected_exception=TransactionFailed, match="the campaign is still running"):
        crowdfunding.leave(backer=alice, campaign=campaign)
    chain.set_time(END)
    crowdfunding.leave(backer=alice, campaign=campaign)
