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
        entries = [slot.to_bytes(8, "little") + hash_of(slot) for slot in sorted(slots, reverse=True)]
        data = len(entries).to_bytes(8, "little") + b"".join(entries)
        self.chain.set_account(SLOT_HASHES, AccountInfo(sol(1), SYSVARS, data))

    def winner(self, luck: bytes) -> Address:
        number = int.from_bytes(sha256(SECRET + luck).digest()[:8], "little") % len(self.players)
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
    return Shop(chain, program, operator, lottery, last_slot, players)


@pytest.mark.parametrize("skipped", [0, 1, 3])
def test_a_draw(shop: Shop, skipped: int) -> None:
    """Solana can skip slots, so the first block after the sale may be later."""
    first = shop.last_slot + 1 + skipped
    shop.chain.advance(slots=200)
    shop.set_hashes([*range(shop.last_slot - 300, shop.last_slot - 1), *range(first, first + 90)])
    shop.program.find_luck(lottery=shop.lottery)
    assert shop.program.Lottery.at(shop.lottery).luck == hash_of(first)
    with pytest.raises(TransactionFailed, match="done already"):
        shop.program.find_luck(lottery=shop.lottery)

    winner = shop.winner(hash_of(first))
    loser = next(player.address for player in shop.players if player.address != winner)
    with pytest.raises(TransactionFailed, match="wrong secret"):
        shop.draw(winner, bytes(32))
    with pytest.raises(TransactionFailed, match="somebody else has won"):
        shop.draw(loser)
    before = shop.chain.balance(winner)
    shop.draw(winner)
    assert shop.chain.balance(winner) == before + sol(5)
    assert shop.chain.balance(shop.lottery) == 0


def test_the_right_time(shop: Shop) -> None:
    with pytest.raises(TransactionFailed, match="send `find_luck` first"):
        shop.draw(shop.players[0].address)
    shop.set_hashes(list(range(shop.last_slot - 50, shop.last_slot + 1)))
    with pytest.raises(TransactionFailed, match="the sale is not over"):
        shop.program.find_luck(lottery=shop.lottery)
    shop.chain.advance(slots=101)
    with pytest.raises(TransactionFailed, match="the sale is over"):
        shop.program.buy(player=shop.players[0], lottery=shop.lottery)
    shop.set_hashes(list(range(shop.last_slot + 1, shop.last_slot + 513)))
    with pytest.raises(TransactionFailed, match="too late"):  # the first block may be missing
        shop.program.find_luck(lottery=shop.lottery)
    forged = Keypair().address
    shop.chain.set_account(forged, AccountInfo(sol(1), SYSVARS, bytes(100)))
    with pytest.raises(TransactionFailed):
        shop.program.find_luck(lottery=shop.lottery, slot_hashes=forged)


def test_an_operator_who_does_not_draw_pays(shop: Shop) -> None:
    last = shop.players[-1].address
    with pytest.raises(TransactionFailed, match="still has time"):
        shop.program.refund(lottery=shop.lottery, player=last)
    shop.chain.advance(slots=10_200)
    with pytest.raises(TransactionFailed, match="there are tickets"):
        shop.program.close(operator=shop.operator, lottery=shop.lottery)
    with pytest.raises(TransactionFailed, match="not the owner"):
        shop.program.refund(lottery=shop.lottery, player=shop.players[0].address)
    # A player who gives their wallet to another program does not block the others.
    wallet = shop.chain.account(last)
    assert wallet is not None
    shop.chain.set_account(last, replace(wallet, owner=shop.program.address))
    for player in reversed(shop.players):
        before = shop.chain.balance(player.address)
        shop.program.refund(lottery=shop.lottery, player=player.address)
        assert shop.chain.balance(player.address) == before + sol(3)
        shop.chain.advance(slots=1)
    with pytest.raises(TransactionFailed):
        shop.program.refund(lottery=shop.lottery, player=last)
    shop.program.close(operator=shop.operator, lottery=shop.lottery)
    assert shop.chain.balance(shop.lottery) == 0
