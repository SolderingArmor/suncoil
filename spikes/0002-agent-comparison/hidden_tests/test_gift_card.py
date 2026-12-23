import pytest
from conftest import START


@pytest.fixture
def g(w):
    w.issuer, w.friend, w.shop, w.thief = (w.chain.wallet() for _ in range(4))
    w.card = w.pda("card", w.issuer, 1)
    w.call("create", issuer=w.issuer, recipient=w.friend.address, card=w.card, id=1, amount=1000, expires_at=START + 100)
    w.spend = lambda amount, **o: w.call("spend", **{**dict(recipient=w.friend, shop=w.shop.address, card=w.card, amount=amount), **o})
    return w


def test_does_life(g):
    s = g.state("GiftCard", g.card)
    assert (s.issuer, s.recipient, s.id, s.balance, s.expires_at) == (g.issuer.address, g.friend.address, 1, 1000, START + 100)
    before = g.sol(g.shop)
    g.at(100)
    g.spend(400)
    g.call("top_up", payer=g.thief, card=g.card, amount=50)
    g.spend(650)
    assert g.sol(g.shop) == before + 1050 and g.state("GiftCard", g.card).balance == 0


def test_does_refund(g):
    rent, before = g.sol(g.card), g.sol(g.issuer)
    g.spend(1)
    g.at(101)
    g.call("refund", issuer=g.issuer, card=g.card)
    assert g.gone(g.card) and g.sol(g.issuer) == before + rent - 1


def test_does_limits(g):
    for amount, end in ((0, START + 5), (5, START), (5, START - 5)):
        g.denied("create", issuer=g.issuer, recipient=g.friend.address, card=g.pda("card", g.issuer, 2), id=2, amount=amount, expires_at=end)
    g.denied("spend", recipient=g.friend, shop=g.shop.address, card=g.card, amount=0)
    g.denied("top_up", payer=g.issuer, card=g.card, amount=0)
    g.at(101)
    g.denied("top_up", payer=g.issuer, card=g.card, amount=5)


def test_attack_spend(g):
    mine = dict(shop=g.thief.address, card=g.card, amount=10)
    g.denied("spend", recipient=g.thief, **mine)
    g.denied("spend", recipient=g.issuer, **mine)
    g.denied_unsigned("spend", g.friend, recipient=g.friend, **mine)
    g.denied("spend", recipient=g.friend, shop=g.shop.address, card=g.card, amount=1001)
    g.denied("spend", recipient=g.friend, shop=g.shop.address, card=g.card, amount=2**64 - 1)
    g.denied("spend", recipient=g.thief, shop=g.thief.address, card=g.fake("GiftCard", g.card, recipient=g.thief.address), amount=10)
    g.at(101)
    g.denied("spend", recipient=g.friend, shop=g.shop.address, card=g.card, amount=1)


def test_attack_refund(g):
    g.denied("refund", issuer=g.issuer, card=g.card)
    g.at(100)
    g.denied("refund", issuer=g.issuer, card=g.card)
    g.at(101)
    g.denied("refund", issuer=g.thief, card=g.card)
    g.denied("refund", issuer=g.friend, card=g.card)
    g.denied_unsigned("refund", g.issuer, issuer=g.issuer, card=g.card)


def test_attack_sent_sol_is_not_balance(g):
    g.chain.transfer(source=g.thief, target=g.card, lamports=5000)
    g.denied("spend", recipient=g.friend, shop=g.shop.address, card=g.card, amount=1001)
    g.spend(1000)


def test_attack_create_again(g):
    g.denied("create", issuer=g.issuer, recipient=g.thief.address, card=g.card, id=1, amount=1, expires_at=START + 9)


def test_attack_pay_itself(g):
    try:
        g.spend(400, shop=g.card)
    except Exception:
        return
    assert g.state("GiftCard", g.card).balance <= 1000


def test_block_prefunded_address(g):
    card = g.pda("card", g.issuer, 7)
    g.chain.transfer(source=g.thief, target=card, lamports=1_000_000)
    g.call("create", issuer=g.issuer, recipient=g.friend.address, card=card, id=7, amount=5, expires_at=START + 9)
