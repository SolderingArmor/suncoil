import pytest
from conftest import START


@pytest.fixture
def m(w):
    w.admin, w.holder, w.thief = (w.chain.wallet() for _ in range(3))
    w.old, w.new = w.mint(), w.mint()
    w.m = w.pda("migration", w.admin, 1)
    w.safe = w.vault(w.new, w.m)
    w.call("start", admin=w.admin, old_mint=w.old, new_mint=w.new, migration=w.m, vault=w.safe, id=1, numerator=3, denominator=2, ends_at=START + 100)
    w.tokens(w.new, w.m, 1000)
    w.good = dict(holder=w.holder, migration=w.m, old_mint=w.old, holder_old=w.tokens(w.old, w.holder, 500), holder_new=w.tokens(w.new, w.holder), vault=w.safe)
    w.end = dict(admin=w.admin, migration=w.m, admin_new=w.tokens(w.new, w.admin), vault=w.safe)
    return w


def test_does_swap(m):
    s = m.state("Migration", m.m)
    assert (s.admin, s.old_mint, s.new_mint, s.numerator, s.denominator, s.ends_at, s.paused) == (m.admin.address, m.old, m.new, 3, 2, START + 100, False)
    m.at(99)
    m.call("swap", **m.good, amount=101)
    assert m.amount(m.good["holder_old"]) == 399 and m.amount(m.good["holder_new"]) == 151 and m.chain.mint(m.old).supply == 399


def test_does_pause_and_finish(m):
    m.call("set_paused", admin=m.admin, migration=m.m, paused=True)
    m.denied("swap", **m.good, amount=10)
    m.call("set_paused", admin=m.admin, migration=m.m, paused=False)
    m.call("swap", **m.good, amount=10)
    m.at(100)
    m.denied("swap", **m.good, amount=10)
    rent, before = m.sol(m.m) + m.sol(m.safe), m.sol(m.admin)
    m.call("finish", **m.end)
    assert m.gone(m.m) and m.gone(m.safe) and m.sol(m.admin) == before + rent and m.amount(m.end["admin_new"]) == 985


def test_does_limits(m):
    p = m.pda("migration", m.admin, 2)
    other = dict(admin=m.admin, old_mint=m.old, new_mint=m.new, migration=p, vault=m.vault(m.new, p), id=2)
    m.denied("start", **other, numerator=0, denominator=1, ends_at=START + 9)
    m.denied("start", **other, numerator=1, denominator=0, ends_at=START + 9)
    m.denied("start", **other, numerator=1, denominator=1, ends_at=START)
    m.denied("start", **{**other, "old_mint": m.new}, numerator=1, denominator=1, ends_at=START + 9)
    m.denied("swap", **m.good, amount=0)


def test_does_huge_numbers(m):
    p, big = m.pda("migration", m.admin, 3), 2**63
    safe = m.vault(m.new, p)
    m.call("start", admin=m.admin, old_mint=m.old, new_mint=m.new, migration=p, vault=safe, id=3, numerator=big, denominator=big + 1, ends_at=START + 9)
    m.tokens(m.new, p, 10**18)
    m.tokens(m.old, m.holder, 10**18)
    before = m.amount(m.good["holder_new"])
    m.call("swap", **{**m.good, "migration": p, "vault": safe}, amount=10**18)
    assert m.amount(m.good["holder_new"]) - before == 10**18 * big // (big + 1)


def test_attack_zero_result(m):
    p = m.pda("migration", m.admin, 4)
    safe = m.vault(m.new, p)
    m.call("start", admin=m.admin, old_mint=m.old, new_mint=m.new, migration=p, vault=safe, id=4, numerator=1, denominator=100, ends_at=START + 9)
    m.tokens(m.new, p, 10)
    m.denied("swap", **{**m.good, "migration": p, "vault": safe}, amount=99)
    m.call("swap", **{**m.good, "migration": p, "vault": safe}, amount=100)


def test_attack_worthless_token(m):
    fake = m.chain.create_mint(authority=m.thief, decimals=6)
    worthless = m.chain.mint_tokens(mint=fake, owner=m.thief, authority=m.thief, amount=500)
    mine = m.tokens(m.new, m.thief)
    bad = dict(holder=m.thief, migration=m.m, old_mint=fake, holder_old=worthless, holder_new=mine, vault=m.safe)
    m.denied("swap", **bad, amount=100)
    m.denied("swap", **{**bad, "old_mint": m.old}, amount=100)
    m.denied("swap", **{**bad, "migration": m.fake("Migration", m.m, old_mint=fake)}, amount=100)


def test_attack_others(m):
    mine = m.tokens(m.new, m.thief)
    m.denied("swap", **{**m.good, "holder": m.thief, "holder_new": mine}, amount=100)
    m.denied_unsigned("swap", m.holder, **{**m.good, "holder_new": mine}, amount=100)
    m.denied("set_paused", admin=m.thief, migration=m.m, paused=True)
    m.denied_unsigned("set_paused", m.admin, admin=m.admin, migration=m.m, paused=True)
    m.denied("finish", **m.end)
    m.at(99)
    m.denied("finish", **m.end)
    m.at(100)
    m.denied("finish", **{**m.end, "admin": m.thief, "admin_new": mine})
    m.denied_unsigned("finish", m.admin, **{**m.end, "admin_new": mine})


def test_attack_wrong_vault(m):
    """The admin's tokens must not get lost because another account was passed."""
    m.at(100)
    m.denied("finish", **{**m.end, "vault": m.tokens(m.new, m.thief, 5)})
    m.denied("finish", **{**m.end, "vault": m.tokens(m.new, m.admin, 5)})
    m.call("finish", **m.end)


def test_block_vault_exists(m):
    p = m.pda("migration", m.admin, 7)
    m.tokens(m.new, p)
    m.call("start", admin=m.admin, old_mint=m.old, new_mint=m.new, migration=p, vault=m.vault(m.new, p), id=7, numerator=1, denominator=1, ends_at=START + 9)
