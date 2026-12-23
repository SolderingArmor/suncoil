"""Tests for payment_channel.py: vouchers, old and wrong ones, and closing."""

import random
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from suncoil.client import Address, Instruction, Keypair, LocalChain, Program, TransactionFailed, signature_check, sol

DAY = 24 * 3600


@dataclass
class Line:
    """A payer, whose app signs vouchers, and a receiver."""

    chain: LocalChain
    program: Program
    payer: Keypair
    app: Keypair
    receiver: Address
    number: int = 0

    def open(self, deposit: int = sol(5)) -> None:
        self.program.open_channel(payer=self.payer, number=self.number, receiver=self.receiver, signer=self.app,
                                  deposit=deposit)

    @property
    def address(self) -> Address:
        address: Address = self.program.Channel.address(payer=self.payer, number=self.number)
        return address

    def voucher(self, total: int, app: Keypair | None = None, channel: Address | None = None) -> Instruction:
        signer = app or self.app
        message = b"voucher" + bytes(channel or self.address) + total.to_bytes(length=8, byteorder="little")
        return signature_check(signer=signer, message=message, signature=signer.sign(message))

    def call(self, total: int, receiver: Address | None = None) -> Instruction:
        call: Instruction = self.program.collect.instruction(channel=self.address, receiver=receiver or self.receiver, total=total)
        return call

    def collect(self, total: int) -> None:
        self.chain.send(self.voucher(total), self.call(total))
        self.chain.advance(slots=1)


@pytest.fixture
def line(chain: LocalChain) -> Line:
    program = chain.load(Path(__file__).parents[1] / "payment_channel.py")
    found = Line(chain=chain, program=program, payer=chain.wallet(), app=Keypair(), receiver=chain.wallet().address)
    found.open()
    return found


def test_only_the_last_voucher_counts(line: Line) -> None:
    before = line.chain.balance(line.receiver)
    line.collect(sol(1))
    line.collect(sol(3))
    assert line.chain.balance(line.receiver) == before + sol(3)
    for old in (sol(1), sol(3)):
        with pytest.raises(expected_exception=TransactionFailed, match="an old voucher"):
            line.collect(old)
    with pytest.raises(expected_exception=TransactionFailed, match="more than the deposit"):
        line.collect(sol(6))
    line.program.add(payer=line.payer, channel=line.address, amount=sol(1))
    line.collect(sol(6))
    assert line.chain.balance(line.receiver) == before + sol(6)


def test_wrong_vouchers(line: Line) -> None:
    refused = [
        [line.call(5)],  # without a signature
        [line.voucher(4), line.call(5)],
        [line.voucher(total=5, app=Keypair()), line.call(5)],
        [line.voucher(total=5, channel=Keypair().address), line.call(5)],
        [line.call(5), line.voucher(5)],
    ]
    for instructions in refused:
        with pytest.raises(expected_exception=TransactionFailed,
                           match="not a voucher of this channel|the signature is missing"):
            line.chain.send(*instructions)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong receiver"):
        line.chain.send(line.voucher(5), line.call(total=5, receiver=line.payer.address))


def test_the_receiver_has_a_day(line: Line) -> None:
    def close(sender: Keypair) -> None:
        line.program.close(sender=sender, channel=line.address, payer=line.payer.address)

    with pytest.raises(expected_exception=TransactionFailed, match="can still collect"):
        close(line.payer)
    with pytest.raises(expected_exception=TransactionFailed, match="not your channel"):
        line.program.stop(payer=line.chain.wallet(), channel=line.address)
    line.program.stop(payer=line.payer, channel=line.address)
    line.chain.advance(seconds=DAY - 1)
    with pytest.raises(expected_exception=TransactionFailed, match="can still collect"):
        close(line.payer)
    line.collect(sol(2))
    line.chain.advance(seconds=1)
    before = line.chain.balance(line.payer)
    close(line.chain.wallet())
    assert line.chain.balance(line.payer) > before + sol(3)


def test_a_voucher_is_never_valid_in_a_new_channel(chain: LocalChain, line: Line) -> None:
    line = replace(line, receiver=(receiver := chain.wallet()).address, number=1)
    line.open()
    old, address = line.voucher(sol(2)), line.address
    line.program.close(sender=receiver, channel=address, payer=line.payer.address)
    with pytest.raises(expected_exception=TransactionFailed, match="not the next number"):
        line.open()
    new = replace(line, number=2)
    new.open()
    with pytest.raises(expected_exception=TransactionFailed, match="not a voucher of this channel"):
        chain.send(old, new.call(sol(2)))


def test_random_payments(chain: LocalChain, line: Line) -> None:
    rng = random.Random(1)
    start, total, collected, deposit = chain.balance(line.receiver), 0, 0, sol(5)
    for _ in range(40):
        total += rng.randrange(sol(1) // 2)
        if rng.random() < 0.4:
            line.program.add(payer=line.payer, channel=line.address, amount=(more := rng.randrange(sol(1))))
            deposit += more
            chain.advance(slots=1)
        if collected < total <= deposit:
            line.collect(total)
            collected = total
        else:
            with pytest.raises(TransactionFailed):
                line.collect(total)
        assert chain.balance(line.receiver) == start + collected
        assert chain.balance(line.address) - chain.minimum_balance(len(chain.account(line.address).data)) == deposit - collected  # type: ignore[union-attr]  # it exists


def test_stopping_twice_does_not_move_the_end(line: Line) -> None:
    line.program.stop(payer=line.payer, channel=line.address)
    line.chain.advance(seconds=1, slots=1)
    with pytest.raises(expected_exception=TransactionFailed, match="stopped already"):
        line.program.stop(payer=line.payer, channel=line.address)
