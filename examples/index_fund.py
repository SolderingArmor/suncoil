"""A share of many tokens at once. For each share, the fund holds a fixed
amount of every token in its basket. Whoever brings all of them gets new
shares, and whoever gives shares back gets all of them; so nobody has to know
a price."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of, burn_tokens,
    create_mint, create_token_account, instruction, mint_tokens, mul_div, mul_div_up, require, struct,
    transfer_tokens, u8, u64,
)

SHARE: u64 = 1_000_000  # shares have six decimals
MAX_PARTS: u8 = 8


@struct
class Part:
    safe: Address
    amount: u64  # for one whole share


@account
class Fund:
    manager: Address
    id: u64
    share: Address  # the mint of the shares
    basket: Annotated[dict[Address, Part], Max(MAX_PARTS)]  # by mint
    is_open: bool

    def seeds(self) -> tuple[Seed, ...]:
        return ("fund", self.manager, self.id)


@instruction
def create_fund(manager: Payer, fund: Init[Fund], share: Mut[Signer], id: u64) -> None:
    create_mint(payer=manager, mint=share, authority=address_of(fund), decimals=6)
    fund.manager = manager.key
    fund.id = id
    fund.share = share.key


@instruction
def add_token(manager: Payer, fund: Mut[Fund], mint: Mint, safe: Mut[AnyAccount], amount: u64) -> None:
    require(condition=fund.manager == manager.key, message="only the manager")
    require(condition=not fund.is_open, message="the basket never changes after opening")
    require(condition=mint.key not in fund.basket and mint.key != fund.share, message="this token is in the basket")
    require(condition=amount > 0, message="how much of it?")
    create_token_account(payer=manager, account=safe, owner=fund, mint=mint)
    fund.basket[mint.key] = Part(safe=safe.key, amount=amount)


@instruction
def open_fund(manager: Signer, fund: Mut[Fund]) -> None:
    require(condition=fund.manager == manager.key, message="only the manager")
    require(condition=len(fund.basket) >= 2, message="a basket needs two tokens")
    fund.is_open = True


@instruction
def buy(
    user: Signer, fund: Fund, share: Mut[Mint], shares_to: Mut[TokenAccount], shares: u64,
    accounts: list[Mut[TokenAccount]],
) -> None:
    """``accounts`` are the user's account and the fund's safe, for each
    token of the basket."""
    require(condition=fund.is_open and share.key == fund.share, message="wrong share, or not open yet")
    require(condition=shares > 0, message="buy something")
    require(condition=len(accounts) == 2 * len(fund.basket), message="pass two accounts for each token")
    missing = set(fund.basket)
    for i in range(0, len(accounts), 2):
        source = accounts[i]
        safe = accounts[i + 1]
        missing.remove(safe.mint)  # fails if a token comes twice
        part = fund.basket[safe.mint]
        require(condition=safe.key == part.safe, message="wrong safe")
        # Rounded up: the fund always has enough for all shares.
        transfer_tokens(source=source, target=safe, authority=user,
                        amount=mul_div_up(a=part.amount, b=shares, divisor=SHARE))
    require(condition=not missing, message="a token is missing")
    mint_tokens(mint=share, target=shares_to, authority=fund, amount=shares)


@instruction
def sell(
    user: Signer, fund: Fund, share: Mut[Mint], shares_from: Mut[TokenAccount], shares: u64,
    accounts: list[Mut[TokenAccount]],
) -> None:
    """``accounts`` are the fund's safe and the user's account, for each
    token. Tokens may be left out on purpose, for example if one is frozen;
    the user then loses them."""
    require(condition=share.key == fund.share, message="wrong share")
    require(condition=shares > 0 and len(accounts) % 2 == 0, message="pass two accounts for each token")
    burn_tokens(source=shares_from, mint=share, authority=user, amount=shares)
    paid: Annotated[set[Address], Max(MAX_PARTS)] = set()
    for i in range(0, len(accounts), 2):
        safe = accounts[i]
        target = accounts[i + 1]
        require(condition=safe.mint in fund.basket and safe.mint not in paid,
                message="not in the basket, or there twice")
        paid.add(safe.mint)
        part = fund.basket[safe.mint]
        require(condition=safe.key == part.safe, message="wrong safe")
        transfer_tokens(source=safe, target=target, authority=fund,
                        amount=mul_div(a=part.amount, b=shares, divisor=SHARE))
