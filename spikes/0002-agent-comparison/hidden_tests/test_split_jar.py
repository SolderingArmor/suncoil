import pytest


@pytest.fixture
def j(w):
    w.creator, w.partner, w.fan, w.thief = (w.chain.wallet() for _ in range(4))
    w.jar = w.pda("jar", w.creator, 1)
    w.call("open", creator=w.creator, partner=w.partner.address, jar=w.jar, id=1, partner_bps=3333)
    return w


def test_does_life(j):
    a, b = j.sol(j.creator), j.sol(j.partner)
    j.call("tip", tipper=j.fan, jar=j.jar, amount=100)
    s = j.state("Jar", j.jar)
    assert (s.creator, s.partner, s.partner_bps, s.creator_due, s.partner_due) == (j.creator.address, j.partner.address, 3333, 67, 33)
    j.call("change_split", creator=j.creator, partner=j.partner, jar=j.jar, partner_bps=10000)
    j.call("tip", tipper=j.fan, jar=j.jar, amount=7)
    j.call("withdraw", member=j.partner, jar=j.jar)
    j.call("withdraw", member=j.creator, jar=j.jar)
    assert (j.sol(j.creator) - a, j.sol(j.partner) - b) == (67, 40)
    j.denied("withdraw", member=j.creator, jar=j.jar)
    j.call("tip", tipper=j.fan, jar=j.jar, amount=9)
    j.call("withdraw", member=j.partner, jar=j.jar)


def test_does_limits(j):
    jar = j.pda("jar", j.creator, 2)
    j.denied("open", creator=j.creator, partner=j.partner.address, jar=jar, id=2, partner_bps=10001)
    j.denied("open", creator=j.creator, partner=j.creator.address, jar=jar, id=2, partner_bps=5)
    j.denied("tip", tipper=j.fan, jar=j.jar, amount=0)
    j.denied("change_split", creator=j.creator, partner=j.partner, jar=j.jar, partner_bps=10001)


def test_does_big_tip(j):
    j.chain.airdrop(address=j.fan, lamports=10**17)
    j.call("tip", tipper=j.fan, jar=j.jar, amount=10**17)
    assert j.state("Jar", j.jar).partner_due == 10**17 * 3333 // 10000


def test_attack_withdraw(j):
    j.call("tip", tipper=j.fan, jar=j.jar, amount=10**9)
    j.denied("withdraw", member=j.thief, jar=j.jar)
    j.denied_unsigned("withdraw", j.partner, member=j.partner, jar=j.jar)
    j.denied("withdraw", member=j.thief, jar=j.fake("Jar", j.jar, creator=j.thief.address))
    j.call("withdraw", member=j.partner, jar=j.jar)
    j.denied("withdraw", member=j.partner, jar=j.jar)


def test_attack_split(j):
    j.denied("change_split", creator=j.creator, partner=j.thief, jar=j.jar, partner_bps=0)
    j.denied("change_split", creator=j.thief, partner=j.partner, jar=j.jar, partner_bps=0)
    j.denied("change_split", creator=j.creator, partner=j.creator, jar=j.jar, partner_bps=0)
    j.denied_unsigned("change_split", j.partner, creator=j.creator, partner=j.partner, jar=j.jar, partner_bps=0)
    j.denied_unsigned("change_split", j.creator, creator=j.creator, partner=j.partner, jar=j.jar, partner_bps=0)


def test_block_prefunded_address(j):
    jar = j.pda("jar", j.creator, 7)
    j.chain.transfer(source=j.thief, target=jar, lamports=1_000_000)
    j.call("open", creator=j.creator, partner=j.partner.address, jar=jar, id=7, partner_bps=1)
