"""Test program: PDA accounts (ADR 0003) with every kind of seed."""

from suncoil import Address, Init, InitIfNeeded, Mut, Payer, Seed, Signer, account, instruction, require, transfer_lamports, u8, u64


@account
class Vault:
    owner: Address
    id: u64
    balance: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("vault", self.owner, self.id)


@account
class Config:
    flag: bool
    value: u64

    def seeds(self) -> tuple[Seed, ...]:
        return (b"config\x00", u8(1), self.flag)


@instruction
def open_vault(owner: Payer, vault: Init[Vault], id: u64) -> None:
    vault.owner = owner.key
    vault.id = id


@instruction
def deposit(owner: Signer, vault: Mut[Vault], amount: u64) -> None:
    require(condition=vault.owner == owner.key, message="not your vault")
    vault.balance += amount


@instruction
def init_config(payer: Payer, config: Init[Config], flag: bool, value: u64) -> None:
    config.flag = flag
    if not flag:
        return
    config.value = value


@instruction
def mirror(vault: Vault, config: Mut[Config]) -> None:
    config.value = vault.balance


@account
class Stats:
    user: Address
    visits: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("stats", self.user)


@instruction
def visit(payer: Payer, stats: InitIfNeeded[Stats], user: Address, gift: u64) -> None:
    stats.user = user
    stats.visits += 1
    transfer_lamports(source=payer, target=stats, amount=gift)
