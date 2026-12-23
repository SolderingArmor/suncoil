"""Payments that flow by the second, for example a salary. The sender locks the
tokens; the receiver takes what has become theirs at any time. The sender can
stop the stream and gets back what has not flowed yet."""

from suncoil import (
    Address, AnyAccount, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, close_account,
    close_token_account, create_token_account, i64, instruction, now, require, transfer_tokens, u64,
)


@account
class Stream:
    sender: Address
    receiver: Address
    number: u64  # the sender can have several streams to one receiver
    mint: Address
    safe: Address
    rate: u64  # tokens per second, in the smallest unit
    starts_at: i64
    ends_at: i64
    taken: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("stream", self.sender, self.receiver, self.number)

    def flowed(self) -> u64:
        """Everything that belongs to the receiver, with what they took."""
        until = min(now(), self.ends_at)
        return 0 if until <= self.starts_at else self.rate * u64(until - self.starts_at)


@instruction
def create(
    sender: Payer, stream: Init[Stream], receiver: Address, mint: Mint, safe: Mut[AnyAccount], source: Mut[TokenAccount],
    number: u64, rate: u64, starts_at: i64, seconds: u64,
) -> None:
    """Locks ``rate * seconds`` tokens, so nothing is ever rounded."""
    require(condition=rate > 0 and seconds > 0, message="nothing would flow")
    require(condition=starts_at >= now(), message="a stream cannot start in the past")
    create_token_account(payer=sender, account=safe, owner=stream, mint=mint)
    stream.sender = sender.key
    stream.receiver = receiver
    stream.number = number
    stream.mint = mint.key
    stream.safe = safe.key
    stream.rate = rate
    stream.starts_at = starts_at
    stream.ends_at = starts_at + i64(seconds)
    transfer_tokens(source=source, target=safe, authority=sender, amount=rate * seconds)


@instruction
def extend(sender: Signer, stream: Mut[Stream], safe: Mut[TokenAccount], source: Mut[TokenAccount], seconds: u64) -> None:
    require(condition=stream.sender == sender.key, message="not your stream")
    require(condition=safe.key == stream.safe, message="wrong safe")
    require(condition=now() < stream.ends_at, message="this stream has ended")
    stream.ends_at += i64(seconds)
    transfer_tokens(source=source, target=safe, authority=sender, amount=stream.rate * seconds)


@instruction
def take(receiver: Signer, stream: Mut[Stream], safe: Mut[TokenAccount], target: Mut[TokenAccount]) -> u64:
    """Pays everything that has flowed since the last time."""
    require(condition=stream.receiver == receiver.key, message="not your stream")
    require(condition=safe.key == stream.safe, message="wrong safe")
    amount = stream.flowed() - stream.taken
    stream.taken += amount
    transfer_tokens(source=safe, target=target, authority=stream, amount=amount)
    return amount


@instruction
def stop(sender: Signer, stream: Mut[Stream], safe: Mut[TokenAccount], target: Mut[TokenAccount]) -> u64:
    """The rest goes back to the sender. What has flowed stays here for the
    receiver, so stopping does not need anything from them."""
    require(condition=stream.sender == sender.key, message="not your stream")
    require(condition=safe.key == stream.safe, message="wrong safe")
    require(condition=now() < stream.ends_at, message="this stream has ended")
    ends_at = max(now(), stream.starts_at)
    rest = stream.rate * u64(stream.ends_at - ends_at)
    stream.ends_at = ends_at
    transfer_tokens(source=safe, target=target, authority=stream, amount=rest)
    return rest


@instruction
def close(sender: Mut[Signer], stream: Mut[Stream], safe: Mut[TokenAccount]) -> None:
    """Returns the rent once the receiver has everything."""
    require(condition=stream.sender == sender.key, message="not your stream")
    require(condition=safe.key == stream.safe, message="wrong safe")
    require(condition=now() >= stream.ends_at and stream.taken == stream.flowed(),
            message="the receiver has not taken everything")
    close_token_account(account=safe, target=sender, authority=stream)
    close_account(account=stream, target=sender)
