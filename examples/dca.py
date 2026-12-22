"""Buys a token bit by bit, for example every day, so that a single bad price
does not matter much (dollar-cost averaging). The money waits in a safe. When
the next purchase is due, anybody can start it and gets a small fee. The
program trades on swap.py, a program of its own."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, At, Init, Mint, Mut, Payer, Program, Seed, Signer, TokenAccount, account,
    close_account, close_token_account, create_token_account, discriminator, i64, instruction, invoke, mul_div_up, now,
    require, returned_value, transfer_lamports, transfer_tokens, u64,
)
from suncoil.addresses import TOKEN_2022_PROGRAM

EXCHANGE: Address = Address("4xAmuWLGqSBjFrQDkvRR1XXVJGvPpqgYHv1tvyVcNdhi")  # the address of your swap.py
ONE: u64 = 1_000_000_000  # prices have nine decimals


@account
class Plan:
    owner: Address
    number: u64
    pool: Address
    safe: Address
    bought_to: Address  # a token account of the owner
    amount: u64  # for each purchase
    highest_price: u64  # money for one token, times ONE
    period: i64
    next_at: i64
    fee: u64  # lamports, for whoever starts a purchase

    def seeds(self) -> tuple[Seed, ...]:
        return ("plan", self.owner, self.number)


@instruction
def create(
    owner: Payer, plan: Init[Plan], pool: AnyAccount, money: Mint, safe: Mut[AnyAccount], source: Mut[TokenAccount],
    bought_to: TokenAccount, number: u64, amount: u64, purchases: u64, highest_price: u64, period: i64, fee: u64,
) -> None:
    """``highest_price`` protects the owner: whoever starts a purchase could
    move the price of the pool just before."""
    require(amount > 0 and purchases > 0 and highest_price > 0, "amount, purchases and price must be more than 0")
    require(period >= 60, "at least a minute between two purchases")
    require(bought_to.owner == owner.key, "not your token account")
    create_token_account(owner, safe, plan, money)
    plan.owner = owner.key
    plan.number = number
    plan.pool = pool.key
    plan.safe = safe.key
    plan.bought_to = bought_to.key
    plan.amount = amount
    plan.highest_price = highest_price
    plan.period = period
    plan.next_at = now()
    plan.fee = fee
    transfer_tokens(source, safe, owner, amount * purchases)
    transfer_lamports(owner, plan, fee * purchases)


@instruction
def buy(
    keeper: Mut[Signer], plan: Mut[Plan], safe: Mut[TokenAccount], bought_to: Mut[TokenAccount], pool: AnyAccount,
    vault_in: Mut[TokenAccount], vault_out: Mut[TokenAccount], token_program: Program, token_2022_program: Annotated[Program, At(TOKEN_2022_PROGRAM)],
    exchange: Annotated[Program, At(EXCHANGE)],
) -> u64:
    require(pool.key == plan.pool, "wrong pool")
    require(safe.key == plan.safe and bought_to.key == plan.bought_to, "wrong token accounts")
    require(now() >= plan.next_at, "not due yet")
    # From now on: after a break, missed purchases do not all happen at once.
    plan.next_at = now() + plan.period
    amount = min(plan.amount, safe.amount)
    require(amount > 0, "nothing is left")
    at_least = mul_div_up(amount, ONE, plan.highest_price)
    invoke(
        exchange,
        accounts=[plan, pool, vault_in, vault_out, safe, bought_to, token_program, token_2022_program],
        data=(discriminator("global:swap"), amount, at_least), authority=plan,
    )
    transfer_lamports(plan, keeper, plan.fee)
    return returned_value(exchange, u64)


@instruction
def change_price(owner: Signer, plan: Mut[Plan], highest_price: u64) -> None:
    require(plan.owner == owner.key, "not your plan")
    require(highest_price > 0, "the price must be more than 0")
    plan.highest_price = highest_price


@instruction
def cancel(owner: Mut[Signer], plan: Mut[Plan], safe: Mut[TokenAccount], target: Mut[TokenAccount]) -> None:
    """Returns the money and the fees that are left."""
    require(plan.owner == owner.key and safe.key == plan.safe, "not your plan")
    transfer_tokens(safe, target, plan, safe.amount)
    close_token_account(safe, owner, plan)
    close_account(plan, owner)
