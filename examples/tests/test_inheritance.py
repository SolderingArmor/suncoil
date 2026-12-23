"""Tests for inheritance.py: signs of life, shares of SOL and tokens, and
heirs who want more than their share."""

import random
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol, token_address

DAY = 24 * 3600


@dataclass
class Family:
    chain: LocalChain
    program: Program
    owner: Keypair
    heirs: list[Keypair]
    shares: list[int]

    def shares_of_all(self) -> list[dict[str, object]]:
        return [{"person": heir, "share": share} for heir, share in zip(self.heirs, self.shares)]

    def write(self, days: int = 100) -> None:
        self.program.write_will(owner=self.owner, days=days, heirs=self.shares_of_all(), last_words="be nice")
        self.chain.airdrop(address=self.will, lamports=sol(10))

    @property
    def will(self) -> Address:
        address: Address = self.program.Will.address(owner=self.owner)
        return address

    def open(self) -> list[str]:
        printed: list[str] = self.program.open_will(will=self.will).printed
        return printed

    def inherit(self, heir: Keypair) -> int:
        returned = self.program.inherit(will=self.will, heir=heir.address).returned
        self.chain.advance(slots=1)
        return int(returned)

    def add_coin(self, amount: int) -> Address:
        coin = self.chain.create_mint(authority=self.owner, decimals=0)
        self.program.open_tokens(payer=self.owner, will=self.will, mint=coin,
                                 safe=token_address(owner=self.will, mint=coin))
        self.chain.mint_tokens(mint=coin, owner=self.will, authority=self.owner, amount=amount)
        return coin

    def inherit_tokens(self, coin: Address, heir: Keypair, safe: Address | None = None, target: Address | None = None) -> int:
        returned = self.program.inherit_tokens(
            will=self.will, token=self.program.Token.address(will=self.will, mint=coin),
            safe=safe or token_address(owner=self.will, mint=coin),
            heir=heir,
            target=target or self.chain.create_token_account(payer=self.owner, owner=heir, mint=coin)).returned
        self.chain.advance(slots=1)
        return int(returned)


@pytest.fixture
def family(chain: LocalChain) -> Family:
    chain.set_time(1_800_000_000)
    program = chain.load(Path(__file__).parents[1] / "inheritance.py")
    return Family(chain=chain, program=program, owner=chain.wallet(), heirs=[chain.wallet() for _ in range(3)],
                  shares=[5000, 3333, 1667])


def test_signs_of_life(family: Family) -> None:
    family.write()
    for action in ("alive", "send", "change_will"):
        family.chain.advance(seconds=100 * DAY)
        with pytest.raises(expected_exception=TransactionFailed, match="still has time"):
            family.open()
        choices: dict[str, dict[str, object]] = {
            "alive": {},
            "send": {"target": family.heirs[0].address, "amount": sol(1)},
            "change_will": {"heirs": family.shares_of_all(), "last_words": "x"},
        }
        arguments = choices[action]
        with pytest.raises(expected_exception=TransactionFailed, match="not your will"):
            getattr(family.program, action)(owner=family.heirs[0], will=family.will, **arguments)
        getattr(family.program, action)(owner=family.owner, will=family.will, **arguments)
    family.chain.advance(seconds=100 * DAY + 1)
    with pytest.raises(expected_exception=TransactionFailed, match="open the will first"):
        family.inherit(family.heirs[0])
    assert family.open() == ["x"]
    with pytest.raises(expected_exception=TransactionFailed, match="the heirs have it"):
        family.program.tear_up(owner=family.owner, will=family.will)
    with pytest.raises(expected_exception=TransactionFailed, match="open already"):
        family.open()


def test_shares(family: Family) -> None:
    family.write()
    coin = family.add_coin(1001)
    family.chain.advance(seconds=101 * DAY)
    family.open()
    first, second, third = family.heirs
    before = [family.chain.balance(heir) for heir in family.heirs]
    assert family.inherit(second) == sol(10) * 3333 // 10_000
    with pytest.raises(expected_exception=TransactionFailed, match="paid already"):
        family.inherit(second)
    with pytest.raises(expected_exception=TransactionFailed, match="not an heir"):
        family.inherit(family.owner)
    # A blocked wallet does not stop the others.
    account = family.chain.account(third.address)
    assert account is not None
    family.chain.set_account(address=third.address, account=replace(account, owner=family.program.address))
    family.inherit(third)
    family.chain.airdrop(address=family.will, lamports=77)  # late money goes to the last one
    assert family.inherit(first) == sol(5) + 77
    assert sum(family.chain.balance(heir) for heir in family.heirs) == sum(before) + sol(10) + 77

    assert [family.inherit_tokens(coin=coin, heir=heir) for heir in (third, first, second)] == [166, 500, 335]


def test_no_tricks_with_tokens(family: Family) -> None:
    family.write()
    coin, other = family.add_coin(1000), family.add_coin(5)
    first, second, _ = family.heirs
    with pytest.raises(expected_exception=TransactionFailed, match="open the will first"):
        family.inherit_tokens(coin=coin, heir=first)
    family.chain.advance(seconds=101 * DAY)
    family.open()
    with pytest.raises(expected_exception=TransactionFailed, match="not a safe of this will"):
        family.inherit_tokens(coin=coin, heir=first, safe=token_address(owner=family.will, mint=other))
    # A second, empty account of the will: heirs would count as paid.
    empty = Keypair().address
    account = family.chain.account(token_address(owner=family.will, mint=coin))
    assert account is not None
    family.chain.set_account(address=empty,
                             account=replace(account, data=account.data[:64] + bytes(8) + account.data[72:]))
    with pytest.raises(expected_exception=TransactionFailed, match="not a safe of this will"):
        family.inherit_tokens(coin=coin, heir=first, safe=empty)
    with pytest.raises(expected_exception=TransactionFailed, match="not the tokens of this heir"):
        family.inherit_tokens(coin=coin, heir=first,
                              target=family.chain.create_token_account(payer=second, owner=second, mint=coin))
    assert family.inherit_tokens(coin=coin, heir=first) == 500


def test_bad_wills(family: Family) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="at least 30 days"):
        family.write(days=29)
    with pytest.raises(expected_exception=TransactionFailed, match="must be 10000"):
        replace(family, shares=[5000, 3000, 1000]).write()
    with pytest.raises(expected_exception=TransactionFailed, match="twice"):
        replace(family, heirs=[family.heirs[0]] * 3).write()
    family.write()
    coin = family.add_coin(9)
    safe = token_address(owner=family.will, mint=coin)
    target = family.chain.create_token_account(payer=family.owner, owner=family.owner, mint=coin)
    with pytest.raises(expected_exception=TransactionFailed, match="not your will"):
        family.program.send_tokens(owner=family.heirs[0], will=family.will, safe=safe, target=target, amount=9)
    family.program.send_tokens(owner=family.owner, will=family.will, safe=safe, target=target, amount=9)
    family.program.tear_up(owner=family.owner, will=family.will)
    assert family.chain.balance(family.will) == 0 and family.chain.token_balance(mint=coin, owner=family.owner) == 9


def test_random_shares(family: Family) -> None:
    rng = random.Random(12)
    for _ in range(8):
        count = rng.randrange(start=1, stop=11)
        cuts = sorted(rng.sample(population=range(1, 10_000), k=count - 1))
        shares = [b - a for a, b in zip([0, *cuts], [*cuts, 10_000])]
        some = replace(family, owner=family.chain.wallet(), heirs=[family.chain.wallet() for _ in range(count)], shares=shares)
        some.write(days=30)
        family.chain.airdrop(address=some.will, lamports=(extra := rng.randrange(10**6)))
        family.chain.advance(seconds=31 * DAY)
        some.open()
        total, order = sol(10) + extra, rng.sample(population=range(count), k=count)
        found = [some.inherit(some.heirs[i]) for i in order]
        assert found[:-1] == [total * shares[i] // 10_000 for i in order[:-1]] and sum(found) == total


def test_tokens_only_once(family: Family) -> None:
    family.write()
    coin = family.add_coin(1000)
    family.chain.advance(seconds=101 * DAY)
    family.open()
    first, second, _ = family.heirs
    assert family.inherit_tokens(coin=coin, heir=first) == 500
    with pytest.raises(expected_exception=TransactionFailed, match="paid already"):
        family.inherit_tokens(coin=coin, heir=first)
    assert family.inherit_tokens(coin=coin, heir=second) == 333
    with pytest.raises(expected_exception=TransactionFailed, match="paid already"):
        family.inherit_tokens(coin=coin, heir=first)
