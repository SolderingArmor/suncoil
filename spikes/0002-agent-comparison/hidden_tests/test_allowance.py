import pytest
from conftest import START

DAY = 86400
MIDNIGHT = (START // DAY + 1) * DAY - START


@pytest.fixture
def a(w):
    w.owner, w.kid, w.shop, w.thief = (w.chain.wallet() for _ in range(4))
    w.m = w.mint()
    w.t = w.pda("treasury", w.owner, 1)
    w.safe = w.vault(w.m, w.t)
    w.call("create_treasury", owner=w.owner, mint=w.m, treasury=w.t, vault=w.safe, id=1)
    w.tokens(w.m, w.t, 10000)
    w.shop_t, w.thief_t, w.owner_t = (w.tokens(w.m, p) for p in (w.shop, w.thief, w.owner))
    w.perm = w.pda("spender", w.t, w.kid)
    w.set = dict(owner=w.owner, spender=w.kid.address, treasury=w.t, permission=w.perm)
    w.s = dict(spender=w.kid, treasury=w.t, permission=w.perm, vault=w.safe, recipient_tokens=w.shop_t)
    w.w = dict(owner=w.owner, treasury=w.t, vault=w.safe, owner_tokens=w.owner_t)
    w.call("set_spender", **w.set, daily_limit=100)
    return w


def test_does_days(a):
    s = a.state("Spender", a.perm)
    assert (s.treasury, s.spender, s.daily_limit) == (a.t, a.kid.address, 100)
    a.call("spend", **a.s, amount=60)
    a.denied("spend", **a.s, amount=41)
    a.call("spend", **a.s, amount=40)
    assert a.state("Spender", a.perm).spent == 100 and a.state("Spender", a.perm).day == START // DAY
    a.at(MIDNIGHT - 1)
    a.denied("spend", **a.s, amount=1)
    a.at(MIDNIGHT)
    a.call("spend", **a.s, amount=100)
    a.denied("spend", **a.s, amount=1)
    assert a.amount(a.shop_t) == 200


def test_does_limit_change(a):
    a.call("spend", **a.s, amount=60)
    a.call("set_spender", **a.set, daily_limit=70)
    a.denied("spend", **a.s, amount=11)
    a.call("spend", **a.s, amount=10)
    a.call("set_spender", **a.set, daily_limit=5)
    a.denied("spend", **a.s, amount=1)
    a.call("set_spender", **a.set, daily_limit=75)
    a.call("spend", **a.s, amount=5)


def test_does_remove_and_withdraw(a):
    rent, before = a.sol(a.perm), a.sol(a.owner)
    a.call("remove_spender", **a.set)
    assert a.gone(a.perm) and a.sol(a.owner) == before + rent
    a.denied("spend", **a.s, amount=1)
    a.call("withdraw", **a.w, amount=10000)
    assert a.amount(a.owner_t) == 10000


def test_does_limits(a):
    a.denied("spend", **a.s, amount=0)
    a.call("set_spender", **a.set, daily_limit=2**64 - 1)
    a.denied("spend", **a.s, amount=2**64 - 1)
    a.call("spend", **a.s, amount=9000)
    a.denied("spend", **a.s, amount=2**64 - 1)


def test_attack_spend(a):
    mine = {**a.s, "recipient_tokens": a.thief_t}
    a.denied("spend", **{**mine, "spender": a.thief}, amount=1)
    a.denied_unsigned("spend", a.kid, **mine, amount=1)
    a.denied("spend", **mine, amount=101)
    a.denied("spend", **{**mine, "permission": a.fake("Spender", a.perm, daily_limit=5000)}, amount=200)


def test_attack_permission_of_other_treasury(a):
    own = a.pda("treasury", a.thief, 1)
    a.call("create_treasury", owner=a.thief, mint=a.m, treasury=own, vault=a.vault(a.m, own), id=1)
    perm = a.pda("spender", own, a.thief)
    a.call("set_spender", owner=a.thief, spender=a.thief.address, treasury=own, permission=perm, daily_limit=5000)
    steal = dict(spender=a.thief, permission=perm, recipient_tokens=a.thief_t)
    a.denied("spend", **steal, treasury=a.t, vault=a.safe, amount=5)
    a.denied("spend", **steal, treasury=own, vault=a.safe, amount=5)
    a.denied("set_spender", owner=a.thief, spender=a.kid.address, treasury=own, permission=a.perm, daily_limit=5)
    a.denied("remove_spender", owner=a.thief, spender=a.kid.address, treasury=own, permission=a.perm)
    a.denied("withdraw", owner=a.thief, treasury=own, vault=a.safe, owner_tokens=a.thief_t, amount=5)


def test_attack_owner(a):
    a.denied("withdraw", **{**a.w, "owner": a.thief, "owner_tokens": a.thief_t}, amount=1)
    a.denied("withdraw", **{**a.w, "owner": a.kid}, amount=1)
    a.denied_unsigned("withdraw", a.owner, **{**a.w, "owner_tokens": a.thief_t}, amount=1)
    mine = dict(owner=a.thief, spender=a.thief.address, treasury=a.t, permission=a.pda("spender", a.t, a.thief))
    a.denied("set_spender", **mine, daily_limit=9)
    a.denied("set_spender", **{**a.set, "owner": a.kid}, daily_limit=9999)
    a.denied("remove_spender", **{**a.set, "owner": a.thief})
    a.denied_unsigned("set_spender", a.owner, **a.set, daily_limit=9999)


def test_block_vault_exists(a):
    t = a.pda("treasury", a.owner, 7)
    a.tokens(a.m, t)
    a.call("create_treasury", owner=a.owner, mint=a.m, treasury=t, vault=a.vault(a.m, t), id=7)
