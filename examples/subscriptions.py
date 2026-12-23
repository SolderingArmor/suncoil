"""Subscriptions: somebody allows a merchant to take a fixed amount from their
tokens once a month, and can stop it at any time. The tokens stay in their own
account until they are due."""

from typing import Annotated

from suncoil import (
    Address, Init, Max, Mut, Payer, Seed, Signer, TokenAccount, Wallet, account, address_of, approve_tokens,
    close_account, emit, event, find_address, i64, instruction, now, require, transfer_tokens, u64,
)


@account
class Plan:
    merchant: Address
    name: Annotated[str, Max(32)]
    mint: Address
    paid_to: Address  # a token account of the merchant
    price: u64
    period: i64  # seconds
    is_open: bool

    def seeds(self) -> tuple[Seed, ...]:
        return ("plan", self.merchant, self.name)


@account
class Subscription:
    plan: Address
    customer: Address
    tokens: Address  # the token account that pays
    next_payment: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("subscription", self.plan, self.customer)


@event
class Paid:
    plan: Address
    customer: Address
    amount: u64
    paid_until: i64


@instruction
def create_plan(
    merchant: Payer, plan: Init[Plan], paid_to: TokenAccount, name: Annotated[str, Max(32)], price: u64, period: i64,
) -> None:
    """The price never changes: customers agreed to this one."""
    require(price > 0 and period >= 3600, "a price, and at least an hour")
    require(paid_to.owner == merchant.key, "not your token account")
    plan.merchant = merchant.key
    plan.name = name
    plan.mint = paid_to.mint
    plan.paid_to = paid_to.key
    plan.price = price
    plan.period = period
    plan.is_open = True


@instruction
def close_plan(merchant: Signer, plan: Mut[Plan]) -> None:
    """No new customers, and no more payments."""
    require(plan.merchant == merchant.key, "only the merchant")
    plan.is_open = False


@instruction
def subscribe(customer: Payer, plan: Plan, subscription: Init[Subscription], tokens: Mut[TokenAccount]) -> None:
    """The first payment is due at once: call ``collect`` in the same
    transaction. Then the customer allows more payments with ``allow``."""
    require(plan.is_open, "this plan is closed")
    require(tokens.owner == customer.key and tokens.mint == plan.mint, "wrong token account")
    subscription.plan = address_of(plan)
    subscription.customer = customer.key
    subscription.tokens = tokens.key
    subscription.next_payment = now()


@instruction
def allow(customer: Signer, tokens: Mut[TokenAccount], puller: Wallet, amount: u64) -> None:
    """A token account can only have one delegate. So all subscriptions of a
    customer use the same one, a PDA of this program, and ``amount`` is the
    limit for all of them together."""
    require(tokens.owner == customer.key, "not your tokens")
    # `collect` signs with the seeds of the customer, so check them here too.
    require(puller.key == puller_of(customer.key), "wrong puller")
    approve_tokens(source=tokens, delegate=puller, authority=customer, amount=amount)


def puller_of(customer: Address) -> Address:
    return find_address("puller", customer)


@instruction
def collect(
    plan: Plan, subscription: Mut[Subscription], tokens: Mut[TokenAccount], paid_to: Mut[TokenAccount], puller: Wallet,
) -> None:
    """Anybody can send this once a payment is due."""
    require(subscription.plan == address_of(plan), "subscription to another plan")
    require(tokens.key == subscription.tokens and paid_to.key == plan.paid_to, "wrong token accounts")
    require(plan.is_open, "this plan is closed")
    require(now() >= subscription.next_payment, "not due yet")
    # From now on, not from the due date: nobody pays for months without service.
    subscription.next_payment = now() + plan.period
    emit(Paid(plan=address_of(plan), customer=subscription.customer, amount=plan.price,
              paid_until=subscription.next_payment))
    transfer_tokens(source=tokens, target=paid_to, authority=puller, amount=plan.price,
                    seeds=("puller", subscription.customer))


@instruction
def cancel(customer: Mut[Signer], subscription: Mut[Subscription]) -> None:
    require(subscription.customer == customer.key, "not your subscription")
    close_account(account=subscription, target=customer)
