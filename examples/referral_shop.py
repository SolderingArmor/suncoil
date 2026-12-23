"""A shop that pays customers for bringing others. Who brought a customer is
written down at the first purchase and stays: the customer cannot drop them
later to keep the reward. A purchase without a referrer leaves out the
account."""

from suncoil import (
    Address, Init, InitIfNeeded, Mut, Payer, Seed, Signer, account, address_of, emit, event, instruction, mul_div,
    require, transfer_lamports, u16, u64,
)


@account
class Shop:
    owner: Address
    price: u64
    reward: u16  # for the referrer, in hundredths of a percent
    income: u64  # what the owner can collect
    owed: u64  # to all referrers together

    def seeds(self) -> tuple[Seed, ...]:
        return ("shop", self.owner)


@account
class Customer:
    shop: Address
    owner: Address
    referrer: Address | None  # the `Customer` account, not the wallet
    bought: u64
    earned: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("customer", self.shop, self.owner)

    @property
    def is_new(self) -> bool:
        return self.bought == 0


@event
class Bought:
    customer: Address
    count: u64
    referrer: Address | None
    reward: u64


@instruction
def open_shop(owner: Payer, shop: Init[Shop], price: u64, reward: u16) -> None:
    require(condition=reward <= 5_000, message="at most half of the price")
    require(condition=price > 0, message="give a price")
    shop.owner = owner.key
    shop.price = price
    shop.reward = reward


@instruction
def buy(
    buyer: Payer, shop: Mut[Shop], customer: InitIfNeeded[Customer], referrer: Mut[Customer] | None, count: u64,
    at_most: u64,
) -> u64:
    """Returns the reward of the referrer."""
    require(condition=count > 0, message="buy something")
    cost = shop.price * count
    require(condition=cost <= at_most, message="the price has changed")
    customer.shop = address_of(shop)
    customer.owner = buyer.key
    given = address_of(referrer) if referrer is not None else None
    if customer.is_new:
        customer.referrer = given
    require(condition=customer.referrer == given, message="pass the referrer of the first purchase")

    reward: u64 = 0
    if referrer is not None:
        # Two customers cannot refer each other: one of them came first.
        require(condition=referrer.shop == address_of(shop) and not referrer.is_new,
                message="not a customer of this shop")
        reward = mul_div(a=cost, b=u64(shop.reward), divisor=10_000)
        referrer.earned += reward
    shop.owed += reward
    shop.income += cost - reward
    customer.bought += count
    transfer_lamports(source=buyer, target=shop, amount=cost)
    emit(Bought(customer=buyer.key, count=count, referrer=given, reward=reward))
    return reward


@instruction
def take_reward(owner: Mut[Signer], shop: Mut[Shop], customer: Mut[Customer]) -> u64:
    require(condition=customer.owner == owner.key and customer.shop == address_of(shop), message="not your account")
    amount, customer.earned = customer.earned, 0
    require(condition=amount > 0, message="no reward yet")
    shop.owed -= amount
    transfer_lamports(source=shop, target=owner, amount=amount)
    return amount


@instruction
def collect(owner: Mut[Signer], shop: Mut[Shop]) -> u64:
    require(condition=shop.owner == owner.key, message="not your shop")
    amount, shop.income = shop.income, 0
    transfer_lamports(source=shop, target=owner, amount=amount)
    return amount
