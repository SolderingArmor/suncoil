"""A token launcher. Anybody creates a coin, and a bonding curve sells it: the
price follows from how many are sold, so there is always a buyer and a seller.
When all are sold, trading stops here and the SOL starts a pool elsewhere."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, Wallet, account, address_of, create_mint,
    create_token_account, emit, event, instruction, mint_tokens, mul_div, mul_div_up, require, set_mint_authority,
    transfer_lamports, transfer_tokens, u64,
)

SUPPLY: u64 = 1_000_000_000_000_000  # a billion coins with 6 decimals
FOR_SALE: u64 = 800_000_000_000_000  # the rest goes into the pool afterwards
# The curve is a pool (x * y = k) that starts with SOL that is not there.
VIRTUAL_SOL: u64 = 30_000_000_000
VIRTUAL_COINS: u64 = 1_073_000_000_000_000
FEE: u64 = 100  # of 10,000: 1 %


@account
class Config:
    admin: Address
    fees_to: Address

    def seeds(self) -> tuple[Seed, ...]:
        return ("config",)


@account
class Curve:
    mint: Address
    creator: Address
    safe: Address  # holds the coins that are not sold
    sol: u64  # collected so far
    sold: u64
    is_complete: bool

    def seeds(self) -> tuple[Seed, ...]:
        return ("curve", self.mint)

    def cost(self, coins: u64) -> u64:
        """The SOL to pay for ``coins``, rounded up."""
        return mul_div_up(a=VIRTUAL_SOL + self.sol, b=coins, divisor=VIRTUAL_COINS - self.sold - coins)

    def proceeds(self, coins: u64) -> u64:
        """The SOL that ``coins`` are worth when they come back, rounded down."""
        return mul_div(a=VIRTUAL_SOL + self.sol, b=coins, divisor=VIRTUAL_COINS - self.sold + coins)


@event
class Trade:
    mint: Address
    trader: Address
    is_buy: bool
    coins: u64
    sol: u64


@instruction
def configure(admin: Payer, config: Init[Config], fees_to: Address) -> None:
    """Call this right after the deployment: the first caller is the admin."""
    config.admin = admin.key
    config.fees_to = fees_to


@instruction
def launch(
    creator: Payer, curve: Init[Curve], mint: Mut[Signer], safe: Mut[AnyAccount], name: Annotated[str, Max(32)],
    symbol: Annotated[str, Max(10)], uri: Annotated[str, Max(200)],
) -> None:
    """``mint`` is a new keypair: the address of the coin."""
    curve.mint = mint.key
    curve.creator = creator.key
    curve.safe = safe.key
    create_mint(payer=creator, mint=mint, authority=address_of(curve), decimals=6, name=name, symbol=symbol, uri=uri)
    # All coins are created now, and nobody can ever create more.
    create_token_account(payer=creator, account=safe, owner=curve, mint=mint)
    mint_tokens(mint=mint, target=safe, authority=curve, amount=SUPPLY)
    set_mint_authority(mint=mint, authority=curve, new_authority=None)


@instruction
def buy(
    trader: Payer, config: Config, fees: Mut[Wallet], curve: Mut[Curve], mint: Mint, safe: Mut[TokenAccount],
    coins: Mut[AnyAccount], amount: u64, at_most: u64,
) -> u64:
    """Buys ``amount`` coins, or those that are left. Returns the price."""
    require(condition=fees.key == config.fees_to, message="wrong account for fees")
    # The curve can own other token accounts; coins sold into one of them
    # would be missing here.
    require(condition=curve.mint == mint.key and curve.safe == safe.key, message="wrong coin")
    require(condition=not curve.is_complete, message="all coins are sold")

    bought = min(amount, FOR_SALE - curve.sold)
    require(condition=bought > 0, message="nothing to buy")
    cost = curve.cost(bought)
    fee = mul_div_up(a=cost, b=FEE, divisor=10_000)
    require(condition=cost + fee <= at_most, message="the price has changed")

    curve.sol += cost
    curve.sold += bought
    curve.is_complete = curve.sold == FOR_SALE
    emit(Trade(mint=mint.key, trader=trader.key, is_buy=True, coins=bought, sol=cost))
    create_token_account(payer=trader, account=coins, owner=trader, mint=mint)
    transfer_tokens(source=safe, target=coins, authority=curve, amount=bought, mint=mint)
    transfer_lamports(source=trader, target=curve, amount=cost)
    transfer_lamports(source=trader, target=fees, amount=fee)
    return cost + fee


@instruction
def sell(
    trader: Mut[Signer], config: Config, fees: Mut[Wallet], curve: Mut[Curve], mint: Mint, safe: Mut[TokenAccount],
    coins: Mut[TokenAccount], amount: u64, at_least: u64,
) -> u64:
    """Sells coins back to the curve. Returns what the trader gets."""
    require(condition=fees.key == config.fees_to, message="wrong account for fees")
    require(condition=curve.mint == mint.key and curve.safe == safe.key, message="wrong coin")
    require(condition=not curve.is_complete, message="all coins are sold")
    require(condition=amount > 0, message="nothing to sell")

    proceeds = curve.proceeds(amount)
    fee = mul_div_up(a=proceeds, b=FEE, divisor=10_000)
    require(condition=proceeds - fee >= at_least, message="the price has changed")

    curve.sol -= proceeds
    curve.sold -= amount
    emit(Trade(mint=mint.key, trader=trader.key, is_buy=False, coins=amount, sol=proceeds))
    transfer_tokens(source=coins, target=safe, authority=trader, amount=amount, mint=mint)
    transfer_lamports(source=curve, target=trader, amount=proceeds - fee)
    transfer_lamports(source=curve, target=fees, amount=fee)
    return proceeds - fee


@instruction
def graduate(
    admin: Payer, config: Config, curve: Mut[Curve], mint: Mint, safe: Mut[TokenAccount], coins: Mut[AnyAccount],
) -> None:
    """Hands SOL and coins to the admin, who opens a pool with them."""
    require(condition=config.admin == admin.key, message="only the admin")
    require(condition=curve.mint == mint.key and curve.safe == safe.key, message="wrong coin")
    require(condition=curve.is_complete, message="not all coins are sold")
    require(condition=curve.sol > 0, message="done already")
    collected = curve.sol
    curve.sol = 0
    create_token_account(payer=admin, account=coins, owner=admin, mint=mint)
    transfer_tokens(source=safe, target=coins, authority=curve, amount=SUPPLY - FOR_SALE, mint=mint)
    transfer_lamports(source=curve, target=admin, amount=collected)
