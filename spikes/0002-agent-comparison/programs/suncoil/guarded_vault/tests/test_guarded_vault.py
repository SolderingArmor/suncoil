"""Tests for guarded_vault.py. Run them with ``suncoil test`` or ``pytest``."""

from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol

START = 1_800_000_000
DELAY = 1000
NOBODY = Address("11111111111111111111111111111111")


@dataclass
class Scene:
    """A vault with 5 SOL, and the people around it."""

    chain: LocalChain
    program: Program
    owner: Keypair
    guardian: Keypair
    friend: Keypair
    mallory: Keypair
    vault: Address

    def state(self) -> tuple[object, ...]:
        vault = self.program.Vault.at(self.vault)
        return vault.request_amount, vault.request_to, vault.request_ready_at

    def request(self, amount: int, to: Address | None = None, owner: Keypair | None = None) -> None:
        self.program.request(owner=owner or self.owner, vault=self.vault, amount=amount, to=to or self.friend.address)

    def execute(self, to: Address | None = None, owner: Keypair | None = None) -> None:
        self.chain.advance(slots=1)  # so that a repeated transaction is a new one
        self.program.execute(owner=owner or self.owner, to=to or self.friend.address, vault=self.vault)

    def freeze(self) -> None:
        self.program.freeze(guardian=self.guardian, vault=self.vault)

    def propose(self, new_owner: Address) -> None:
        self.program.propose_owner(owner=self.owner, vault=self.vault, new_owner=new_owner)


NO_REQUEST = (0, NOBODY, 0)


@pytest.fixture
def scene(chain: LocalChain) -> Scene:
    chain.set_time(START)
    program = chain.load(Path(__file__).parents[1] / "guarded_vault.py")
    owner, guardian, friend, mallory = (chain.wallet() for _ in range(4))
    program.create(creator=owner, guardian=guardian.address, id=7, delay=DELAY)
    vault = program.Vault.address(creator=owner, id=7)
    program.deposit(payer=owner, vault=vault, amount=sol(5))
    return Scene(chain=chain, program=program, owner=owner, guardian=guardian, friend=friend, mallory=mallory, vault=vault)


def test_create(scene: Scene) -> None:
    number = (7).to_bytes(length=8, byteorder="little")
    assert scene.vault == Address.derive(scene.program.address, "vault", bytes(scene.owner.address), number)
    vault = scene.program.Vault.at(scene.vault)
    assert (vault.creator, vault.id, vault.owner) == (scene.owner.address, 7, scene.owner.address)
    assert (vault.pending_owner, vault.guardian, vault.delay) == (NOBODY, scene.guardian.address, DELAY)
    assert (vault.frozen, vault.balance) == (False, sol(5))
    assert scene.state() == NO_REQUEST


def test_bad_creation(scene: Scene) -> None:
    create = scene.program.create
    with pytest.raises(TransactionFailed, match="negative"):
        create(creator=scene.owner, guardian=scene.guardian.address, id=8, delay=-1)
    with pytest.raises(TransactionFailed):
        create(creator=scene.owner, guardian=scene.owner.address, id=8, delay=0)
    with pytest.raises(TransactionFailed):  # it exists
        create(creator=scene.owner, guardian=scene.mallory.address, id=7, delay=0)
    with pytest.raises(TransactionFailed):  # the place of somebody else
        create(creator=scene.mallory, guardian=scene.guardian.address, id=8, delay=0,
               vault=scene.program.Vault.address(creator=scene.owner, id=8))


def test_sol_sent_ahead_does_not_block_creation(scene: Scene) -> None:
    for number, lamports in ((8, 1_000_000), (2**64 - 1, sol(2))):
        address = scene.program.Vault.address(creator=scene.owner, id=number)
        scene.chain.airdrop(address=address, lamports=lamports)
        scene.program.create(creator=scene.owner, guardian=scene.guardian.address, id=number, delay=0)
        assert scene.program.Vault.at(address).balance == 0


def test_deposit(scene: Scene) -> None:
    before = scene.chain.balance(scene.vault)
    scene.freeze()
    scene.program.deposit(payer=scene.mallory, vault=scene.vault, amount=3)
    assert scene.program.Vault.at(scene.vault).balance == sol(5) + 3
    assert scene.chain.balance(scene.vault) == before + 3
    with pytest.raises(TransactionFailed, match="zero"):
        scene.program.deposit(payer=scene.mallory, vault=scene.vault, amount=0)


def test_payment(scene: Scene) -> None:
    before, held = scene.chain.balance(scene.friend), scene.chain.balance(scene.vault)
    scene.request(sol(2))
    assert scene.state() == (sol(2), scene.friend.address, START + DELAY)
    scene.chain.set_time(START + DELAY - 1)
    with pytest.raises(TransactionFailed, match="delay is not over"):
        scene.execute()
    scene.chain.set_time(START + DELAY)
    with pytest.raises(TransactionFailed, match="pays somebody else"):
        scene.execute(to=scene.mallory.address)
    scene.execute()
    assert scene.chain.balance(scene.friend) == before + sol(2)
    assert scene.chain.balance(scene.vault) == held - sol(2)
    assert scene.program.Vault.at(scene.vault).balance == sol(3)
    assert scene.state() == NO_REQUEST
    with pytest.raises(TransactionFailed, match="no request"):
        scene.execute()


def test_everything_to_the_owner_but_not_the_rent(scene: Scene) -> None:
    scene.chain.airdrop(address=scene.vault, lamports=sol(1))  # not a deposit
    held = scene.chain.balance(scene.vault)
    scene.request(amount=sol(5) + 1, to=scene.owner.address)
    scene.chain.advance(seconds=DELAY)
    with pytest.raises(TransactionFailed, match="not enough"):
        scene.execute(to=scene.owner.address)
    scene.request(amount=sol(5), to=scene.owner.address)
    scene.chain.advance(seconds=DELAY)
    scene.execute(to=scene.owner.address)
    assert scene.program.Vault.at(scene.vault).balance == 0
    assert scene.chain.balance(scene.vault) == held - sol(5)


def test_payment_to_the_vault_itself_changes_nothing(scene: Scene) -> None:
    scene.request(amount=sol(1), to=scene.vault)
    scene.chain.advance(seconds=DELAY)
    with pytest.raises(TransactionFailed):
        scene.execute(to=scene.vault)
    assert scene.program.Vault.at(scene.vault).balance == sol(5)
    scene.request(sol(1))  # and it does not block other requests


def test_replacing_a_request_starts_the_delay_again(scene: Scene) -> None:
    scene.request(1)
    scene.chain.advance(seconds=DELAY)
    scene.request(sol(4), to=scene.mallory.address)
    with pytest.raises(TransactionFailed, match="delay is not over"):
        scene.execute(to=scene.mallory.address)
    with pytest.raises(TransactionFailed, match="zero"):
        scene.request(0)
    assert scene.state() == (sol(4), scene.mallory.address, START + 2 * DELAY)


def test_no_delay_and_the_longest(scene: Scene) -> None:
    for number, delay in ((1, 0), (2, 2**63 - 1)):
        scene.program.create(creator=scene.owner, guardian=scene.guardian.address, id=number, delay=delay)
    vault = scene.program.Vault.address(creator=scene.owner, id=1)
    scene.program.deposit(payer=scene.owner, vault=vault, amount=sol(1))
    scene.program.request(owner=scene.owner, vault=vault, amount=sol(1), to=scene.friend.address)
    scene.program.execute(owner=scene.owner, to=scene.friend.address, vault=vault)
    with pytest.raises(TransactionFailed):  # must not wrap around into the past
        scene.program.request(owner=scene.owner, vault=scene.program.Vault.address(creator=scene.owner, id=2), amount=1,
                              to=scene.friend.address)


def test_freeze(scene: Scene) -> None:
    scene.request(sol(1))
    scene.chain.advance(seconds=DELAY)
    scene.freeze()
    assert scene.program.Vault.at(scene.vault).frozen and scene.state() == NO_REQUEST
    with pytest.raises(TransactionFailed, match="is frozen"):
        scene.execute()
    with pytest.raises(TransactionFailed, match="is frozen"):
        scene.request(1)
    scene.program.unfreeze(owner=scene.owner, guardian=scene.guardian, vault=scene.vault)
    assert not scene.program.Vault.at(scene.vault).frozen
    with pytest.raises(TransactionFailed, match="no request"):
        scene.execute()
    scene.request(1)


def test_strangers(scene: Scene) -> None:
    program, vault = scene.program, scene.vault
    scene.request(sol(1), to=scene.mallory.address)
    scene.chain.advance(seconds=DELAY)
    for stranger in (scene.mallory, scene.guardian):
        with pytest.raises(TransactionFailed, match="not the owner"):
            scene.request(1, owner=stranger)
        with pytest.raises(TransactionFailed, match="not the owner"):
            scene.execute(to=scene.mallory.address, owner=stranger)
        with pytest.raises(TransactionFailed, match="not the owner"):
            program.propose_owner(owner=stranger, vault=vault, new_owner=stranger.address)
        with pytest.raises(TransactionFailed, match="not the proposed"):
            program.accept_owner(new_owner=stranger, vault=vault)
    for stranger in (scene.mallory, scene.owner):
        with pytest.raises(TransactionFailed, match="not the guardian"):
            program.freeze(guardian=stranger, vault=vault)
    scene.freeze()
    with pytest.raises(TransactionFailed, match="not the guardian"):
        program.unfreeze(owner=scene.owner, guardian=scene.mallory, vault=vault)
    with pytest.raises(TransactionFailed, match="not the owner"):
        program.unfreeze(owner=scene.mallory, guardian=scene.guardian, vault=vault)
    with pytest.raises(TransactionFailed):  # one person for both
        program.unfreeze(owner=scene.guardian, guardian=scene.guardian, vault=vault)


def test_new_owner(scene: Scene) -> None:
    program, vault = scene.program, scene.vault
    scene.propose(scene.mallory.address)
    scene.propose(scene.friend.address)
    with pytest.raises(TransactionFailed, match="not the proposed"):
        program.accept_owner(new_owner=scene.mallory, vault=vault)
    with pytest.raises(TransactionFailed, match="guardian cannot"):
        scene.propose(scene.guardian.address)
    scene.request(sol(1), to=scene.owner.address)
    scene.chain.advance(seconds=DELAY)
    program.accept_owner(new_owner=scene.friend, vault=vault)
    state = program.Vault.at(vault)
    assert (state.owner, state.pending_owner, state.creator) == (scene.friend.address, NOBODY, scene.owner.address)
    assert scene.state() == NO_REQUEST
    for old_right in (lambda: scene.request(1), lambda: scene.propose(scene.owner.address)):
        with pytest.raises(TransactionFailed, match="not the owner"):
            old_right()
    scene.chain.advance(slots=1)
    with pytest.raises(TransactionFailed, match="not the proposed"):  # only once
        program.accept_owner(new_owner=scene.friend, vault=vault)
    scene.request(1, owner=scene.friend)


def test_taking_a_proposal_back(scene: Scene) -> None:
    scene.propose(scene.friend.address)
    scene.propose(NOBODY)
    with pytest.raises(TransactionFailed, match="not the proposed"):
        scene.program.accept_owner(new_owner=scene.friend, vault=scene.vault)


def test_new_owner_of_a_frozen_vault(scene: Scene) -> None:
    scene.freeze()
    scene.propose(scene.friend.address)
    scene.program.accept_owner(new_owner=scene.friend, vault=scene.vault)
    with pytest.raises(TransactionFailed, match="is frozen"):
        scene.request(1, owner=scene.friend)


def test_guardian_nobody_leaves_proposals_working(scene: Scene) -> None:
    scene.program.create(creator=scene.owner, guardian=NOBODY, id=9, delay=0)
    vault = scene.program.Vault.address(creator=scene.owner, id=9)
    for new_owner in (scene.friend.address, NOBODY):
        scene.program.propose_owner(owner=scene.owner, vault=vault, new_owner=new_owner)
        assert scene.program.Vault.at(vault).pending_owner == new_owner
