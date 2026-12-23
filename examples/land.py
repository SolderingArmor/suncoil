"""Land that is always for sale. Each owner says what their plot is worth and
pays a tax on this price. Anybody can buy the plot for it. So nobody keeps
land without using it, and nobody names a wrong price. (Economists call this
a Harberger tax.)"""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mut, Payer, Seed, Signer, account, address_of, i64, instruction,
    mul_div_up, now, require, transfer_lamports, u8, u64,
)

YEAR: i64 = 365 * 24 * 60 * 60


@account
class Land:
    mayor: Address
    name: Annotated[str, Max(32)]
    width: u8
    height: u8
    tax: u64  # percent of the price in a year
    treasury: u64  # taxes that nobody has spent yet

    def seeds(self) -> tuple[Seed, ...]:
        return ("land", self.name)


@account
class Plot:
    """Holds the taxes that are paid in advance."""

    land: Address
    x: u8
    y: u8
    owner: Address | None
    price: u64
    deposit: u64
    taxed_at: i64
    text: Annotated[str, Max(100)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("plot", self.land, self.x, self.y)

    def tax_until_now(self, tax: u64) -> u64:
        """Rounded up, so asking often does not make it cheaper."""
        if self.owner is None:
            return 0
        return mul_div_up(a=self.price, b=tax * u64(now() - self.taxed_at), divisor=100 * u64(YEAR))

    def settle(self, land: Mut[Land]) -> None:
        """Takes the tax. Without a deposit, the plot is free again."""
        due = self.tax_until_now(land.tax)
        taken = min(due, self.deposit)
        self.deposit -= taken
        self.taxed_at = now()
        land.treasury += taken
        transfer_lamports(source=self, target=land, amount=taken)
        if self.owner is not None and self.deposit == 0:
            self.owner = None
            self.price = 0
            self.text = ""


@instruction
def found(mayor: Payer, land: Init[Land], name: Annotated[str, Max(32)], width: u8, height: u8, tax: u64) -> None:
    require(condition=width > 0 and height > 0, message="no land")
    require(condition=1 <= tax <= 1000, message="a tax from 1 % to 1000 % in a year")
    land.mayor = mayor.key
    land.name = name
    land.width = width
    land.height = height
    land.tax = tax


@instruction
def measure(payer: Payer, land: Land, plot: Init[Plot], x: u8, y: u8) -> None:
    """Creates a plot, which is free at first. Anybody can do this once."""
    require(condition=x < land.width and y < land.height, message="outside of this land")
    plot.land = address_of(land)
    plot.x = x
    plot.y = y


@instruction
def buy(
    buyer: Mut[Signer], land: Mut[Land], plot: Mut[Plot], seller: Mut[AnyAccount], max_price: u64, new_price: u64,
    deposit: u64,
) -> u64:
    """Pays the price of the owner, and names a new one. ``seller`` is the
    owner; for a free plot, any account. Returns what the buyer has paid."""
    require(condition=plot.land == address_of(land), message="another land")
    require(condition=new_price > 0 and deposit > 0, message="a price, and a deposit for the tax")
    seller_address = plot.owner
    due = plot.tax_until_now(land.tax)
    is_free = seller_address is None or due >= plot.deposit
    price = 0 if is_free else plot.price
    rest = 0 if is_free else plot.deposit - due
    require(condition=price <= max_price, message="the price is higher now")
    require(condition=is_free or seller_address == seller.key, message="wrong seller")
    require(condition=is_free or seller_address != buyer.key, message="it is yours already")
    transfer_lamports(source=buyer, target=plot, amount=deposit)
    transfer_lamports(source=buyer, target=seller, amount=price)
    plot.settle(land)
    transfer_lamports(source=plot, target=seller, amount=rest)
    plot.owner = buyer.key
    plot.price = new_price
    plot.deposit = deposit
    plot.text = ""
    return price


@instruction
def change(
    owner: Mut[Signer], land: Mut[Land], plot: Mut[Plot], price: u64, more_deposit: u64, text: Annotated[str, Max(100)],
) -> None:
    require(condition=plot.land == address_of(land), message="another land")
    require(condition=price > 0, message="a price is missing")
    transfer_lamports(source=owner, target=plot, amount=more_deposit)
    plot.settle(land)
    require(condition=plot.owner == owner.key, message="not yours, or not any more")
    plot.price = price
    plot.text = text
    plot.deposit += more_deposit


@instruction
def leave(owner: Mut[Signer], land: Mut[Land], plot: Mut[Plot]) -> u64:
    """Gives the plot up and returns the rest of the deposit."""
    require(condition=plot.land == address_of(land), message="another land")
    plot.settle(land)
    require(condition=plot.owner == owner.key, message="not yours, or not any more")
    rest = plot.deposit
    plot.owner, plot.price, plot.deposit, plot.text = None, 0, 0, ""
    transfer_lamports(source=plot, target=owner, amount=rest)
    return rest


@instruction
def collect(land: Mut[Land], plot: Mut[Plot]) -> None:
    """Takes the tax of a plot. Anybody can send this."""
    require(condition=plot.land == address_of(land), message="another land")
    plot.settle(land)


@instruction
def spend(mayor: Signer, land: Mut[Land], target: Mut[AnyAccount], amount: u64) -> None:
    """Taxes are for everybody: the mayor pays for something with them."""
    require(condition=land.mayor == mayor.key, message="not the mayor")
    require(condition=amount <= land.treasury, message="not so much")
    land.treasury -= amount
    transfer_lamports(source=land, target=target, amount=amount)
