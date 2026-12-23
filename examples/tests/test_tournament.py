"""Tests for tournament.py: whole tournaments, disputes, and a draw that
nobody can choose."""

import random
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

import pytest

from suncoil.client import AccountInfo, Address, Keypair, LocalChain, Program, Record, TransactionFailed, sol

SLOT_HASHES = Address("SysvarS1otHashes111111111111111111111111111")
SYSVARS = Address("Sysvar1111111111111111111111111111111111111")
DAY = 24 * 3600


def hash_of(slot: int) -> bytes:
    return sha256(b"block %d" % slot).digest()


@dataclass
class Cup:
    chain: LocalChain
    program: Program
    size: int
    host: Keypair = field(init=False)
    referee: Keypair = field(init=False)
    people: dict[Address, Keypair] = field(init=False)

    def __post_init__(self) -> None:
        self.host, self.referee = self.chain.wallet(), self.chain.wallet()
        players = [self.chain.wallet() for _ in range(self.size)]
        self.people = {player.address: player for player in players}
        self.program.create(host=self.host, id=1, referee=self.referee, price=sol(1), size=self.size)
        self.address: Address = self.program.Tournament.address(host=self.host, id=1)

    @property
    def state(self) -> Record:
        state: Record = self.program.Tournament.at(self.address)
        return state

    def enter(self, player: Keypair) -> None:
        self.program.enter(player=player, tournament=self.address)
        self.chain.advance(slots=1)

    def set_hashes(self, slots: list[int]) -> None:
        entries = [slot.to_bytes(length=8, byteorder="little") + hash_of(slot) for slot in sorted(slots, reverse=True)]
        data = len(entries).to_bytes(length=8, byteorder="little") + b"".join(entries)
        self.chain.set_account(address=SLOT_HASHES, account=AccountInfo(lamports=sol(1), owner=SYSVARS, data=data))

    def begin(self) -> None:
        for player in self.people.values():
            self.enter(player)
        slot = self.state.draw_slot
        self.set_hashes(list(range(slot - 300, slot + 3)))
        self.program.start(tournament=self.address)
        self.chain.advance(slots=1)

    def pair(self, number: int) -> tuple[Keypair, Keypair]:
        state = self.state
        match = state.matches[number]
        return self.people[state.players[match.first]], self.people[state.players[match.second]]

    def report(self, player: Keypair, number: int, winner: Keypair) -> bool:
        returned = self.program.report(player=player, tournament=self.address, number=number, winner=winner).returned
        self.chain.advance(slots=1)
        return bool(returned)

    def decide(self, sender: Keypair, number: int, winner: Keypair) -> None:
        self.program.decide(tournament=self.address, sender=sender, number=number, winner=winner)
        self.chain.advance(slots=1)

    def pay(self, places: list[Address]) -> None:
        self.program.pay(tournament=self.address, host=self.host.address, first=places[0], second=places[1],
                         third=places[2], fourth=places[3])


@pytest.fixture
def program(chain: LocalChain) -> Program:
    chain.set_time(1_800_000_000)
    chain.advance(slots=1000)
    return chain.load(Path(__file__).parents[1] / "tournament.py")


@pytest.mark.parametrize(argnames="size", argvalues=[4, 16, 64])
def test_whole_tournaments(chain: LocalChain, program: Program, size: int) -> None:
    rng = random.Random(size)
    cup = Cup(chain=chain, program=program, size=size)
    cup.begin()
    assert sorted(cup.state.players) == sorted(cup.people)
    skill = {address: rng.random() for address in cup.people}
    losers: dict[int, Address] = {}
    for number in range(size - 1, 0, -1):
        pair = cup.pair(number)
        best = max(pair, key=lambda player: skill[player.address])
        assert not cup.report(player=pair[0], number=number, winner=best)
        assert cup.report(player=pair[1], number=number, winner=best)
        losers[number] = next(player.address for player in pair if player is not best)
    places = [max(skill, key=lambda address: skill[address]), losers[1], losers[2], losers[3]]
    with pytest.raises(expected_exception=TransactionFailed, match="wrong winners"):
        cup.pay([places[1], places[0], *places[2:]])
    before = [chain.balance(place) for place in places]
    cup.pay(places)
    assert [chain.balance(place) - old for place, old in zip(places, before)] == [
        size * sol(1) * percent // 100 for percent in (50, 30, 10, 10)]


@pytest.mark.parametrize(argnames="missing", argvalues=[0, 1, 4])
def test_the_draw(chain: LocalChain, program: Program, missing: int) -> None:
    """The same places as in Python, also if slots are missing."""
    cup = Cup(chain=chain, program=program, size=8)
    for player in cup.people.values():
        cup.enter(player)
    slot = cup.state.draw_slot
    cup.set_hashes([slot - 2, slot - 1])
    with pytest.raises(expected_exception=TransactionFailed, match="a moment"):
        program.start(tournament=cup.address)
    first = slot + missing
    cup.set_hashes([*range(slot - 50, slot), *range(first, first + 20)])
    expected = list(cup.people)
    for i in range(7, 0, -1):
        other = int.from_bytes(bytes=sha256(hash_of(first) + i.to_bytes(length=8, byteorder="little")).digest()[:8],
                               byteorder="little") % (i + 1)
        expected[i], expected[other] = expected[other], expected[i]
    program.start(tournament=cup.address)
    assert cup.state.players == expected
    chain.advance(slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="runs already"):
        program.start(tournament=cup.address)


def test_a_late_draw(chain: LocalChain, program: Program) -> None:
    cup = Cup(chain=chain, program=program, size=4)
    for player in cup.people.values():
        cup.enter(player)
    slot = cup.state.draw_slot
    cup.set_hashes(list(range(slot + 401 - 511, slot + 402)))
    program.start(tournament=cup.address)
    assert cup.state.draw_slot == chain.slot + 2 and not cup.state.matches


@pytest.mark.parametrize(argnames="size", argvalues=[0, 2, 5, 63, 128])
def test_wrong_sizes(chain: LocalChain, program: Program, size: int) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="4, 8, 16, 32 or 64 players"):
        Cup(chain=chain, program=program, size=size)


def test_no_prizes_before_the_start(chain: LocalChain, program: Program) -> None:
    cup = Cup(chain=chain, program=program, size=4)
    for player in cup.people.values():
        cup.enter(player)
    with pytest.raises(expected_exception=TransactionFailed, match="it has not started"):
        cup.pay(list(cup.people))


def test_enter_and_leave(chain: LocalChain, program: Program) -> None:
    cup = Cup(chain=chain, program=program, size=4)
    first, second, *others = cup.people.values()
    cup.enter(first)
    with pytest.raises(expected_exception=TransactionFailed, match="you are in already"):
        cup.enter(first)
    cup.enter(second)
    with pytest.raises(expected_exception=TransactionFailed, match="there are players"):
        program.cancel(host=cup.host, tournament=cup.address)
    with pytest.raises(expected_exception=TransactionFailed, match="not full"):
        program.start(tournament=cup.address)
    program.leave(player=first, tournament=cup.address)
    chain.advance(slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="not a player"):
        program.leave(player=first, tournament=cup.address)
    for player in (*others, first):
        cup.enter(player)
    with pytest.raises(expected_exception=TransactionFailed, match="it is full"):
        cup.enter(chain.wallet())
    with pytest.raises(expected_exception=TransactionFailed, match="it is full"):
        program.leave(player=second, tournament=cup.address)


def test_disputes(chain: LocalChain, program: Program) -> None:
    cup = Cup(chain=chain, program=program, size=8)
    cup.begin()
    first, second = cup.pair(4)
    stranger = cup.pair(5)[0]
    with pytest.raises(expected_exception=TransactionFailed, match="not your match"):
        cup.report(player=stranger, number=4, winner=first)
    with pytest.raises(expected_exception=TransactionFailed, match="did not play"):
        cup.report(player=first, number=4, winner=stranger)
    with pytest.raises(expected_exception=TransactionFailed, match="not known yet"):
        cup.report(player=first, number=2, winner=first)
    cup.report(player=first, number=4, winner=first)
    with pytest.raises(expected_exception=TransactionFailed, match="still have time"):
        cup.decide(sender=cup.referee, number=4, winner=first)
    with pytest.raises(expected_exception=TransactionFailed, match="only the referee"):
        cup.decide(sender=first, number=4, winner=first)
    cup.report(player=second, number=4, winner=second)
    with pytest.raises(expected_exception=TransactionFailed, match="only the referee"):
        cup.decide(sender=first, number=4, winner=first)
    cup.decide(sender=cup.referee, number=4, winner=second)
    with pytest.raises(expected_exception=TransactionFailed, match="is over"):
        cup.report(player=first, number=4, winner=second)
    assert cup.state.matches[2].first == cup.state.matches[4].winner

    # Only one player of match 5 says something, and nobody in match 6.
    first, second = cup.pair(5)
    cup.report(player=second, number=5, winner=second)
    chain.advance(seconds=DAY)
    with pytest.raises(expected_exception=TransactionFailed, match="nobody has said this"):
        cup.decide(sender=stranger, number=5, winner=first)
    cup.decide(sender=stranger, number=5, winner=second)
    first, second = cup.pair(6)
    with pytest.raises(expected_exception=TransactionFailed, match="nobody has said this"):
        cup.decide(sender=first, number=6, winner=first)
    chain.advance(seconds=7 * DAY)
    with pytest.raises(expected_exception=TransactionFailed, match="nobody has said this"):
        cup.decide(sender=second, number=6, winner=second)
    cup.decide(sender=first, number=6, winner=first)
    with pytest.raises(expected_exception=TransactionFailed, match="the final is not over"):
        cup.pay([first.address] * 4)


def test_wrong_decisions(chain: LocalChain, program: Program) -> None:
    cup = Cup(chain=chain, program=program, size=4)
    with pytest.raises(expected_exception=TransactionFailed, match="not your tournament"):
        program.cancel(host=chain.wallet(), tournament=cup.address)
    cup.begin()
    first, second = cup.pair(3)
    third, _ = cup.pair(2)
    with pytest.raises(expected_exception=TransactionFailed, match="the players are not known yet"):
        cup.decide(sender=cup.referee, number=1, winner=first)
    with pytest.raises(expected_exception=TransactionFailed, match="did not play in this match"):
        cup.decide(sender=cup.referee, number=3, winner=third)
    cup.report(player=first, number=3, winner=first)
    cup.report(player=second, number=3, winner=second)
    cup.decide(sender=cup.referee, number=3, winner=first)
    with pytest.raises(expected_exception=TransactionFailed, match="this match is over"):
        cup.decide(sender=cup.referee, number=3, winner=second)
