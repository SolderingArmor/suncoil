"""The names programs can import, and the parameters of library calls."""

from __future__ import annotations

from dataclasses import dataclass

from .. import addresses
from ..address import Address
from .types import INT_TYPES

DECORATORS = frozenset({"account", "event", "struct", "instruction", "rust"})

ACCOUNT_TYPES = frozenset({
    "Signer", "Payer", "Wallet", "TokenAccount", "Mint", "Program", "Transaction", "AnyAccount", "Mut", "Init", "InitIfNeeded",
})


@dataclass(frozen=True)
class Action:
    """A library call used as a statement."""

    params: tuple[str, ...]
    optional: tuple[str, ...] = ()

    @property
    def names(self) -> tuple[str, ...]:
        return (*self.params, *self.optional)


ACTIONS: dict[str, Action] = {
    "transfer_lamports": Action(params=("source", "target", "amount"), optional=("seeds",)),
    "close_account": Action(("account", "target")),
    "transfer_tokens": Action(params=("source", "target", "authority", "amount"), optional=("mint", "seeds")),
    "mint_tokens": Action(params=("mint", "target", "authority", "amount"), optional=("seeds",)),
    "burn_tokens": Action(params=("source", "mint", "authority", "amount"), optional=("seeds",)),
    "close_token_account": Action(params=("account", "target", "authority"), optional=("seeds",)),
    "create_token_account": Action(("payer", "account", "owner", "mint")),
    "create_mint": Action(params=("payer", "mint", "authority", "decimals"),
                          optional=("freeze_authority", "name", "symbol", "uri", "seeds")),
    "freeze_tokens": Action(params=("account", "mint", "authority"), optional=("seeds",)),
    "thaw_tokens": Action(params=("account", "mint", "authority"), optional=("seeds",)),
    "approve_tokens": Action(params=("source", "delegate", "authority", "amount"), optional=("seeds",)),
    "revoke_tokens": Action(params=("source", "authority"), optional=("seeds",)),
    "set_mint_authority": Action(params=("mint", "authority", "new_authority"), optional=("seeds",)),
    "set_freeze_authority": Action(params=("mint", "authority", "new_authority"), optional=("seeds",)),
    "invoke": Action(params=("program", "accounts", "data"), optional=("authority", "seeds")),
    "write": Action(("account", "offset", "value")),
    "create_account": Action(params=("payer", "account", "size"), optional=("seeds",)),
    "resize": Action(("account", "size")),
}

# Library functions that give a value.
ACCOUNT_INFO = frozenset({"lamports_of", "data_size", "owner_of", "is_signer", "is_writable"})
HASHES = frozenset({"sha256", "keccak256"})
WRAPPING = frozenset({"wrapping_add", "wrapping_sub", "wrapping_mul"})
FULL_WIDTH = frozenset({"mul_div", "mul_div_up"})
RUNTIME_VALUES = frozenset({"now", "current_slot", "current_epoch", "minimum_balance", "program_id"})
FUNCTIONS = frozenset({
    *ACTIONS, *ACCOUNT_INFO, *HASHES, *WRAPPING, *FULL_WIDTH, *RUNTIME_VALUES,
    "require", "emit", "address_of", "read", "returned_value", "find_address", "discriminator", "raw", "readonly",
})

SUNCOIL_NAMES = frozenset({
    *INT_TYPES, *DECORATORS, *ACCOUNT_TYPES, *FUNCTIONS, "Address", "Seed", "Max", "Exactly", "At",
})

ADDRESSES: dict[str, bytes] = {name: value for name, value in vars(addresses).items() if isinstance(value, Address)}
"""The constants of ``suncoil.addresses``."""

STANDARD_NAMES: dict[str, frozenset[str]] = {
    "suncoil": SUNCOIL_NAMES,
    "suncoil.addresses": frozenset(ADDRESSES),
    "typing": frozenset({"Annotated", "Callable", "ClassVar", "Generator", "Iterator", "Self"}),
    "collections.abc": frozenset({"Callable", "Generator", "Iterator"}),
    "contextlib": frozenset({"contextmanager"}),
    "enum": frozenset({"Enum", "auto"}),
    "math": frozenset({"isqrt"}),
    "copy": frozenset({"deepcopy"}),
}
