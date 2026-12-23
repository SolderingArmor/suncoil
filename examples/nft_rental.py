"""Rent out an NFT, for example a sword in a game. The NFT stays in a safe,
so it cannot get lost, and always comes back. Games ask this program who may
use it: `user_of` returns the renter while the time runs, else the owner."""

from suncoil import (
    Address, AnyAccount, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of, close_account,
    close_token_account, create_token_account, i64, instruction, now, require, transfer_lamports, transfer_tokens, u64,
)

HOUR: i64 = 60 * 60


@account
class Rental:
    owner: Address
    nft: Address
    safe: Address
    price: u64  # for an hour
    max_hours: u64
    is_offered: bool
    renter: Address | None
    paid: u64  # for the last rental; the owner gets it when it is over
    hours: u64
    ends_at: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("rental", self.nft)

    @property
    def is_rented(self) -> bool:
        return self.renter is not None and now() < self.ends_at


@instruction
def offer(
    owner: Payer, rental: Init[Rental], nft: Mint, source: Mut[TokenAccount], safe: Mut[AnyAccount], price: u64,
    max_hours: u64,
) -> None:
    require(condition=nft.supply == 1 and nft.decimals == 0, message="not an NFT")
    require(condition=1 <= max_hours <= 24 * 365, message="from an hour to a year")
    rental.owner = owner.key
    rental.nft = nft.key
    rental.safe = safe.key
    rental.price = price
    rental.max_hours = max_hours
    rental.is_offered = True
    create_token_account(payer=owner, account=safe, owner=rental, mint=nft)
    transfer_tokens(source=source, target=safe, authority=owner, amount=1)


@instruction
def rent(
    renter: Mut[Signer], rental: Mut[Rental], owner: Mut[AnyAccount], hours: u64, price: u64,
) -> i64:
    """``price`` is what the renter has seen. Returns the end."""
    require(condition=rental.owner == owner.key, message="wrong owner")
    require(condition=rental.is_offered and not rental.is_rented, message="not free now")
    require(condition=rental.price == price, message="the price has changed")
    require(condition=1 <= hours <= rental.max_hours, message="not so long")
    earned = rental.paid  # by the last rental
    rental.renter = renter.key
    rental.paid = price * hours
    rental.hours = hours
    rental.ends_at = now() + i64(hours) * HOUR
    transfer_lamports(source=renter, target=rental, amount=rental.paid)
    transfer_lamports(source=rental, target=owner, amount=earned)
    return rental.ends_at


@instruction
def give_back(renter: Mut[Signer], rental: Mut[Rental], owner: Mut[AnyAccount]) -> u64:
    """Ends it early. The renter gets back the money for the full hours that
    are left; the owner gets the rest."""
    require(condition=rental.owner == owner.key, message="wrong owner")
    require(condition=rental.renter == renter.key and rental.is_rented, message="not your rental")
    hours = u64((rental.ends_at - now()) // HOUR)
    back = rental.paid // rental.hours * hours
    transfer_lamports(source=rental, target=renter, amount=back)
    transfer_lamports(source=rental, target=owner, amount=rental.paid - back)
    rental.renter = None
    rental.paid = 0
    return back


@instruction
def collect(rental: Mut[Rental], owner: Mut[AnyAccount]) -> u64:
    """Pays the owner after a rental. The next `rent` does this, too."""
    require(condition=rental.owner == owner.key, message="wrong owner")
    require(condition=not rental.is_rented, message="it is rented")
    amount = rental.paid
    rental.paid = 0
    transfer_lamports(source=rental, target=owner, amount=amount)
    return amount


@instruction
def user_of(rental: Rental) -> Address:
    if rental.renter is not None and now() < rental.ends_at:
        return rental.renter
    return rental.owner


@instruction
def change(owner: Signer, rental: Mut[Rental], price: u64, is_offered: bool) -> None:
    """A running rental goes on as it was."""
    require(condition=rental.owner == owner.key, message="not yours")
    rental.price = price
    rental.is_offered = is_offered


@instruction
def take_back(
    owner: Mut[Signer], rental: Mut[Rental], nft: Mint, safe: Mut[TokenAccount], target: Mut[TokenAccount],
) -> None:
    """When nobody has rented it."""
    require(condition=rental.owner == owner.key, message="not yours")
    require(condition=rental.nft == nft.key and rental.safe == safe.key, message="another NFT")
    require(condition=not rental.is_rented, message="it is rented")
    transfer_tokens(source=safe, target=target, authority=rental, amount=1)
    close_token_account(account=safe, target=owner, authority=rental)
    close_account(account=rental, target=owner)
