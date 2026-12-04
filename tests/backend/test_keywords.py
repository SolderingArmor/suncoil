"""Python names that are Rust keywords compile and run (see rust.ident)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from solders.keypair import Keypair
from svm import Env, Program, ok

PROGRAM = Path(__file__).resolve().parent / "programs/keywords.py"


def test_keyword_names(compiled: Callable[[Path], Program]) -> None:
    env = Env(compiled(PROGRAM))
    acc = Keypair()
    ok(env.send(env.p.ix("new", {"self": env.payer.pubkey(), "impl": acc.pubkey()}), env.payer, acc))
    ok(env.send(env.p.ix("fn", {"s": env.payer.pubkey(), "impl": acc.pubkey()}, ref=21)))
    assert env.state("type", acc.pubkey()) == {"match": 21, "loop": False, "u8": 42}
