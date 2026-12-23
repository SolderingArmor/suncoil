"""A coin that is worth a dollar, because more than a dollar of another token
is locked for each one. Everybody can lock tokens in a vault and mint coins
against them, for a yearly fee. If the locked tokens lose value, anybody can
burn coins to take them, with a bonus. The price comes from oracle.py."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, At, Init, InitIfNeeded, Mint, Mut, Payer, Program, Seed, Signer, TokenAccount, account,
    address_of, burn_tokens, create_mint, create_token_account, discriminator, i64, instruction, invoke, mint_tokens,
    mul_div, mul_div_up, now, readonly, require, returned_value, transfer_tokens, u64, u128,
)

ORACLE: Address = Address("7wzPJoUZCdZbCNkgxFrvfHJuzL8pRGFCMGiqEsnjJAJT")  # the address of your oracle program
ONE: u128 = 1_000_000_000  # prices and rates have nine decimals
START: u128 = 1_000_000_000_000_000_000  # of `index`, which has more decimals
MINT_LIMIT: u128 = 150  # percent: a vault must be worth this much of its debt
SAFE_LIMIT: u128 = 130  # below this, others may take from it
BONUS: u128 = 10
SMALLEST_DEBT: u64 = 100_000_000  # small vaults would not be worth the fee of a liquidation


@account
class Bank:
    """One for each kind of locked token. It is the authority of the coin."""

    admin: Address
    locked_mint: Address
    coin: Address
    safe: Address
    feed: Address  # coins for one locked token, times ONE
    fee: u64  # per second, times ONE
    index: u128  # what a debt of START has grown to
    updated_at: i64
    parts: u128  # of all vaults

    def seeds(self) -> tuple[Seed, ...]:
        return ("bank", self.admin, self.locked_mint)

    def add_fees(self) -> None:
        passed = u128(now() - self.updated_at)
        self.index += mul_div_up(self.index, u128(self.fee) * passed, ONE)
        self.updated_at = now()

    def debt_of(self, parts: u128) -> u64:
        """In coins, rounded up."""
        return u64(mul_div_up(parts, self.index, START))


@account
class Vault:
    bank: Address
    owner: Address
    locked: u64
    parts: u128  # the debt; it grows with the index of the bank

    def seeds(self) -> tuple[Seed, ...]:
        return ("vault", self.bank, self.owner)


def price_of(oracle: Program, feed: AnyAccount, bank: Bank) -> u128:
    require(feed.key == bank.feed, "wrong price feed")
    invoke(oracle, accounts=[readonly(feed)], data=discriminator("global:price"))
    return u128(returned_value(oracle, u64))


def is_covered(debt: u64, locked: u64, price: u128, percent: u128) -> bool:
    return u128(debt) * percent <= mul_div(u128(locked), price, ONE) * 100


@instruction
def create_bank(
    admin: Payer, bank: Init[Bank], locked_mint: Mint, coin: Mut[Signer], safe: Mut[AnyAccount], feed: Address, fee: u64,
) -> None:
    require(u128(fee) < ONE // 1_000_000, "that would be more than 0.0001 % in a second")
    create_mint(admin, coin, address_of(bank), 6)
    create_token_account(admin, safe, bank, locked_mint)
    bank.admin = admin.key
    bank.locked_mint = locked_mint.key
    bank.coin = coin.key
    bank.safe = safe.key
    bank.feed = feed
    bank.fee = fee
    bank.index = START
    bank.updated_at = now()


@instruction
def lock(
    owner: Payer, bank: Bank, vault: InitIfNeeded[Vault], safe: Mut[TokenAccount], source: Mut[TokenAccount], amount: u64,
) -> None:
    require(safe.key == bank.safe, "wrong safe")
    vault.bank = address_of(bank)
    vault.owner = owner.key
    vault.locked += amount
    transfer_tokens(source, safe, owner, amount)


@instruction
def unlock(
    owner: Signer, bank: Mut[Bank], vault: Mut[Vault], safe: Mut[TokenAccount], target: Mut[TokenAccount],
    feed: AnyAccount, oracle: Annotated[Program, At(ORACLE)], amount: u64,
) -> None:
    require(vault.bank == address_of(bank) and vault.owner == owner.key, "not your vault")
    require(safe.key == bank.safe, "wrong safe")
    bank.add_fees()
    vault.locked -= amount
    if vault.parts > 0:
        price = price_of(oracle, feed, bank)
        require(is_covered(bank.debt_of(vault.parts), vault.locked, price, MINT_LIMIT), "the debt needs these tokens")
    transfer_tokens(safe, target, bank, amount)


@instruction
def mint(
    owner: Signer, bank: Mut[Bank], vault: Mut[Vault], coin: Mut[Mint], target: Mut[TokenAccount], feed: AnyAccount,
    oracle: Annotated[Program, At(ORACLE)], amount: u64,
) -> None:
    require(vault.bank == address_of(bank) and vault.owner == owner.key, "not your vault")
    require(coin.key == bank.coin, "wrong coin")
    bank.add_fees()
    parts = mul_div_up(u128(amount), START, bank.index)
    bank.parts += parts
    vault.parts += parts
    debt = bank.debt_of(vault.parts)
    require(debt >= SMALLEST_DEBT, "the debt would be too small")
    require(is_covered(debt, vault.locked, price_of(oracle, feed, bank), MINT_LIMIT), "lock more tokens")
    mint_tokens(coin, target, bank, amount)


@instruction
def repay(
    payer: Signer, bank: Mut[Bank], vault: Mut[Vault], coin: Mut[Mint], source: Mut[TokenAccount], at_most: u64,
) -> u64:
    """Burns ``at_most`` coins, or as many as are owed. Anybody may pay."""
    require(vault.bank == address_of(bank), "vault of another bank")
    require(coin.key == bank.coin, "wrong coin")
    bank.add_fees()
    amount, parts = to_pay(bank.debt_of(vault.parts), at_most, vault.parts)
    vault.parts -= parts
    bank.parts -= parts
    require(vault.parts == 0 or bank.debt_of(vault.parts) >= SMALLEST_DEBT, "the rest would be too small, repay all")
    burn_tokens(source, coin, payer, amount)
    return amount


def to_pay(debt: u64, at_most: u64, parts: u128) -> tuple[u64, u128]:
    """How many coins to burn, and which parts of the debt they pay off."""
    amount = min(debt, at_most)
    return amount, 0 if debt == 0 else mul_div(parts, u128(amount), u128(debt))


@instruction
def liquidate(
    liquidator: Signer, bank: Mut[Bank], vault: Mut[Vault], coin: Mut[Mint], safe: Mut[TokenAccount],
    source: Mut[TokenAccount], target: Mut[TokenAccount], feed: AnyAccount, oracle: Annotated[Program, At(ORACLE)],
    at_most: u64, at_least: u64,
) -> u64:
    """Burns coins for a vault that is not safe any more, and takes tokens of
    the same value plus the bonus. Returns how many tokens."""
    require(vault.bank == address_of(bank), "vault of another bank")
    require(coin.key == bank.coin and safe.key == bank.safe, "wrong coin or safe")
    bank.add_fees()
    price = price_of(oracle, feed, bank)
    debt = bank.debt_of(vault.parts)
    require(not is_covered(debt, vault.locked, price, SAFE_LIMIT), "this vault is safe")

    amount, parts = to_pay(debt, at_most, vault.parts)
    worth = mul_div(u128(amount) * (100 + BONUS), ONE, price * 100)
    seized = u64(min(worth, u128(vault.locked)))
    require(seized >= at_least, "the price has changed")
    vault.locked -= seized
    vault.parts -= parts
    bank.parts -= parts
    if vault.locked == 0:
        # Nobody will pay the rest. The coins for it still exist, and future
        # fees have to make up for them: see `collect_fees`.
        bank.parts -= vault.parts
        vault.parts = 0
    burn_tokens(source, coin, liquidator, amount)
    transfer_tokens(safe, target, bank, seized)
    return seized


@instruction
def collect_fees(bank: Mut[Bank], coin: Mut[Mint], target: Mut[TokenAccount]) -> u64:
    """Mints the fees for the admin: what all vaults owe, but no coin exists
    for yet. Without this, there would not be enough coins to repay all."""
    require(coin.key == bank.coin and target.owner == bank.admin, "wrong coin or not the admin's account")
    bank.add_fees()
    owed = u64(mul_div(bank.parts, bank.index, START))
    require(owed > coin.supply, "there are no fees yet")
    fees = owed - coin.supply
    mint_tokens(coin, target, bank, fees)
    return fees
