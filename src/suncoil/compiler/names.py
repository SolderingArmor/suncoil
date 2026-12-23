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
    "transfer_lamports": Action(("source", "target", "amount"), ("seeds",)),
    "close_account": Action(("account", "target")),
    "transfer_tokens": Action(("source", "target", "authority", "amount"), ("mint", "seeds")),
    "mint_tokens": Action(("mint", "target", "authority", "amount"), ("seeds",)),
    "burn_tokens": Action(("source", "mint", "authority", "amount"), ("seeds",)),
    "close_token_account": Action(("account", "target", "authority"), ("seeds",)),
    "create_token_account": Action(("payer", "account", "owner", "mint")),
    "create_mint": Action(("payer", "mint", "authority", "decimals"),
                          ("freeze_authority", "name", "symbol", "uri", "seeds")),
    "freeze_tokens": Action(("account", "mint", "authority"), ("seeds",)),
    "thaw_tokens": Action(("account", "mint", "authority"), ("seeds",)),
    "approve_tokens": Action(("source", "delegate", "authority", "amount"), ("seeds",)),
    "revoke_tokens": Action(("source", "authority"), ("seeds",)),
    "set_mint_authority": Action(("mint", "authority", "new_authority"), ("seeds",)),
    "set_freeze_authority": Action(("mint", "authority", "new_authority"), ("seeds",)),
    "invoke": Action(("program", "accounts", "data"), ("authority", "seeds")),
    "write": Action(("account", "offset", "value")),
    "create_account": Action(("payer", "account", "size"), ("seeds",)),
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
