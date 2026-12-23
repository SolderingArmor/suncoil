"""Tests for smart_wallet.py: signed messages, an app's key, and a new owner."""

from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, signature_check, sol

NOW = 1_800_000_000
DAY = 24 * 3600


def encoded(*values: int | Address) -> bytes:
    return b"".join(v.to_bytes(length=8, byteorder="little", signed=v < 0) if isinstance(v, int) else bytes(v)
                    for v in values)


@dataclass
class Phone:
    """An owner without SOL, and somebody who sends their messages."""

    chain: LocalChain
    program: Program
    owner: Keypair
    guardian: Keypair
    sender: Keypair
    wallet: Address

    @property
    def messages(self) -> int:
        messages: int = self.program.SmartWallet.at(self.wallet).messages
        return messages

    def send(self, target: Address, amount: int, *, signed_amount: int | None = None, owner: Keypair | None = None,
             number: int | None = None, fee: int = 5000, valid_until: int = NOW + 60) -> None:
        number = self.messages if number is None else number
        signed = amount if signed_amount is None else signed_amount
        message = b"\x01" + encoded(self.wallet, number, target, signed, fee, valid_until)
        self.deliver(message=message, instruction=self.program.send.instruction(
            sender=self.sender, wallet=self.wallet, target=target, amount=amount, fee=fee, valid_until=valid_until),
                     owner=owner)

    def allow_app(self, app: Address, limit: int, app_until: int) -> None:
        message = b"\x02" + encoded(self.wallet, self.messages, app, limit, app_until, 0, NOW + 60)
        self.deliver(message=message, instruction=self.program.allow_app.instruction(
            sender=self.sender, wallet=self.wallet, app=app, limit=limit, app_until=app_until, fee=0,
            valid_until=NOW + 60))

    def stop_recovery(self) -> None:
        message = b"\x03" + encoded(self.wallet, self.messages, NOW + 60)
        self.deliver(message=message, instruction=self.program.stop_recovery.instruction(
            sender=self.sender, wallet=self.wallet, valid_until=NOW + 60))

    def deliver(self, message: bytes, instruction: object, owner: Keypair | None = None) -> None:
        owner = owner or self.owner
        check = signature_check(signer=self.owner, message=message, signature=owner.sign(message))
        self.chain.send(check, instruction, fee_payer=self.sender)  # type: ignore[arg-type]  # calls are untyped
        self.chain.advance(slots=1)


@pytest.fixture
def phone(chain: LocalChain) -> Phone:
    chain.set_time(NOW)
    program = chain.load(Path(__file__).parents[1] / "smart_wallet.py")
    owner, guardian, sender = Keypair(), chain.wallet(), chain.wallet()
    program.create(payer=sender, first_owner=owner, guardian=guardian)
    wallet = program.SmartWallet.address(first_owner=owner)
    chain.airdrop(address=wallet, lamports=sol(10))
    return Phone(chain=chain, program=program, owner=owner, guardian=guardian, sender=sender, wallet=wallet)


def test_send_without_sol(phone: Phone) -> None:
    friend = Keypair().address
    phone.send(target=friend, amount=sol(2))
    assert phone.chain.balance(friend) == sol(2)
    assert phone.chain.balance(phone.owner.address) == 0
    phone.send(target=friend, amount=sol(1))
    assert phone.messages == 2


def test_forged_and_old_messages(phone: Phone) -> None:
    friend = Keypair().address
    with pytest.raises(expected_exception=TransactionFailed, match="did not sign"):
        phone.send(target=friend, amount=sol(9), signed_amount=sol(1))
    with pytest.raises(TransactionFailed):  # Solana rejects the signature of somebody else
        phone.send(target=friend, amount=sol(1), owner=Keypair())
    with pytest.raises(expected_exception=TransactionFailed, match="too old"):
        phone.send(target=friend, amount=sol(1), valid_until=NOW - 1)
    phone.send(target=friend, amount=sol(1))
    with pytest.raises(expected_exception=TransactionFailed, match="did not sign"):  # the same message again
        phone.send(target=friend, amount=sol(1), number=0)
    with pytest.raises(TransactionFailed):  # no check before it
        phone.program.send(sender=phone.sender, wallet=phone.wallet, target=friend, amount=1, fee=0, valid_until=NOW)
    with pytest.raises(TransactionFailed):  # the rent must stay
        phone.send(target=friend, amount=sol(9))


def test_an_app_has_a_limit(phone: Phone) -> None:
    app, shop = phone.chain.wallet(), Keypair().address
    phone.allow_app(app=app.address, limit=sol(3), app_until=NOW + DAY)

    def pay(signer: Keypair, amount: int) -> None:
        phone.program.send_as_app(app=signer, wallet=phone.wallet, target=shop, amount=amount)
        phone.chain.advance(slots=1)

    with pytest.raises(expected_exception=TransactionFailed, match="not the app"):
        pay(signer=phone.sender, amount=1)
    pay(signer=app, amount=sol(2))
    with pytest.raises(expected_exception=TransactionFailed, match="more than the app may send"):
        pay(signer=app, amount=sol(1) + 1)
    phone.chain.advance(seconds=DAY + 1)
    with pytest.raises(expected_exception=TransactionFailed, match="is over"):
        pay(signer=app, amount=sol(1))


def test_a_lost_key(phone: Phone) -> None:
    program, new = phone.program, Keypair()
    with pytest.raises(expected_exception=TransactionFailed, match="no recovery"):
        program.finish_recovery(wallet=phone.wallet)
    with pytest.raises(expected_exception=TransactionFailed, match="not the guardian"):
        program.start_recovery(guardian=phone.sender, wallet=phone.wallet, next_owner=phone.sender.address)
    program.start_recovery(guardian=phone.guardian, wallet=phone.wallet, next_owner=new.address)
    with pytest.raises(expected_exception=TransactionFailed, match="too early"):
        program.finish_recovery(wallet=phone.wallet)
    phone.chain.advance(seconds=3 * DAY, slots=1)
    program.finish_recovery(wallet=phone.wallet)
    assert program.SmartWallet.at(phone.wallet).owner == new.address
    phone.owner = new
    phone.send(target=phone.sender.address, amount=sol(1), valid_until=NOW + 4 * DAY)


def test_the_owner_stops_a_bad_guardian(phone: Phone) -> None:
    phone.program.start_recovery(guardian=phone.guardian, wallet=phone.wallet, next_owner=phone.guardian.address)
    phone.stop_recovery()
    phone.chain.advance(seconds=3 * DAY, slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="no recovery"):
        phone.program.finish_recovery(wallet=phone.wallet)
