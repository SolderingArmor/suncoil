"""Tests for bridge.py with five guardians, three of whom must sign."""

from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, signature_check, token_address

DAY = 24 * 3600
LIMIT = 1000


@dataclass
class Setup:
    chain: LocalChain
    program: Program
    admin: Keypair
    guardians: list[Keypair]
    alice: Keypair
    token: Address
    bridge: Address

    @property
    def tokens(self) -> Address:
        return token_address(owner=self.alice, mint=self.token)

    def claim(self, number: int, amount: int, signers: list[int], *, keys: list[Keypair] | None = None,
              target: Address | None = None, signed: dict[str, object] | None = None) -> None:
        """``signed`` are values that differ in what the guardians signed."""
        real = {"kind": b"\x01", "bridge": self.bridge, "number": number, "target": self.tokens, "amount": amount,
                **(signed or {})}
        message = b"".join(v.to_bytes(length=8, byteorder="little") if isinstance(v, int)
                           else bytes(v)  # type: ignore[call-overload]
                           for v in real.values())
        keys = keys or [self.guardians[i] for i in signers]
        checks = [signature_check(signer=key, message=message, signature=key.sign(message)) for key in keys]
        call = self.program.claim.instruction(
            payer=self.alice, bridge=self.bridge, token=self.token, target=target or self.tokens, number=number,
            amount=amount, signers=signers)
        self.chain.send(*checks, call, fee_payer=self.alice)
        self.chain.advance(slots=1)

    def change(self, admin: Keypair | None = None, **changes: object) -> None:
        values = {"guardians": [g.address for g in self.guardians], "needed": 3, "daily_limit": LIMIT, "is_paused": False,
                  **changes}
        self.program.change(admin=admin or self.admin, bridge=self.bridge, **values)
        self.chain.advance(slots=1)

    def has(self) -> int:
        return self.chain.token_account(self.tokens).amount


@pytest.fixture
def setup(chain: LocalChain) -> Setup:
    chain.set_time(1_800_000_000)
    program = chain.load(Path(__file__).parents[1] / "bridge.py")
    admin, alice, token, guardians = chain.wallet(), chain.wallet(), Keypair(), [Keypair() for _ in range(5)]
    program.create(admin=admin, token=token, guardians=[g.address for g in guardians], needed=3, daily_limit=LIMIT)
    chain.create_token_account(payer=alice, owner=alice, mint=token.address)
    return Setup(chain=chain, program=program, admin=admin, guardians=guardians, alice=alice, token=token.address,
                 bridge=program.Bridge.address(token=token.address))


def test_there_and_back(setup: Setup) -> None:
    setup.claim(number=7, amount=600, signers=[0, 2, 4])
    setup.claim(number=3, amount=100, signers=[1, 2, 3])
    assert setup.has() == 700
    with pytest.raises(TransactionFailed):  # paid out already, with any signatures
        setup.claim(number=7, amount=600, signers=[0, 1, 2])
    receiver = bytes(range(32))
    for number in range(2):
        receipt = setup.program.burn(owner=setup.alice, bridge=setup.bridge, token=setup.token, source=setup.tokens,
                                     amount=350, receiver=receiver)
        setup.chain.advance(slots=1)
        event = receipt.events[0]
        assert (event.number, event.amount, event.receiver) == (number, 350, receiver)
    assert setup.has() == 0


def test_too_few_signatures(setup: Setup) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="not enough signatures"):
        setup.claim(number=1, amount=5, signers=[0, 1])
    with pytest.raises(expected_exception=TransactionFailed,
                       match="signers must be in order"):  # one guardian, three times
        setup.claim(number=1, amount=5, signers=[1, 1, 1])
    with pytest.raises(expected_exception=TransactionFailed, match="signers must be in order"):
        setup.claim(number=1, amount=5, signers=[2, 1, 0])
    with pytest.raises(TransactionFailed):  # there is no guardian 5
        setup.claim(number=1, amount=5, signers=[0, 1, 5], keys=[*setup.guardians[:2], Keypair()])
    with pytest.raises(expected_exception=TransactionFailed, match="a guardian did not sign this"):
        setup.claim(number=1, amount=5, signers=[0, 1, 2], keys=[*setup.guardians[:2], Keypair()])
    with pytest.raises(expected_exception=TransactionFailed, match="the signature checks are missing"):
        setup.program.claim(payer=setup.alice, bridge=setup.bridge, token=setup.token, target=setup.tokens, number=1,
                            amount=5, signers=[0, 1, 2])


def test_other_messages(setup: Setup) -> None:
    mallory = setup.chain.wallet()
    theirs = setup.chain.create_token_account(payer=mallory, owner=mallory, mint=setup.token)
    signed_values: list[dict[str, object]] = [
        {"amount": 4}, {"number": 2}, {"bridge": Keypair().address}, {"kind": b"\x02"}, {"target": theirs},
    ]
    for signed in signed_values:
        with pytest.raises(expected_exception=TransactionFailed, match="a guardian did not sign this"):
            setup.claim(number=1, amount=5, signers=[0, 1, 2], signed=signed)
    with pytest.raises(expected_exception=TransactionFailed, match="a guardian did not sign this"):  # signed for Alice
        setup.claim(number=1, amount=5, signers=[0, 1, 2], target=theirs)


def test_limits(setup: Setup) -> None:
    setup.claim(number=1, amount=LIMIT, signers=[0, 1, 2])
    with pytest.raises(expected_exception=TransactionFailed, match="the limit for today is reached"):
        setup.claim(number=2, amount=1, signers=[0, 1, 2])
    setup.chain.advance(seconds=DAY, slots=1)
    setup.claim(number=2, amount=1, signers=[0, 1, 2])
    setup.change(is_paused=True)
    with pytest.raises(expected_exception=TransactionFailed, match="the bridge is paused"):
        setup.claim(number=3, amount=1, signers=[0, 1, 2])


def test_refused_burns(setup: Setup) -> None:
    setup.claim(number=1, amount=5, signers=[0, 1, 2])

    def burn(amount: int) -> None:
        setup.program.burn(owner=setup.alice, bridge=setup.bridge, token=setup.token, source=setup.tokens,
                           amount=amount, receiver=bytes(32))

    with pytest.raises(expected_exception=TransactionFailed, match="nothing to burn"):
        burn(0)
    setup.change(is_paused=True)
    with pytest.raises(expected_exception=TransactionFailed, match="the bridge is paused"):
        burn(1)
    setup.change(is_paused=False)
    burn(1)
    assert setup.has() == 4


def test_guardians_change(setup: Setup) -> None:
    keys = [g.address for g in setup.guardians]
    with pytest.raises(expected_exception=TransactionFailed, match="only the admin"):
        setup.change(setup.alice)
    for needed in (0, 2, 6):
        with pytest.raises(expected_exception=TransactionFailed, match="more than half"):
            setup.change(needed=needed)
    with pytest.raises(expected_exception=TransactionFailed, match="a guardian is there twice"):
        setup.change(guardians=[*keys[:4], keys[0]])
    setup.change(guardians=keys[1:4], needed=2)
    with pytest.raises(expected_exception=TransactionFailed, match="a guardian did not sign this"):
        setup.claim(number=1, amount=5, signers=[0, 1])
    setup.claim(number=1, amount=5, signers=[0, 1], keys=setup.guardians[1:3])
    assert setup.has() == 5
