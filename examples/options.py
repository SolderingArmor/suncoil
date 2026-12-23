"""Options: the right to buy (call) or sell (put) tokens at a fixed price until
a fixed time. The writer locks everything that can become due, so the holder
does not need to trust them, and gets the premium for it."""

from enum import Enum

from suncoil import (
    Address, AnyAccount, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, close_account, close_token_account,
    create_token_account, i64, instruction, now, require, transfer_tokens, u64,
)


class Kind(Enum):
    CALL = 0
    PUT = 1


@account
class Option:
    writer: Address
    number: u64
    kind: Kind
    token_mint: Address
    money_mint: Address
    token_safe: Address  # both belong to this account
    money_safe: Address
    size: u64  # tokens
    strike: u64  # money for all of them
    premium: u64
    expires_at: i64
    holder: Address | None
    is_exercised: bool

    def seeds(self) -> tuple[Seed, ...]:
        return ("option", self.writer, self.number)

    def check_safes(self, tokens: TokenAccount, money: TokenAccount) -> None:
        require(condition=tokens.key == self.token_safe and money.key == self.money_safe, message="wrong safes")


@instruction
def write_option(
    writer: Payer, option: Init[Option], token_mint: Mint, money_mint: Mint, token_safe: Mut[AnyAccount],
    money_safe: Mut[AnyAccount], source: Mut[TokenAccount], number: u64, kind: Kind, size: u64, strike: u64, premium: u64,
    expires_at: i64,
) -> None:
    """``source`` pays the tokens for a call, or the money for a put."""
    require(condition=token_mint.key != money_mint.key, message="two different tokens are needed")
    require(condition=size > 0 and strike > 0 and premium > 0, message="size, strike and premium must be more than 0")
    require(condition=expires_at > now(), message="that is in the past")
    create_token_account(payer=writer, account=token_safe, owner=option, mint=token_mint)
    create_token_account(payer=writer, account=money_safe, owner=option, mint=money_mint)
    option.writer = writer.key
    option.number = number
    option.kind = kind
    option.token_mint = token_mint.key
    option.money_mint = money_mint.key
    option.token_safe = token_safe.key
    option.money_safe = money_safe.key
    option.size = size
    option.strike = strike
    option.premium = premium
    option.expires_at = expires_at
    match kind:
        case Kind.CALL:
            transfer_tokens(source=source, target=token_safe, authority=writer, amount=size)
        case Kind.PUT:
            transfer_tokens(source=source, target=money_safe, authority=writer, amount=strike)


@instruction
def buy(buyer: Signer, option: Mut[Option], source: Mut[TokenAccount], target: Mut[TokenAccount]) -> None:
    """An option never changes after it was written, so the buyer gets what
    they have seen."""
    require(condition=option.holder is None, message="sold already")
    require(condition=now() < option.expires_at, message="this option has expired")
    require(condition=target.owner == option.writer and target.mint == option.money_mint,
            message="the premium belongs to the writer")
    option.holder = buyer.key
    transfer_tokens(source=source, target=target, authority=buyer, amount=option.premium)


@instruction
def give(holder: Signer, option: Mut[Option], new_holder: Address) -> None:
    require(condition=option.holder == holder.key, message="not your option")
    option.holder = new_holder


@instruction
def exercise(
    holder: Signer, option: Mut[Option], token_safe: Mut[TokenAccount], money_safe: Mut[TokenAccount],
    holder_tokens: Mut[TokenAccount], holder_money: Mut[TokenAccount],
) -> None:
    """The holder pays into a safe, not to the writer: so the writer cannot
    stop this by closing an account."""
    require(condition=option.holder == holder.key, message="not your option")
    require(condition=not option.is_exercised, message="exercised already")
    require(condition=now() < option.expires_at, message="this option has expired")
    option.check_safes(tokens=token_safe, money=money_safe)
    option.is_exercised = True
    match option.kind:
        case Kind.CALL:
            transfer_tokens(source=holder_money, target=money_safe, authority=holder, amount=option.strike)
            transfer_tokens(source=token_safe, target=holder_tokens, authority=option, amount=option.size)
        case Kind.PUT:
            transfer_tokens(source=holder_tokens, target=token_safe, authority=holder, amount=option.size)
            transfer_tokens(source=money_safe, target=holder_money, authority=option, amount=option.strike)


@instruction
def finish(
    writer: Mut[Signer], option: Mut[Option], token_safe: Mut[TokenAccount], money_safe: Mut[TokenAccount],
    writer_tokens: Mut[TokenAccount], writer_money: Mut[TokenAccount],
) -> None:
    """Everything in the safes goes to the writer once nobody has a right to
    it: after the option was used, has expired, or before it was sold."""
    require(condition=option.writer == writer.key, message="not your option")
    is_over = option.is_exercised or option.holder is None or now() >= option.expires_at
    require(condition=is_over, message="the holder can still use this option")
    option.check_safes(tokens=token_safe, money=money_safe)
    if token_safe.amount > 0:
        transfer_tokens(source=token_safe, target=writer_tokens, authority=option, amount=token_safe.amount)
    if money_safe.amount > 0:
        transfer_tokens(source=money_safe, target=writer_money, authority=option, amount=money_safe.amount)
    close_token_account(account=token_safe, target=writer, authority=option)
    close_token_account(account=money_safe, target=writer, authority=option)
    close_account(account=option, target=writer)
