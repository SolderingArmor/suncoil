"""Tests for lottery.py: a draw that can be checked, and money back without one."""

from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

import pytest

from suncoil.client import AccountInfo, Address, Keypair, LocalChain, Program, TransactionFailed, sol

SLOT_HASHES = Address("SysvarS1otHashes111111111111111111111111111")
SYSVARS = Address("Sysvar1111111111111111111111111111111111111")
SECRET = bytes(range(32))


def hash_of(slot: int) -> bytes:
    return sha256(b"block %d" % slot).digest()


@dataclass
class Shop:
    chain: LocalChain
    program: Program
    operator: Keypair
    lottery: Address
    last_slot: int
    players: list[Keypair]

    def set_hashes(self, slots: list[int]) -> None:
        """What Solana writes itself: the newest slot comes first."""
        entries = [slot.to_bytes(length=8, byteorder="little") + hash_of(slot) for slot in sorted(slots, reverse=True)]
        data = len(entries).to_bytes(length=8, byteorder="little") + b"".join(entries)
        self.chain.set_account(address=SLOT_HASHES, account=AccountInfo(lamports=sol(1), owner=SYSVARS, data=data))

    def winner(self, luck: bytes) -> Address:
        number = int.from_bytes(bytes=sha256(SECRET + luck).digest()[:8], byteorder="little") % len(self.players)
        return self.players[number].address

    def draw(self, winner: Address, secret: bytes = SECRET) -> None:
        self.program.draw(lottery=self.lottery, operator=self.operator.address, winner=winner, secret=secret)


@pytest.fixture
def shop(chain: LocalChain) -> Shop:
    program = chain.load(Path(__file__).parents[1] / "lottery.py")
    operator, players = chain.wallet(), [chain.wallet() for _ in range(5)]
    last_slot = chain.slot + 100
    program.open_lottery(operator=operator, id=1, secret_hash=sha256(SECRET).digest(), price=sol(1), bond=sol(10),
                         last_slot=last_slot)
    lottery = program.Lottery.address(operator=operator, id=1)
    for player in players:
        program.buy(player=player, lottery=lottery)
    return Shop(chain=chain, program=program, operator=operator, lottery=lottery, last_slot=last_slot, players=players)


@pytest.mark.parametrize(argnames="skipped", argvalues=[0, 1, 3])
def test_a_draw(shop: Shop, skipped: int) -> None:
    """Solana can skip slots, so the first block after the sale may be later."""
    first = shop.last_slot + 1 + skipped
    shop.chain.advance(slots=200)
    shop.set_hashes([*range(shop.last_slot - 300, shop.last_slot - 1), *range(first, first + 90)])
    shop.program.find_luck(lottery=shop.lottery)
    assert shop.program.Lottery.at(shop.lottery).luck == hash_of(first)
    with pytest.raises(expected_exception=TransactionFailed, match="done already"):
        shop.program.find_luck(lottery=shop.lottery)

    winner = shop.winner(hash_of(first))
    loser = next(player.address for player in shop.players if player.address != winner)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong secret"):
        shop.draw(winner=winner, secret=bytes(32))
    with pytest.raises(expected_exception=TransactionFailed, match="somebody else has won"):
        shop.draw(loser)
    before = shop.chain.balance(winner)
    shop.draw(winner)
    assert shop.chain.balance(winner) == before + sol(5)
    assert shop.chain.balance(shop.lottery) == 0


def test_the_right_time(shop: Shop) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="send `find_luck` first"):
        shop.draw(shop.players[0].address)
    shop.set_hashes(list(range(shop.last_slot - 50, shop.last_slot + 1)))
    with pytest.raises(expected_exception=TransactionFailed, match="the sale is not over"):
        shop.program.find_luck(lottery=shop.lottery)
    shop.chain.advance(slots=101)
    with pytest.raises(expected_exception=TransactionFailed, match="the sale is over"):
        shop.program.buy(player=shop.players[0], lottery=shop.lottery)
    shop.set_hashes(list(range(shop.last_slot + 1, shop.last_slot + 513)))
    with pytest.raises(expected_exception=TransactionFailed, match="too late"):  # the first block may be missing
        shop.program.find_luck(lottery=shop.lottery)
    forged = Keypair().address
    shop.chain.set_account(address=forged, account=AccountInfo(lamports=sol(1), owner=SYSVARS, data=bytes(100)))
    with pytest.raises(TransactionFailed):
        shop.program.find_luck(lottery=shop.lottery, slot_hashes=forged)


def test_an_operator_who_does_not_draw_pays(shop: Shop) -> None:
    last = shop.players[-1].address
    with pytest.raises(expected_exception=TransactionFailed, match="still has time"):
        shop.program.refund(lottery=shop.lottery, player=last)
    shop.chain.advance(slots=10_200)
    with pytest.raises(expected_exception=TransactionFailed, match="there are tickets"):
        shop.program.close(operator=shop.operator, lottery=shop.lottery)
    with pytest.raises(expected_exception=TransactionFailed, match="not the owner"):
        shop.program.refund(lottery=shop.lottery, player=shop.players[0].address)
    # A player who gives their wallet to another program does not block the others.
    wallet = shop.chain.account(last)
    assert wallet is not None
    shop.chain.set_account(address=last, account=replace(wallet, owner=shop.program.address))
    for player in reversed(shop.players):
        before = shop.chain.balance(player.address)
        shop.program.refund(lottery=shop.lottery, player=player.address)
        assert shop.chain.balance(player.address) == before + sol(3)
        shop.chain.advance(slots=1)
    with pytest.raises(TransactionFailed):
        shop.program.refund(lottery=shop.lottery, player=last)
    shop.program.close(operator=shop.operator, lottery=shop.lottery)
    assert shop.chain.balance(shop.lottery) == 0


def test_wrong_settings(shop: Shop) -> None:
    def open_lottery(price: int, last_slot: int) -> None:
        shop.program.open_lottery(operator=shop.operator, id=2, secret_hash=sha256(SECRET).digest(), price=price,
                                  bond=sol(10), last_slot=last_slot)

    now = shop.chain.slot
    with pytest.raises(expected_exception=TransactionFailed, match="tickets need a price"):
        open_lottery(price=0, last_slot=now + 100)
    with pytest.raises(expected_exception=TransactionFailed, match="the sale must end in the future"):
        open_lottery(price=1, last_slot=now)
    open_lottery(price=1, last_slot=now + 1)


def test_a_draw_after_the_time_for_it(shop: Shop) -> None:
    """Otherwise the operator could wait and see who asks for a refund."""
    first = shop.last_slot + 1
    shop.set_hashes([shop.last_slot, first])
    shop.program.find_luck(lottery=shop.lottery)
    winner = shop.winner(hash_of(first))
    shop.chain.advance(slots=shop.last_slot + 10_000 - shop.chain.slot)
    shop.program.draw.simulate(lottery=shop.lottery, operator=shop.operator.address, winner=winner, secret=SECRET)
    shop.chain.advance(slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="too late, the players get their money back"):
        shop.draw(winner)


def test_a_draw_without_tickets(shop: Shop) -> None:
    shop.program.open_lottery(operator=shop.operator, id=2, secret_hash=sha256(SECRET).digest(), price=1, bond=0,
                              last_slot=shop.last_slot)
    empty = shop.program.Lottery.address(operator=shop.operator, id=2)
    shop.set_hashes([shop.last_slot, shop.last_slot + 1])
    shop.program.find_luck(lottery=empty)
    with pytest.raises(expected_exception=TransactionFailed, match="no tickets were sold"):
        shop.program.draw(lottery=empty, operator=shop.operator.address, winner=shop.operator.address, secret=SECRET)
