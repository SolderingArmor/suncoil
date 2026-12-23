"""Tokens: addresses, account contents and instructions of SPL Token and
Token-2022."""

from __future__ import annotations

from dataclasses import dataclass

from ..address import Address
from ..addresses import ASSOCIATED_TOKEN_PROGRAM, SYSTEM_PROGRAM, TOKEN_PROGRAM
from .instructions import AccountMeta, Instruction
from .keys import AddressLike, to_address

MINT_SIZE = 82
TOKEN_ACCOUNT_SIZE = 165


@dataclass(frozen=True)
class MintInfo:
    """The content of a mint."""

    supply: int
    decimals: int
    mint_authority: Address | None
    freeze_authority: Address | None

    @classmethod
    def decode(cls, data: bytes) -> MintInfo:
        """Read the data of a mint."""
        if len(data) < MINT_SIZE or len(data) == TOKEN_ACCOUNT_SIZE:
            raise ValueError("this account is not a mint")
        supply = int.from_bytes(bytes=data[36:44], byteorder="little")
        return cls(supply=supply, decimals=data[44], mint_authority=_optional_address(data=data, offset=0),
                   freeze_authority=_optional_address(data=data, offset=46))


@dataclass(frozen=True)
class TokenAccountInfo:
    """The content of a token account."""

    mint: Address
    owner: Address
    amount: int
    delegate: Address | None = None  # who may also move tokens
    delegated_amount: int = 0
    is_frozen: bool = False

    @classmethod
    def decode(cls, data: bytes) -> TokenAccountInfo:
        """Read the data of a token account."""
        if len(data) < TOKEN_ACCOUNT_SIZE:
            raise ValueError("this is not a token account")
        has_delegate = data[72] == 1
        return cls(
            mint=Address(data[:32]),
            owner=Address(data[32:64]),
            amount=int.from_bytes(bytes=data[64:72], byteorder="little"),
            delegate=Address(data[76:108]) if has_delegate else None,
            delegated_amount=int.from_bytes(bytes=data[121:129], byteorder="little"),
            is_frozen=data[108] == 2,
        )


def token_address(owner: AddressLike, mint: AddressLike, token_program: AddressLike = TOKEN_PROGRAM) -> Address:
    """The associated token account: where wallets keep tokens of ``mint``."""
    return Address.derive(ASSOCIATED_TOKEN_PROGRAM, to_address(owner), to_address(token_program), to_address(mint))


def initialize_mint(mint: AddressLike, authority: AddressLike, decimals: int, freeze_authority: AddressLike | None = None,
                    token_program: AddressLike = TOKEN_PROGRAM) -> Instruction:
    """Turn a new account of the token program into a mint."""
    freeze = b"\0" if freeze_authority is None else b"\1" + to_address(freeze_authority)
    data = bytes([20, decimals]) + to_address(authority) + freeze
    return Instruction(program=to_address(token_program), accounts=[_writable(mint)], data=data)


def create_token_account(payer: AddressLike, owner: AddressLike, mint: AddressLike,
                         token_program: AddressLike = TOKEN_PROGRAM) -> Instruction:
    """Create the associated token account of ``owner``, if it is missing."""
    account = token_address(owner=owner, mint=mint, token_program=token_program)
    accounts = [AccountMeta(address=to_address(payer), signer=True, writable=True), _writable(account), *(
        AccountMeta(to_address(a)) for a in (owner, mint, SYSTEM_PROGRAM, token_program))]
    return Instruction(program=ASSOCIATED_TOKEN_PROGRAM, accounts=accounts, data=b"\1").with_keypairs([payer])


def mint_tokens(mint: AddressLike, target: AddressLike, authority: AddressLike, amount: int,
                token_program: AddressLike = TOKEN_PROGRAM) -> Instruction:
    """Create tokens in the token account ``target``."""
    return _call(program=token_program, tag=7, first=mint, second=target, authority=authority, amount=amount)


def transfer_tokens(source: AddressLike, target: AddressLike, authority: AddressLike, amount: int,
                    token_program: AddressLike = TOKEN_PROGRAM) -> Instruction:
    """Move tokens between two token accounts."""
    return _call(program=token_program, tag=3, first=source, second=target, authority=authority, amount=amount)


def set_mint_authority(mint: AddressLike, authority: AddressLike, new_authority: AddressLike | None,
                       token_program: AddressLike = TOKEN_PROGRAM) -> Instruction:
    """Let somebody else create tokens; with None, nobody ever again."""
    new = b"\0" if new_authority is None else b"\1" + to_address(new_authority)
    accounts = [_writable(mint), AccountMeta(address=to_address(authority), signer=True)]
    return Instruction(program=to_address(token_program), accounts=accounts,
                       data=bytes([6, 0]) + new).with_keypairs([authority])


def _call(program: AddressLike, tag: int, first: AddressLike, second: AddressLike, authority: AddressLike,
          amount: int) -> Instruction:
    accounts = [_writable(first), _writable(second), AccountMeta(address=to_address(authority), signer=True)]
    data = bytes([tag]) + amount.to_bytes(length=8, byteorder="little")
    return Instruction(program=to_address(program), accounts=accounts, data=data).with_keypairs([authority])


def _writable(account: AddressLike) -> AccountMeta:
    return AccountMeta(address=to_address(account), writable=True)


def _optional_address(data: bytes, offset: int) -> Address | None:
    is_set = int.from_bytes(bytes=data[offset:offset + 4], byteorder="little")
    return Address(data[offset + 4:offset + 36]) if is_set else None
