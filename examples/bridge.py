"""One side of a bridge between two blockchains. Tokens are locked on the other
one; guardians watch it and sign a message for each deposit. With enough
signatures, this program mints the same amount here. Burning the tokens here
gives an event, for which the guardians unlock them there."""

from typing import Annotated

from suncoil import (
    Address, Exactly, Init, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, Transaction, account, address_of,
    burn_tokens, create_mint, emit, event, i64, instruction, mint_tokens, now, require, u8, u32, u64,
)

MAX_GUARDIANS: u32 = 7
DAY: i64 = 24 * 60 * 60
DEPOSIT: u8 = 1  # the first byte of a message, so one kind can never be read as another one

Guardians = Annotated[list[Address], Max(MAX_GUARDIANS)]


@account
class Bridge:
    admin: Address
    token: Address
    guardians: Guardians
    needed: u8
    is_paused: bool
    daily_limit: u64  # so stolen keys cannot take everything at once
    day: i64
    minted_today: u64
    burned: u64  # how often, which is the number of the next one

    def seeds(self) -> tuple[Seed, ...]:
        return ("bridge", self.token)

    def set_guardians(self, guardians: Guardians, needed: u8) -> None:
        require(condition=all(guardians.count(guardian) == 1 for guardian in guardians),
                message="a guardian is there twice")
        require(condition=len(guardians) // 2 < u64(needed) <= len(guardians),
                message="more than half of the guardians must sign")
        self.guardians = guardians
        self.needed = needed

    def count_minted(self, amount: u64) -> None:
        today = now() // DAY
        if self.day != today:
            self.day, self.minted_today = today, 0
        self.minted_today += amount
        require(condition=self.minted_today <= self.daily_limit, message="the limit for today is reached")


@account
class Claimed:
    """Exists for each deposit that was paid out here."""

    bridge: Address
    number: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("claimed", self.bridge, self.number)


@event
class Burned:
    bridge: Address
    number: u64
    amount: u64
    receiver: Annotated[bytes, Exactly(32)]  # on the other blockchain


@instruction
def create(
    admin: Payer, bridge: Init[Bridge], token: Mut[Signer], guardians: Guardians, needed: u8, daily_limit: u64,
) -> None:
    create_mint(payer=admin, mint=token, authority=address_of(bridge), decimals=8)
    bridge.admin = admin.key
    bridge.token = token.key
    bridge.daily_limit = daily_limit
    bridge.set_guardians(guardians=guardians, needed=needed)


@instruction
def change(admin: Signer, bridge: Mut[Bridge], guardians: Guardians, needed: u8, daily_limit: u64, is_paused: bool) -> None:
    require(condition=bridge.admin == admin.key, message="only the admin")
    bridge.daily_limit = daily_limit
    bridge.is_paused = is_paused
    bridge.set_guardians(guardians=guardians, needed=needed)


@instruction
def claim(
    payer: Payer, bridge: Mut[Bridge], claimed: Init[Claimed], token: Mut[Mint], target: Mut[TokenAccount],
    transaction: Transaction, number: u64, amount: u64, signers: Annotated[list[u8], Max(MAX_GUARDIANS)],
) -> None:
    """``signers`` are positions in ``bridge.guardians``. Their signature
    checks come right before this instruction, in the same order."""
    require(condition=not bridge.is_paused, message="the bridge is paused")
    require(condition=token.key == bridge.token, message="wrong token")
    require(condition=len(signers) >= u64(bridge.needed), message="not enough signatures")
    require(condition=len(signers) <= transaction.current_index, message="the signature checks are missing")
    first = transaction.current_index - len(signers)
    for i, signer in enumerate(signers):
        # In order, so no signature counts twice.
        require(condition=i == 0 or signers[i - 1] < signer, message="signers must be in order")
        check = transaction.instructions[first + i]
        # The bridge is in the message: a signature for another one is not valid here.
        is_signed = check.verifies(
            bridge.guardians[signer], DEPOSIT, address_of(bridge), number, target.key, amount)
        require(condition=is_signed, message="a guardian did not sign this")
    claimed.bridge = address_of(bridge)
    claimed.number = number
    bridge.count_minted(amount)
    mint_tokens(mint=token, target=target, authority=bridge, amount=amount)


@instruction
def burn(
    owner: Signer, bridge: Mut[Bridge], token: Mut[Mint], source: Mut[TokenAccount], amount: u64,
    receiver: Annotated[bytes, Exactly(32)],
) -> None:
    require(condition=not bridge.is_paused, message="the bridge is paused")
    require(condition=token.key == bridge.token, message="wrong token")
    require(condition=amount > 0, message="nothing to burn")
    emit(Burned(bridge=address_of(bridge), number=bridge.burned, amount=amount, receiver=receiver))
    bridge.burned += 1
    burn_tokens(source=source, mint=token, authority=owner, amount=amount)
