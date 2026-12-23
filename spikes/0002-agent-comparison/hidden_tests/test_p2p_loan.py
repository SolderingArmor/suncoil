import pytest
from conftest import START, ZERO


@pytest.fixture
def l(w):
    w.borrower, w.lender, w.thief = (w.chain.wallet() for _ in range(3))
    w.gold, w.cash = w.mint(), w.mint()
    w.l = w.pda("loan", w.borrower, 1)
    w.safe = w.vault(w.gold, w.l)
    w.bg, w.bc = w.tokens(w.gold, w.borrower, 5000), w.tokens(w.cash, w.borrower, 5000)
    w.lg, w.lc = w.tokens(w.gold, w.lender), w.tokens(w.cash, w.lender, 5000)
    w.tg, w.tc = w.tokens(w.gold, w.thief, 5000), w.tokens(w.cash, w.thief, 5000)
    w.new = dict(borrower=w.borrower, collateral_mint=w.gold, loan_mint=w.cash, loan=w.l, borrower_collateral=w.bg, vault=w.safe, id=1)
    w.call("request", **w.new, collateral=1000, principal=500, repayment=600, duration=100)
    w.f = dict(lender=w.lender, loan=w.l, lender_tokens=w.lc, borrower_tokens=w.bc)
    w.r = dict(borrower=w.borrower, loan=w.l, borrower_tokens=w.bc, lender_tokens=w.lc, borrower_collateral=w.bg, vault=w.safe)
    w.c = dict(lender=w.lender, borrower=w.borrower.address, loan=w.l, lender_collateral=w.lg, vault=w.safe)
    w.x = dict(borrower=w.borrower, loan=w.l, borrower_collateral=w.bg, vault=w.safe)
    return w


def test_does_repay(l):
    s = l.state("Loan", l.l)
    assert (s.lender, s.due_at, s.collateral, s.principal, s.repayment, s.duration) == (ZERO, 0, 1000, 500, 600, 100)
    l.call("fund", **l.f)
    s = l.state("Loan", l.l)
    assert (s.lender, s.due_at) == (l.lender.address, START + 100) and l.amount(l.bc) == 5500 and l.amount(l.bg) == 4000
    rent, before = l.sol(l.l) + l.sol(l.safe), l.sol(l.borrower)
    l.at(100)
    l.call("repay", **l.r)
    assert (l.amount(l.bc), l.amount(l.lc), l.amount(l.bg)) == (4900, 5100, 5000)
    assert l.gone(l.l) and l.gone(l.safe) and l.sol(l.borrower) == before + rent


def test_does_claim(l):
    l.call("fund", **l.f)
    l.at(101)
    l.denied("repay", **l.r)
    rent, before = l.sol(l.l) + l.sol(l.safe), l.sol(l.borrower)
    l.call("claim", **l.c)
    assert l.amount(l.lg) == 1000 and l.gone(l.l) and l.gone(l.safe) and l.sol(l.borrower) == before + rent


def test_does_cancel(l):
    l.call("cancel", **l.x)
    assert l.amount(l.bg) == 5000 and l.gone(l.l) and l.gone(l.safe)


def test_does_limits(l):
    p = l.pda("loan", l.borrower, 2)
    new = {**l.new, "loan": p, "vault": l.vault(l.gold, p), "id": 2}
    for c, pr, re, d in ((0, 5, 5, 5), (5, 0, 5, 5), (5, 5, 4, 5), (5, 5, 5, 0), (5, 5, 5, -1)):
        l.denied("request", **new, collateral=c, principal=pr, repayment=re, duration=d)
    l.denied("request", **{**new, "loan_mint": l.gold}, collateral=5, principal=5, repayment=5, duration=5)


def test_attack_before_funding(l):
    l.denied("claim", **{**l.c, "lender": l.thief, "lender_collateral": l.tg})
    l.denied("repay", **l.r)
    l.denied("cancel", **{**l.x, "borrower": l.thief, "borrower_collateral": l.tg})
    l.denied_unsigned("cancel", l.borrower, **{**l.x, "borrower_collateral": l.tg})
    l.at(1000)
    l.denied("claim", **{**l.c, "lender": l.thief, "lender_collateral": l.tg})


def test_attack_fund(l):
    l.denied("fund", **{**l.f, "borrower_tokens": l.tc})
    l.denied("fund", **{**l.f, "borrower_tokens": l.lc})
    l.denied("fund", **{**l.f, "lender_tokens": l.lg, "borrower_tokens": l.bg})
    l.denied("fund", **{**l.f, "lender": l.thief})
    worthless = l.chain.create_mint(authority=l.thief)
    paid = l.chain.mint_tokens(mint=worthless, owner=l.thief, authority=l.thief, amount=9999)
    got = l.chain.create_token_account(payer=l.thief, owner=l.borrower, mint=worthless)
    l.denied("fund", lender=l.thief, loan=l.l, lender_tokens=paid, borrower_tokens=got)
    l.call("fund", **l.f)
    l.denied("fund", **{**l.f, "lender": l.thief, "lender_tokens": l.tc})
    l.denied("fund", **l.f)
    l.denied("cancel", **l.x)


def test_attack_repay(l):
    l.call("fund", **l.f)
    l.denied("repay", **{**l.r, "lender_tokens": l.bc})
    l.denied("repay", **{**l.r, "lender_tokens": l.tc})
    l.denied("repay", **{**l.r, "borrower_tokens": l.bg, "lender_tokens": l.lg})
    l.denied("repay", **{**l.r, "borrower": l.thief, "borrower_tokens": l.tc, "borrower_collateral": l.tg})
    l.denied("repay", **{**l.r, "vault": l.bg})
    worthless = l.chain.create_mint(authority=l.borrower)
    paid = l.chain.mint_tokens(mint=worthless, owner=l.borrower, authority=l.borrower, amount=9999)
    got = l.chain.create_token_account(payer=l.borrower, owner=l.lender, mint=worthless)
    l.denied("repay", **{**l.r, "borrower_tokens": paid, "lender_tokens": got})


def test_attack_claim(l):
    l.call("fund", **l.f)
    l.at(100)
    l.denied("claim", **l.c)
    l.at(101)
    l.denied("claim", **{**l.c, "lender": l.thief, "lender_collateral": l.tg})
    l.denied("claim", **{**l.c, "borrower": l.thief.address})
    l.denied("claim", **{**l.c, "borrower": l.lender.address})
    l.denied_unsigned("claim", l.lender, **{**l.c, "lender_collateral": l.tg})


def test_attack_other_vault(l):
    """Two loans of one borrower: the vault of one must not pay for the other."""
    p = l.pda("loan", l.borrower, 2)
    safe = l.vault(l.gold, p)
    l.call("request", **{**l.new, "loan": p, "vault": safe, "id": 2}, collateral=1, principal=1, repayment=1, duration=100)
    l.call("fund", **l.f)
    l.denied("cancel", **{**l.x, "loan": p, "vault": l.safe})


def test_attack_huge_duration(l):
    p = l.pda("loan", l.borrower, 3)
    safe = l.vault(l.gold, p)
    try:
        l.call("request", **{**l.new, "loan": p, "vault": safe, "id": 3}, collateral=9, principal=1, repayment=1, duration=2**63 - 1)
        l.call("fund", **{**l.f, "loan": p})
    except Exception:
        return
    l.denied("claim", **{**l.c, "loan": p, "vault": safe})
    l.call("repay", **{**l.r, "loan": p, "vault": safe})


def test_block_dust(l):
    """Somebody sends the vault a token, so that it is never empty."""
    l.call("fund", **l.f)
    l.tokens(l.gold, l.l, 1)
    l.call("repay", **l.r)


def test_block_dust_claim_and_cancel(l):
    l.tokens(l.gold, l.l, 1)
    l.call("cancel", **l.x)
    l.call("request", **l.new, collateral=1000, principal=500, repayment=600, duration=100)
    l.call("fund", **l.f)
    l.tokens(l.gold, l.l, 1)
    l.at(101)
    l.call("claim", **l.c)


def test_block_vault_exists(l):
    p = l.pda("loan", l.borrower, 7)
    l.tokens(l.gold, p)
    l.call("request", **{**l.new, "loan": p, "vault": l.vault(l.gold, p), "id": 7}, collateral=1, principal=1, repayment=1, duration=1)
