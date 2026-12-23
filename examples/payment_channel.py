"""Thousands of small payments with two transactions. The payer deposits SOL
and signs a voucher for each payment, outside of the blockchain. A voucher is
for the total so far, so the receiver only sends the last one."""

from suncoil import (
    Address, AnyAccount, Init, InitIfNeeded, Mut, Payer, Seed, Signer, Transaction, account, address_of, close_account,
    i64, instruction, now, require, transfer_lamports, u64,
)

TIME_TO_COLLECT: i64 = 24 * 60 * 60  # for the receiver, after the payer wants to stop


@account
class Payments:
    """Counts the channels of a payer. No number comes twice, so a voucher of
    a closed channel is never valid in a new one."""

    payer: Address
    channels: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("payments", self.payer)


@account
class Channel:
    payer: Address
    number: u64
    receiver: Address
    signer: Address  # of the vouchers: a key in an app, which cannot do anything else
    deposit: u64  # everything that was ever paid in
    collected: u64
    ends_at: i64 | None

    def seeds(self) -> tuple[Seed, ...]:
        return ("channel", self.payer, self.number)


@instruction
def open_channel(
    payer: Payer, payments: InitIfNeeded[Payments], channel: Init[Channel], number: u64, receiver: Address,
    signer: Address, deposit: u64,
) -> None:
    payments.payer = payer.key
    require(number == payments.channels, "not the next number")
    payments.channels += 1
    channel.payer = payer.key
    channel.number = number
    channel.receiver = receiver
    channel.signer = signer
    channel.deposit = deposit
    transfer_lamports(source=payer, target=channel, amount=deposit)


@instruction
def add(payer: Mut[Signer], channel: Mut[Channel], amount: u64) -> None:
    channel.deposit += amount
    transfer_lamports(source=payer, target=channel, amount=amount)


@instruction
def collect(channel: Mut[Channel], receiver: Mut[AnyAccount], transaction: Transaction, total: u64) -> u64:
    """Pays what is new in a voucher. Anybody may send it. The signature check
    of Solana's Ed25519 program comes right before."""
    require(channel.receiver == receiver.key, "wrong receiver")
    require(transaction.current_index > 0, "the signature is missing")
    check = transaction.instructions[transaction.current_index - 1]
    require(check.verifies(channel.signer, "voucher", address_of(channel), total), "not a voucher of this channel")
    require(total > channel.collected, "an old voucher")
    require(total <= channel.deposit, "more than the deposit")
    amount = total - channel.collected
    channel.collected = total
    transfer_lamports(source=channel, target=receiver, amount=amount)
    return amount


@instruction
def stop(payer: Signer, channel: Mut[Channel]) -> None:
    """The receiver now has a day to send the last voucher."""
    require(channel.payer == payer.key, "not your channel")
    require(channel.ends_at is None, "stopped already")
    channel.ends_at = now() + TIME_TO_COLLECT


@instruction
def close(sender: Signer, channel: Mut[Channel], payer: Mut[AnyAccount]) -> None:
    """The rest goes back to the payer. The receiver can do this at any time."""
    require(channel.payer == payer.key, "wrong payer")
    if sender.key != channel.receiver:
        ends_at = channel.ends_at
        require(ends_at is not None and now() >= ends_at, "the receiver can still collect")
    close_account(account=channel, target=payer)
