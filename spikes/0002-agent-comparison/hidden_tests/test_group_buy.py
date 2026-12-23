import pytest
from conftest import START


@pytest.fixture
def g(w):
    w.seller, w.ann, w.bob, w.thief = (w.chain.wallet() for _ in range(4))
    w.m = w.mint()
    w.purse = {p.address: w.tokens(w.m, p, 10**6) for p in (w.seller, w.ann, w.bob, w.thief)}

    def sale(id, **changes):
        p = w.pda("sale", w.seller, id)
        terms = {**dict(unit_price=10, min_units=5, max_units=8, deadline=START + 100), **changes}
        w.call("open_sale", seller=w.seller, mint=w.m, sale=p, vault=w.vault(w.m, p), id=id, **terms)
        return p
    w.sale = sale
    w.s = sale(1)
    w.o = lambda p, s=None: dict(buyer=p, sale=s or w.s, order=w.pda("order", s or w.s, p), buyer_tokens=w.purse[p.address], vault=w.vault(w.m, s or w.s))
    w.c = dict(seller=w.seller, sale=w.s, seller_tokens=w.purse[w.seller.address], vault=w.vault(w.m, w.s))
    return w


def test_does_success(g):
    g.call("order", **g.o(g.ann), units=2)
    g.call("order", **g.o(g.bob), units=3)
    g.call("order", **g.o(g.ann), units=3)
    g.denied("order", **g.o(g.bob), units=1)
    s = g.state("Sale", g.s)
    assert (s.units, s.claimed, s.unit_price) == (8, False, 10) and g.state("Order", g.pda("order", g.s, g.ann)).units == 5
    assert g.amount(g.purse[g.ann.address]) == 10**6 - 50
    g.at(100)
    g.denied("refund", **g.o(g.ann))
    g.call("claim", **g.c)
    assert g.amount(g.purse[g.seller.address]) == 10**6 + 80 and g.state("Sale", g.s).claimed
    g.denied("claim", **g.c)
    g.denied("refund", **g.o(g.ann))


def test_does_refund(g):
    g.call("order", **g.o(g.ann), units=2)
    g.call("order", **g.o(g.bob), units=2)
    g.at(100)
    g.denied("claim", **g.c)
    order = g.pda("order", g.s, g.ann)
    rent, before = g.sol(order), g.sol(g.ann)
    g.call("refund", **g.o(g.ann))
    assert g.gone(order) and g.sol(g.ann) == before + rent and g.amount(g.purse[g.ann.address]) == 10**6
    g.denied("refund", **g.o(g.ann))
    g.call("refund", **g.o(g.bob))
    g.denied("claim", **g.c)


def test_does_limits(g):
    for change in (dict(unit_price=0), dict(min_units=0), dict(max_units=4), dict(deadline=START)):
        with pytest.raises(Exception):
            g.sale(2, **change)
    g.denied("order", **g.o(g.ann), units=0)
    g.denied("order", **g.o(g.ann), units=9)
    g.at(100)
    g.denied("order", **g.o(g.ann), units=1)


def test_attack_early(g):
    g.call("order", **g.o(g.ann), units=5)
    g.at(99)
    g.denied("claim", **g.c)
    g.denied("refund", **g.o(g.ann))
    g.at(100)
    g.denied("claim", **{**g.c, "seller": g.thief, "seller_tokens": g.purse[g.thief.address]})
    g.denied_unsigned("claim", g.seller, **{**g.c, "seller_tokens": g.purse[g.thief.address]})


def test_attack_overflow(g):
    s = g.sale(3, unit_price=2**63, max_units=2**64 - 1)
    g.denied("order", **g.o(g.thief, s), units=2)
    g.denied("order", **g.o(g.thief, s), units=2**64 - 1)
    g.call("order", **g.o(g.ann), units=5)
    g.denied("order", **g.o(g.thief), units=2**64 - 1)


def test_attack_refund_of_others(g):
    g.call("order", **g.o(g.ann), units=4)
    g.at(100)
    g.denied("refund", **{**g.o(g.ann), "buyer": g.thief, "buyer_tokens": g.purse[g.thief.address]})
    g.denied_unsigned("refund", g.ann, **{**g.o(g.ann), "buyer_tokens": g.purse[g.thief.address]})


def test_attack_other_sale(g):
    """A cheap order in one sale must not take money out of another."""
    cheap = g.sale(4, unit_price=1)
    g.call("order", **g.o(g.thief, cheap), units=4)
    g.call("order", **g.o(g.ann), units=4)
    g.at(100)
    order = g.pda("order", cheap, g.thief)
    g.denied("refund", **{**g.o(g.thief), "order": order})
    g.denied("refund", **{**g.o(g.thief, cheap), "vault": g.vault(g.m, g.s)})
    g.denied("order", **{**g.o(g.thief), "order": order}, units=1)
    g.call("refund", **g.o(g.thief, cheap))
    g.call("refund", **g.o(g.ann))


def test_attack_order_without_paying(g):
    mine = g.purse[g.thief.address]
    g.denied("order", **{**g.o(g.thief), "vault": mine}, units=3)
    fake = g.chain.create_mint(authority=g.thief)
    worthless = g.chain.mint_tokens(mint=fake, owner=g.thief, authority=g.thief, amount=1000)
    second = g.chain.create_token_account(payer=g.thief, owner=g.s, mint=fake)
    g.denied("order", **{**g.o(g.thief), "buyer_tokens": worthless, "vault": second}, units=3)


def test_block_dust(g):
    g.call("order", **g.o(g.ann), units=5)
    g.tokens(g.m, g.s, 1)
    g.at(100)
    g.call("claim", **g.c)


def test_block_vault_exists(g):
    g.tokens(g.m, g.pda("sale", g.seller, 7))
    g.sale(7)
