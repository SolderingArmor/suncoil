"""Names for addresses, like ``anna`` for a wallet. A name is rented by the
year. Its owner can point it to an address, add records such as a website,
and give it away. After it ends, the owner has some time before others can
take it."""

from typing import Annotated

from suncoil import (
    Address, Init, InitIfNeeded, Max, Mut, Payer, Seed, Signer, account, address_of, emit, event, i64, instruction, now,
    require, struct, transfer_lamports, u64,
)

YEAR: i64 = 365 * 24 * 60 * 60
GRACE: i64 = 30 * 24 * 60 * 60  # only the last owner can renew
LETTERS: Annotated[bytes, Max(40)] = b"abcdefghijklmnopqrstuvwxyz0123456789-"

Text = Annotated[str, Max(32)]


@struct
class Record:
    key: Annotated[str, Max(16)]
    value: Annotated[str, Max(64)]


@account
class Registry:
    admin: Address
    price: u64  # lamports for a year of a long name

    def seeds(self) -> tuple[Seed, ...]:
        return ("registry", self.admin)

    def price_of(self, name: Text, years: u64) -> u64:
        """Short names are rare, and cost more."""
        match len(name.encode()):
            case 1 | 2 | 3:
                factor: u64 = 20
            case 4:
                factor = 5
            case _:
                factor = 1
        return self.price * factor * years


@account
class Name:
    registry: Address
    text: Text
    owner: Address
    ends_at: i64
    target: Address | None
    records: Annotated[list[Record], Max(8)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("name", self.registry, self.text)

    def check_owner(self, owner: Signer) -> None:
        require(condition=self.owner == owner.key, message="not your name")
        require(condition=now() < self.ends_at, message="this name has ended")


@event
class Registered:
    name: Text
    owner: Address
    ends_at: i64


@instruction
def create_registry(admin: Payer, registry: Init[Registry], price: u64) -> None:
    registry.admin = admin.key
    registry.price = price


@instruction
def set_price(admin: Signer, registry: Mut[Registry], price: u64) -> None:
    require(condition=registry.admin == admin.key, message="only the admin")
    registry.price = price


@instruction
def register(
    buyer: Payer, registry: Mut[Registry], name: InitIfNeeded[Name], text: Text, years: u64, at_most: u64,
) -> None:
    """Takes a name that is free, or whose owner did not renew it. ``at_most``
    protects the buyer if the price changes just now."""
    require(condition=text != "" and all(letter in LETTERS for letter in text.encode()), message="use a-z, 0-9 and -")
    require(condition=not text.startswith("-") and not text.endswith("-"), message="a name cannot start or end with -")
    require(condition=name.ends_at == 0 or now() >= name.ends_at + GRACE, message="this name is taken")
    require(condition=1 <= years <= 10, message="between 1 and 10 years")
    price = registry.price_of(name=text, years=years)
    require(condition=price <= at_most, message="the price has changed")

    name.registry = address_of(registry)
    name.text = text
    name.owner = buyer.key
    name.ends_at = now() + YEAR * i64(years)
    # Nothing of the last owner may stay: people would send money there.
    name.target = None
    name.records = []
    emit(Registered(name=text, owner=buyer.key, ends_at=name.ends_at))
    transfer_lamports(source=buyer, target=registry, amount=price)


@instruction
def renew(payer: Mut[Signer], registry: Mut[Registry], name: Mut[Name], years: u64, at_most: u64) -> None:
    """Anybody may pay for it. The new years start when the old ones end."""
    require(condition=name.registry == address_of(registry), message="name of another registry")
    require(condition=now() < name.ends_at + GRACE, message="too late, register it again")
    ends_at = name.ends_at + YEAR * i64(years)
    require(condition=years > 0 and ends_at <= now() + 10 * YEAR, message="at most 10 years ahead")
    price = registry.price_of(name=name.text, years=years)
    require(condition=price <= at_most, message="the price has changed")
    name.ends_at = ends_at
    transfer_lamports(source=payer, target=registry, amount=price)


@instruction
def set_target(owner: Signer, name: Mut[Name], target: Address | None) -> None:
    name.check_owner(owner)
    name.target = target


@instruction
def set_record(owner: Signer, name: Mut[Name], key: Annotated[str, Max(16)], value: Annotated[str, Max(64)]) -> None:
    """Adds or replaces a record. An empty value removes it."""
    name.check_owner(owner)
    require(condition=key != "", message="a record needs a key")
    name.records = [record for record in name.records if record.key != key]
    if value != "":
        name.records.append(Record(key=key, value=value))


@instruction
def give(owner: Signer, name: Mut[Name], new_owner: Address) -> None:
    name.check_owner(owner)
    name.owner = new_owner
    name.target = None
    name.records.clear()


@instruction
def resolve(name: Name) -> Address:
    """Where to send money. Other programs can call this."""
    require(condition=now() < name.ends_at, message="this name has ended")
    return name.owner if name.target is None else name.target


@instruction
def collect(admin: Mut[Signer], registry: Mut[Registry], amount: u64) -> None:
    require(condition=registry.admin == admin.key, message="only the admin")
    transfer_lamports(source=registry, target=admin, amount=amount)
