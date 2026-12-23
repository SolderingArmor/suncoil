"""A last will. The owner uses the safe like a wallet, and each use shows that
they are alive. After a long silence the heirs get their shares, of SOL and
of any token. Nobody can open the safe earlier."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    close_account, create_token_account, data_size, i64, instruction, lamports_of, minimum_balance, mul_div, now, require, struct,
    transfer_lamports, transfer_tokens, u16, u64,
)

DAY: i64 = 24 * 60 * 60
MAX_HEIRS: u64 = 10
ALL: u64 = 10_000  # shares are in hundredths of a percent


@struct
class Heir:
    person: Address
    share: u16


@account
class Will:
    """Holds the SOL itself: send some to its address."""

    owner: Address
    silence: i64  # seconds
    seen_at: i64
    is_open: bool  # the heirs have begun; nothing can be changed any more
    sol: u64  # at that moment
    heirs: Annotated[list[Heir], Max(MAX_HEIRS)]
    paid: Annotated[list[Address], Max(MAX_HEIRS)]  # have their SOL
    last_words: Annotated[str, Max(200)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("will", self.owner)

    def check_owner(self, owner: Address) -> None:
        """Every use counts as a sign of life."""
        require(condition=self.owner == owner, message="not your will")
        require(condition=not self.is_open, message="the heirs have it already")
        self.seen_at = now()

    def share_of(self, person: Address) -> u64:
        for heir in self.heirs:
            if heir.person == person:
                return u64(heir.share)
        raise ValueError("not an heir")

    @property
    def free_sol(self) -> u64:
        return lamports_of(self) - minimum_balance(data_size(self))


@account
class Token:
    """What the heirs have got of one kind of token."""

    will: Address
    mint: Address
    safe: Address  # only this one counts, not others with the same owner
    amount: u64  # when the first heir came
    paid: Annotated[list[Address], Max(MAX_HEIRS)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("token", self.will, self.mint)


def check_heirs(heirs: Annotated[list[Heir], Max(MAX_HEIRS)]) -> None:
    require(condition=sum(u64(heir.share) for heir in heirs) == ALL, message="all shares together must be 10000")
    require(condition=len({heir.person for heir in heirs}) == len(heirs), message="a person is there twice")


@instruction
def write_will(
    owner: Payer, will: Init[Will], days: u16, heirs: Annotated[list[Heir], Max(MAX_HEIRS)],
    last_words: Annotated[str, Max(200)],
) -> None:
    require(condition=days >= 30, message="at least 30 days, so holidays are not a problem")
    check_heirs(heirs)
    will.owner = owner.key
    will.silence = i64(days) * DAY
    will.seen_at = now()
    will.heirs = heirs
    will.last_words = last_words


@instruction
def change_will(
    owner: Signer, will: Mut[Will], heirs: Annotated[list[Heir], Max(MAX_HEIRS)], last_words: Annotated[str, Max(200)],
) -> None:
    will.check_owner(owner.key)
    check_heirs(heirs)
    will.heirs = heirs
    will.last_words = last_words


@instruction
def alive(owner: Signer, will: Mut[Will]) -> i64:
    """Returns the time until which the owner has to show up again."""
    will.check_owner(owner.key)
    return will.seen_at + will.silence


@instruction
def send(owner: Signer, will: Mut[Will], target: Mut[AnyAccount], amount: u64) -> None:
    will.check_owner(owner.key)
    transfer_lamports(source=will, target=target, amount=amount)


@instruction
def open_tokens(payer: Payer, will: Will, token: Init[Token], mint: Mint, safe: Mut[AnyAccount]) -> None:
    """The place for a kind of token. It is a usual token account: send
    tokens to it from any wallet. Anybody can do this, also later."""
    token.will = address_of(will)
    token.mint = mint.key
    token.safe = safe.key
    create_token_account(payer=payer, account=safe, owner=will, mint=mint)


@instruction
def send_tokens(owner: Signer, will: Mut[Will], safe: Mut[TokenAccount], target: Mut[TokenAccount], amount: u64) -> None:
    will.check_owner(owner.key)
    transfer_tokens(source=safe, target=target, authority=will, amount=amount)


@instruction
def open_will(will: Mut[Will]) -> None:
    """After the silence. Anybody can send this, for example an heir."""
    require(condition=not will.is_open, message="it is open already")
    require(condition=now() > will.seen_at + will.silence, message="the owner still has time to show up")
    will.is_open = True
    will.sol = will.free_sol
    print(will.last_words)


@instruction
def inherit(will: Mut[Will], heir: Mut[AnyAccount]) -> u64:
    """Pays the SOL of an heir. The last one gets what remains."""
    require(condition=will.is_open, message="open the will first")
    require(condition=heir.key not in will.paid, message="paid already")
    part = mul_div(a=will.sol, b=will.share_of(heir.key), divisor=ALL)
    will.paid.append(heir.key)
    if len(will.paid) == len(will.heirs):
        part = will.free_sol
    transfer_lamports(source=will, target=heir, amount=part)
    return part


@instruction
def inherit_tokens(
    will: Will, token: Mut[Token], safe: Mut[TokenAccount], heir: Address, target: Mut[TokenAccount],
) -> u64:
    """The same for a token. Anybody can send this."""
    require(condition=will.is_open, message="open the will first")
    require(condition=token.will == address_of(will) and token.safe == safe.key, message="not a safe of this will")
    require(condition=target.owner == heir, message="not the tokens of this heir")
    if not token.paid:
        token.amount = safe.amount
    require(condition=heir not in token.paid, message="paid already")
    part = mul_div(a=token.amount, b=will.share_of(heir), divisor=ALL)
    token.paid.append(heir)
    if len(token.paid) == len(will.heirs):
        part = safe.amount
    transfer_tokens(source=safe, target=target, authority=will, amount=part)
    return part


@instruction
def tear_up(owner: Mut[Signer], will: Mut[Will]) -> None:
    """Ends it and returns all SOL. Send the tokens away before."""
    will.check_owner(owner.key)
    close_account(account=will, target=owner)
