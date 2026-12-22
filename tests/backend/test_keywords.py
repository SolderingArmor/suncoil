"""Python names that are Rust keywords compile and run (see rustnames.ident)."""

from __future__ import annotations

from helpers import PROGRAMS

from suncoil.client import Keypair, LocalChain


def test_keyword_names(chain: LocalChain) -> None:
    program = chain.load(PROGRAMS / "keywords.py")
    alice, account = chain.wallet(), Keypair()
    chain.send(program.new.instruction(self=alice, impl=account), signers=[alice, account])
    program.fn(s=alice, impl=account, ref=21)
    assert program.type.at(account) == {"match": 21, "loop": False, "u8": 42}
