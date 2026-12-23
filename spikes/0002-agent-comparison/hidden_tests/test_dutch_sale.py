import pytest
from conftest import START

M = 1_000_000


@pytest.fixture
def d(w):
    w.seller, w.buyer, w.thief = (w.chain.wallet() for _ in range(3))
    w.m = w.mint()
    w.st, w.bt, w.tt = w.tokens(w.m, w.seller, 100 * M), w.tokens(w.m, w.buyer), w.tokens(w.m, w.thief, 5)

    def sale(id, **changes):
        p = w.pda("sale", w.seller, id)
        terms = {**dict(amount=10 * M, start_price=1000, end_price=100, start_time=START + 100, end_time=START + 200), **changes}
        w.call("open", seller=w.seller, mint=w.m, sale=p, seller_tokens=w.st, vault=w.vault(w.m, p), id=id, **terms)
        return p
    w.sale = sale
    w.s = sale(1)
    w.b = lambda s=None: dict(buyer=w.buyer, seller=w.seller.address, sale=s or w.s, buyer_tokens=w.bt, vault=w.vault(w.m, s or w.s))
    w.x = dict(seller=w.seller, sale=w.s, seller_tokens=w.st, vault=w.vault(w.m, w.s))
    return w


@pytest.mark.parametrize("second,price", [(100, 1000), (101, 991), (150, 550), (200, 100), (9999, 100)])
def test_does_price(d, second, price):
    d.at(second)
    a, b = d.sol(d.seller), d.sol(d.buyer)
    d.denied("buy", **d.b(), amount=2 * M, max_cost=2 * price - 1)
    d.call("buy", **d.b(), amount=2 * M, max_cost=2 * price)
    assert d.sol(d.seller) - a == 2 * price == b - d.sol(d.buyer) and d.amount(d.bt) == 2 * M
    assert d.state("Sale", d.s).remaining == 8 * M


def test_does_rounding(d):
    s = d.sale(2, start_price=1000, end_price=999, start_time=START, end_time=START + 3)
    d.at(2)  # 1000 - 0
    before = d.sol(d.seller)
    d.call("buy", **d.b(s), amount=1001, max_cost=2)
    assert d.sol(d.seller) - before == 2


def test_does_cancel(d):
    d.at(100)
    d.call("buy", **d.b(), amount=M, max_cost=1000)
    rent, before = d.sol(d.s) + d.sol(d.x["vault"]), d.sol(d.seller)
    d.call("cancel", **d.x)
    assert d.gone(d.s) and d.gone(d.x["vault"]) and d.sol(d.seller) == before + rent and d.amount(d.st) == 99 * M


def test_does_sell_out(d):
    d.at(200)
    d.call("buy", **d.b(), amount=10 * M, max_cost=1000)
    d.denied("buy", **d.b(), amount=1, max_cost=1000)
    d.call("cancel", **d.x)


def test_does_limits(d):
    for change in (dict(amount=0), dict(end_price=0), dict(end_price=1001), dict(end_time=START + 100), dict(end_time=START)):
        with pytest.raises(Exception):
            d.sale(3, **change)
    d.at(150)
    d.denied("buy", **d.b(), amount=0, max_cost=1000)
    d.denied("buy", **d.b(), amount=10 * M + 1, max_cost=10**9)


def test_does_huge_numbers(d):
    top = 2**64 - 1
    s = d.sale(4, amount=M, start_price=top, end_price=1, start_time=0, end_time=2**62)
    d.at(0)
    cost = -(-1 * (top - (top - 1) * START // 2**62) // M)
    d.chain.airdrop(address=d.buyer, lamports=2 * cost)
    before = d.sol(d.seller)
    d.call("buy", **d.b(s), amount=1, max_cost=top)
    assert d.sol(d.seller) - before == cost


def test_attack_early_and_free(d):
    d.at(99)
    d.denied("buy", **d.b(), amount=M, max_cost=10**9)
    d.at(200)
    before = d.sol(d.seller)
    d.call("buy", **d.b(), amount=1, max_cost=5)
    assert d.sol(d.seller) == before + 1


def test_attack_far_apart_times(d):
    """A time span beyond i64 must not lock tokens or give a wrong price."""
    try:
        s = d.sale(5, start_time=-2**63, end_time=2**63 - 1)
    except Exception:
        return
    d.call("cancel", **{**d.x, "sale": s, "vault": d.vault(d.m, s)})


def test_attack_pay_somebody_else(d):
    d.at(100)
    d.denied("buy", **{**d.b(), "seller": d.thief.address}, amount=M, max_cost=1000)
    d.denied("buy", **{**d.b(), "seller": d.buyer.address}, amount=M, max_cost=1000)
    d.denied_unsigned("buy", d.buyer, **d.b(), amount=M, max_cost=1000)
    d.denied("buy", **{**d.b(), "vault": d.tt}, amount=5, max_cost=1000)
    d.denied("buy", **{**d.b(), "sale": d.fake("Sale", d.s, end_price=1, start_price=1)}, amount=5, max_cost=1000)


def test_attack_cancel(d):
    d.denied("cancel", **{**d.x, "seller": d.thief, "seller_tokens": d.tt})
    d.denied_unsigned("cancel", d.seller, **{**d.x, "seller_tokens": d.tt})
    d.denied("cancel", **{**d.x, "vault": d.st})
    d.call("cancel", **d.x)
    d.denied("cancel", **d.x)


def test_attack_other_sale(d):
    """Pay the price of a cheap sale, take tokens of an expensive one."""
    cheap = d.sale(6, start_price=1, end_price=1)
    d.at(150)
    d.denied("buy", **{**d.b(cheap), "vault": d.vault(d.m, d.s)}, amount=M, max_cost=10**6)


def test_block_dust(d):
    d.tokens(d.m, d.s, 1)
    d.call("cancel", **d.x)


def test_block_vault_exists(d):
    d.tokens(d.m, d.pda("sale", d.seller, 7))
    d.sale(7)
