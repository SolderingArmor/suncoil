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
    require(condition=number == payments.channels, message="not the next number")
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
    require(condition=channel.receiver == receiver.key, message="wrong receiver")
    require(condition=transaction.current_index > 0, message="the signature is missing")
    check = transaction.instructions[transaction.current_index - 1]
    require(condition=check.verifies(channel.signer, "voucher", address_of(channel), total),
            message="not a voucher of this channel")
    require(condition=total > channel.collected, message="an old voucher")
    require(condition=total <= channel.deposit, message="more than the deposit")
    amount = total - channel.collected
    channel.collected = total
    transfer_lamports(source=channel, target=receiver, amount=amount)
    return amount


@instruction
def stop(payer: Signer, channel: Mut[Channel]) -> None:
    """The receiver now has a day to send the last voucher."""
    require(condition=channel.payer == payer.key, message="not your channel")
    require(condition=channel.ends_at is None, message="stopped already")
    channel.ends_at = now() + TIME_TO_COLLECT


@instruction
def close(sender: Signer, channel: Mut[Channel], payer: Mut[AnyAccount]) -> None:
    """The rest goes back to the payer. The receiver can do this at any time."""
    require(condition=channel.payer == payer.key, message="wrong payer")
    if sender.key != channel.receiver:
        ends_at = channel.ends_at
        require(condition=ends_at is not None and now() >= ends_at, message="the receiver can still collect")
    close_account(account=channel, target=payer)
