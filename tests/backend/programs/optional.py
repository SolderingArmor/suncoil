"""Optional accounts of every kind."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, At, Init, InitIfNeeded, Mut, Payer, Program, Seed, Signer, TokenAccount, Wallet, account,
    close_account, data_size, instruction, lamports_of, invoke, require, transfer_lamports, u8, u64,
)

MEMO = Address("MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr")

MemoProgram = Annotated[Program, At(MEMO)]


@account
class Profile:
    owner: Address
    points: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("profile", self.owner)

    def add(self, points: u64) -> None:
        self.points += points


@account
class Note:
    author: Address
    number: u8


@instruction
def create_profile(owner: Payer, profile: Init[Profile]) -> None:
    profile.owner = owner.key


def reward(profile: Mut[Profile], points: u64) -> u64:
    profile.points += points
    return profile.points


@instruction
def buy(buyer: Mut[Signer], profile: Mut[Profile], referrer: Mut[Profile] | None, price: u64) -> u64:
    """Points for the buyer, and a tenth for who sent them, if anybody did."""
    profile.points += price
    if referrer is None:
        return 0
    require(condition=referrer.owner != buyer.key, message="nobody refers themselves")
    referrer.add(price // 20)
    return reward(profile=referrer, points=price // 20)


@instruction
def write_note(payer: Payer, note: Init[Note] | None, profile: InitIfNeeded[Profile] | None, number: u8) -> u8:
    """Makes only the accounts that are given."""
    made: u8 = 0
    if note is not None:
        note.author = payer.key
        note.number = number
        made += 1
    if profile is not None:
        profile.owner = payer.key
        profile.points += 7
        made += 2
    return made


@instruction
def pay(payer: Mut[Signer], target: Mut[Wallet] | None, fallback: Mut[AnyAccount], helper: Signer | None, amount: u64) -> u64:
    if target is not None and helper is not None:
        transfer_lamports(source=payer, target=target, amount=amount)
        return 1 if helper.key == payer.key else 2
    transfer_lamports(source=payer, target=fallback, amount=amount)
    return 3 if helper is None else 4


@instruction
def look(tokens: TokenAccount | None, wallet: Wallet | None, memo: MemoProgram | None,
         anything: AnyAccount | None) -> u64:
    amount = tokens.amount if tokens is not None else 1
    has_wallet = not (wallet is None or lamports_of(wallet) == 0)
    size = 0 if anything is None else data_size(anything)
    return amount + (10 if has_wallet else 0) + (100 if memo is not None else 0) + size


@instruction
def drop_note(author: Mut[Signer], note: Mut[Note] | None) -> None:
    if note is None:
        return
    require(condition=note.author == author.key, message="only the author")
    close_account(account=note, target=author)


@instruction
def call_with(program: Program, profile: Mut[Profile] | None, rest: list[AnyAccount], data: u8) -> u64:
    """The called program may change what this one holds."""
    if profile is not None:
        profile.points += 1
    invoke(program=program, accounts=[*rest], data=(data,))
    return 0 if profile is None else profile.points
