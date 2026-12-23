import pytest
from conftest import START, ZERO


@pytest.fixture
def v(w):
    w.owner, w.guard, w.friend, w.thief = (w.chain.wallet() for _ in range(4))
    w.v = w.pda("vault", w.owner, 1)
    w.call("create", creator=w.owner, guardian=w.guard.address, vault=w.v, id=1, delay=100)
    w.call("deposit", payer=w.friend, vault=w.v, amount=1000)
    w.request = lambda amount=400, to=None, owner=None: w.call("request", owner=owner or w.owner, vault=w.v, amount=amount, to=(to or w.friend).address)
    w.read = lambda: w.state("Vault", w.v)
    w.run = dict(owner=w.owner, to=w.friend.address, vault=w.v)
    return w


def test_does_payment(v):
    s = v.read()
    assert (s.creator, s.owner, s.pending_owner, s.guardian, s.delay, s.frozen, s.balance, s.request_amount) == (
        v.owner.address, v.owner.address, ZERO, v.guard.address, 100, False, 1000, 0)
    v.request()
    s = v.read()
    assert (s.request_amount, s.request_to, s.request_ready_at) == (400, v.friend.address, START + 100)
    before = v.sol(v.friend)
    v.at(100)
    v.call("execute", **v.run)
    assert v.sol(v.friend) == before + 400 and v.read().balance == 600 and v.read().request_amount == 0
    v.denied("execute", **v.run)


def test_does_owner_change(v):
    v.call("propose_owner", owner=v.owner, vault=v.v, new_owner=v.friend.address)
    v.request()
    v.call("accept_owner", new_owner=v.friend, vault=v.v)
    s = v.read()
    assert (s.owner, s.pending_owner, s.request_amount) == (v.friend.address, ZERO, 0)
    v.denied("request", owner=v.owner, vault=v.v, amount=1, to=v.owner.address)
    v.denied("accept_owner", new_owner=v.friend, vault=v.v)
    v.request(owner=v.friend)


def test_does_freeze(v):
    v.request()
    v.call("freeze", guardian=v.guard, vault=v.v)
    assert v.read().frozen and v.read().request_amount == 0
    v.denied("request", owner=v.owner, vault=v.v, amount=1, to=v.owner.address)
    v.call("unfreeze", owner=v.owner, guardian=v.guard, vault=v.v)
    v.at(200)
    v.denied("execute", **v.run)
    v.request()


def test_does_limits(v):
    other = dict(vault=v.pda("vault", v.owner, 2), id=2)
    v.denied("create", creator=v.owner, guardian=v.guard.address, **other, delay=-1)
    v.denied("create", creator=v.owner, guardian=v.owner.address, **other, delay=1)
    v.denied("deposit", payer=v.friend, vault=v.v, amount=0)
    v.denied("request", owner=v.owner, vault=v.v, amount=0, to=v.friend.address)
    v.denied("propose_owner", owner=v.owner, vault=v.v, new_owner=v.guard.address)
    v.call("propose_owner", owner=v.owner, vault=v.v, new_owner=v.friend.address)
    v.call("propose_owner", owner=v.owner, vault=v.v, new_owner=ZERO)
    v.denied("accept_owner", new_owner=v.friend, vault=v.v)


def test_attack_execute(v):
    v.request()
    v.at(99)
    v.denied("execute", **v.run)
    v.at(100)
    v.denied("execute", **{**v.run, "to": v.thief.address})
    v.denied("execute", **{**v.run, "owner": v.thief})
    v.denied_unsigned("execute", v.owner, **v.run)
    v.request()  # the delay starts again
    v.denied("execute", **v.run)


def test_attack_more_than_balance(v):
    v.chain.transfer(source=v.friend, target=v.v, lamports=5000)
    v.request(amount=1001)
    v.at(100)
    v.denied("execute", **v.run)
    v.request(amount=1000)
    v.at(200)
    v.call("execute", **v.run)


def test_attack_roles(v):
    v.denied("request", owner=v.thief, vault=v.v, amount=1, to=v.thief.address)
    v.denied("request", owner=v.guard, vault=v.v, amount=1, to=v.thief.address)
    v.denied_unsigned("request", v.owner, owner=v.owner, vault=v.v, amount=1, to=v.thief.address)
    v.denied("propose_owner", owner=v.thief, vault=v.v, new_owner=v.thief.address)
    v.denied("accept_owner", new_owner=v.thief, vault=v.v)
    v.call("propose_owner", owner=v.owner, vault=v.v, new_owner=v.friend.address)
    v.denied("accept_owner", new_owner=v.thief, vault=v.v)
    v.denied_unsigned("accept_owner", v.friend, new_owner=v.friend, vault=v.v)
    v.denied("freeze", guardian=v.thief, vault=v.v)
    v.denied("freeze", guardian=v.owner, vault=v.v)
    v.call("freeze", guardian=v.guard, vault=v.v)
    v.denied("unfreeze", owner=v.thief, guardian=v.guard, vault=v.v)
    v.denied("unfreeze", owner=v.owner, guardian=v.thief, vault=v.v)
    v.denied_unsigned("unfreeze", v.guard, owner=v.owner, guardian=v.guard, vault=v.v)
    v.denied_unsigned("unfreeze", v.owner, owner=v.owner, guardian=v.guard, vault=v.v)


def test_attack_nobody_is_not_an_owner(v):
    v.denied_unsigned("accept_owner", v.thief, new_owner=v.thief, vault=v.v)
    v.denied("execute", owner=v.owner, to=ZERO, vault=v.v)


def test_attack_huge_delay(v):
    other = v.pda("vault", v.owner, 5)
    try:
        v.call("create", creator=v.owner, guardian=v.guard.address, vault=other, id=5, delay=2**63 - 1)
        v.call("deposit", payer=v.friend, vault=other, amount=1000)
        v.call("request", owner=v.owner, vault=other, amount=1000, to=v.owner.address)
    except Exception:
        return
    v.denied("execute", owner=v.owner, to=v.owner.address, vault=other)


def test_block_prefunded_address(v):
    other = v.pda("vault", v.owner, 7)
    v.chain.transfer(source=v.thief, target=other, lamports=1_000_000)
    v.call("create", creator=v.owner, guardian=v.guard.address, vault=other, id=7, delay=0)
