import random

import pytest
from conftest import START


@pytest.fixture
def c(w):
    w.creator = w.chain.wallet()
    w.people = [w.chain.wallet() for _ in range(5)]
    w.m = w.mint()
    w.purse = {p.address: w.tokens(w.m, p, 10**6) for p in w.people}

    def pool(id):
        p = w.pda("pool", w.creator, id)
        return p, dict(creator=w.creator, mint=w.m, pool=p, vault=w.vault(w.m, p), id=id)
    w.pool = pool
    w.p, new = pool(1)
    w.call("create_pool", **new, end_time=START + 100)
    w.safe = w.vault(w.m, w.p)
    w.who = lambda p: dict(owner=p, pool=w.p, member=w.pda("member", w.p, p), owner_tokens=w.purse[p.address], vault=w.safe)
    w.join = lambda p, n: w.call("join", **w.who(p), amount=n)

    def out(name, p):
        before = w.amount(w.purse[p.address])
        w.call(name, **w.who(p))
        assert w.gone(w.pda("member", w.p, p))
        return w.amount(w.purse[p.address]) - before
    w.out = out
    return w


def close(got, wanted, off=2):
    return wanted - off <= got <= wanted


def test_does_life(c):
    a, b, d, e, _ = c.people
    c.join(a, 1000)
    c.join(b, 3000)
    c.join(d, 995)
    s = c.state("Pool", c.p)
    assert (s.creator, s.mint, s.total, s.end_time) == (c.creator.address, c.m, 4995, START + 100)
    assert c.state("Member", c.pda("member", c.p, a)).amount == 1000
    assert c.out("leave", d) == 995 - 100  # rounded up; 25 and 75 for the others
    assert c.state("Pool", c.p).total == 4000
    c.join(e, 4000)  # gets nothing of the past
    c.at(100)
    assert close(c.out("finish", a), 1025) and close(c.out("finish", b), 3075) and c.out("finish", e) == 4000


def test_does_leave_with_earnings(c):
    a, b, d, *_ = c.people
    for p in (a, b, d):
        c.join(p, 1000)
    c.out("leave", d)  # 50 each
    assert close(c.out("leave", a), 900 + 50)
    c.at(100)
    assert close(c.out("finish", b), 1000 + 50 + 100, 4)


def test_does_last_one_pays_nothing(c):
    a, b, *_ = c.people
    c.join(a, 777)
    assert c.out("leave", a) == 777
    c.join(b, 10)
    c.at(100)
    assert c.out("finish", b) == 10


def test_does_join_again(c):
    a, b, d, *_ = c.people
    c.join(a, 1000)
    c.join(b, 1000)
    c.join(d, 1000)
    c.out("leave", d)
    c.join(a, 9000)  # keeps 50, and nothing more
    assert c.state("Member", c.pda("member", c.p, a)).amount == 10000
    c.at(100)
    assert close(c.out("finish", a), 10050) and close(c.out("finish", b), 1050)


def test_does_limits(c):
    a = c.people[0]
    p, new = c.pool(2)
    c.denied("create_pool", **new, end_time=START)
    c.denied("join", **c.who(a), amount=0)
    c.join(a, 5)
    c.denied("finish", **c.who(a))
    c.at(100)
    c.denied("join", **c.who(a), amount=5)
    c.denied("leave", **c.who(a))


@pytest.mark.parametrize("seed", range(6))
def test_attack_everybody_can_be_paid(c, seed):
    """Random joins and leaves against a model; in the end the vault pays all."""
    rnd = random.Random(seed)
    deposit, earned, events = {}, {}, {}
    for _ in range(30):
        p = rnd.choice(c.people)
        key = p.address
        if key in deposit and rnd.random() < 0.5:
            amount, extra, count = deposit.pop(key), earned.pop(key), events.pop(key)
            others = sum(deposit.values())
            penalty = (amount + 9) // 10 if others else 0
            assert close(c.out("leave", p), amount - penalty + extra, 2 * count + 1)
            for k in deposit:
                earned[k] += penalty * deposit[k] / others
                events[k] += 1
        else:
            amount = rnd.choice([1, 3, 7, 1000, 12345])
            c.join(p, amount)
            deposit[key] = deposit.get(key, 0) + amount
            earned.setdefault(key, 0)
            events.setdefault(key, 0)
    c.at(100)
    for p in c.people:
        if p.address in deposit:
            assert close(c.out("finish", p), deposit[p.address] + earned[p.address], 2 * events[p.address] + 1)


def test_attack_others(c):
    a, b, *_ = c.people
    c.join(a, 1000)
    c.join(b, 1000)
    c.denied("leave", **{**c.who(a), "owner": b, "owner_tokens": c.purse[b.address]})
    c.denied_unsigned("leave", a, **{**c.who(a), "owner_tokens": c.purse[b.address]})
    fake = c.fake("Member", c.pda("member", c.p, a), owner=b.address, amount=2000)
    c.denied("leave", **{**c.who(b), "member": fake})
    c.at(100)
    c.denied("finish", **{**c.who(a), "owner": b, "owner_tokens": c.purse[b.address]})
    c.out("finish", a)
    c.denied("finish", **c.who(a))


def test_attack_member_of_other_pool(c):
    a, b, *_ = c.people
    p, new = c.pool(2)
    c.call("create_pool", **new, end_time=START + 10)
    other = dict(owner=a, pool=p, member=c.pda("member", p, a), owner_tokens=c.purse[a.address], vault=c.vault(c.m, p))
    c.call("join", **other, amount=5000)
    c.join(b, 9000)
    c.denied("leave", **{**other, "pool": c.p, "vault": c.safe})
    c.denied("leave", **{**other, "vault": c.safe})
    c.at(10)
    c.denied("finish", **{**other, "vault": c.safe})
    c.call("finish", **other)


def test_attack_join_without_paying(c):
    a, b, *_ = c.people
    mine = c.purse[a.address]
    c.denied("join", **{**c.who(a), "vault": mine}, amount=100)
    fake = c.chain.create_mint(authority=a)
    worthless = c.chain.mint_tokens(mint=fake, owner=a, authority=a, amount=1000)
    c.denied("join", **{**c.who(a), "owner_tokens": worthless}, amount=100)
    second = c.chain.create_token_account(payer=a, owner=c.p, mint=fake)
    c.denied("join", **{**c.who(a), "owner_tokens": worthless, "vault": second}, amount=100)


def test_attack_sent_tokens(c):
    """Tokens sent to the vault must not break the shares."""
    a, b, *_ = c.people
    c.join(a, 100)
    c.tokens(c.m, c.p, 12345)
    c.join(b, 100)
    assert c.out("leave", a) == 90
    c.at(100)
    assert close(c.out("finish", b), 110)


def test_block_tiny_member(c):
    """One unit left in the pool, then a large penalty: nobody is stuck."""
    a, b, d, *_ = c.people
    c.join(a, 1)
    c.join(b, 10**6)
    c.out("leave", b)
    c.join(b, 9 * 10**5)
    c.join(d, 10**6)
    c.out("leave", d)
    c.at(100)
    c.out("finish", b)
    c.out("finish", a)


def test_block_vault_exists(c):
    p, new = c.pool(7)
    c.tokens(c.m, p)
    c.call("create_pool", **new, end_time=START + 9)
