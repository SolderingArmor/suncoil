"""The ready-made classes: addresses, keypairs, transactions, codec, units."""

from __future__ import annotations

import copy
import hashlib
import json
from enum import Enum
from pathlib import Path
from typing import Any

import pytest

from suncoil import base58
from suncoil.addresses import SYSTEM_PROGRAM, TOKEN_PROGRAM
from suncoil.client import (
    AccountMeta, Address, Instruction, Keypair, LocalChain, LookupTable, PublicKey, Record, Signature, Transaction,
    TransactionFailed, compute_unit_limit, compute_unit_price, create_account, keccak256, memo, sol,
    to_sol, token_address, transfer,
)
from suncoil.client.codec import Codec

ALICE, BOB = Keypair(b"a" * 32), Keypair(b"b" * 32)


# ---- Address ----


def test_address_text() -> None:
    text = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
    address = Address(text)
    assert (str(address), len(address)) == (text, 32)
    assert repr(address) == f'Address("{text}")'
    assert PublicKey is Address
    assert str(SYSTEM_PROGRAM) == "1" * 32
    assert {address: 1}[Address(bytes(address))] == 1


@pytest.mark.parametrize(
    argnames="bad",
    argvalues=["", "0OIl", "1" * 31, "1" * 33, "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyT", "z" * 44, "é",
               bytes(31)])
def test_bad_addresses(bad: str | bytes) -> None:
    with pytest.raises(ValueError):
        Address(bad)


def test_derived_addresses() -> None:
    from solders.pubkey import Pubkey

    address, bump = Address.derive_with_bump(TOKEN_PROGRAM, "vault", ALICE.address)
    expected = Pubkey.find_program_address(seeds=[b"vault", bytes(ALICE.address)],
                                           program_id=Pubkey(bytes(TOKEN_PROGRAM)))
    assert (bytes(address), bump) == (bytes(expected[0]), expected[1])
    assert not address.is_on_curve and ALICE.address.is_on_curve
    with pytest.raises(expected_exception=ValueError, match="at most 32 bytes"):
        Address.derive(TOKEN_PROGRAM, "x" * 33)
    with pytest.raises(expected_exception=ValueError, match="at most 15 seeds"):
        Address.derive(TOKEN_PROGRAM, *["x"] * 16)


def test_base58() -> None:
    for data in (b"", b"\0", b"\0\0\x01", bytes(range(64)), b"\xff" * 40):
        assert base58.decode(base58.encode(data)) == data


# ---- Keypair and Signature ----


def test_keypair_file(tmp_path: Path) -> None:
    path = tmp_path / "keys" / "alice.json"
    ALICE.save(path)
    assert path.stat().st_mode & 0o777 == 0o600, "only the owner can read it"
    assert json.loads(path.read_text()) == list(ALICE.secret)
    assert Keypair.load(path) == ALICE
    with pytest.raises(FileExistsError):
        BOB.save(path)
    assert Keypair.load(path) == ALICE


def test_keypair_forms() -> None:
    assert Keypair.from_base58(base58.encode(ALICE.secret)) == ALICE
    assert ALICE.public_key == ALICE.address
    assert Keypair() != Keypair()
    secret = base58.encode(ALICE.secret)
    assert secret not in repr(ALICE) and secret not in str(ALICE)
    with pytest.raises(expected_exception=ValueError, match="32 or 64 bytes"):
        Keypair(b"short")
    mixed = ALICE.secret[:32] + bytes(BOB.address)
    with pytest.raises(ValueError):
        Keypair(mixed)


def test_signature() -> None:
    signature = ALICE.sign(b"hello")
    assert signature.verify(address=ALICE.address, message=b"hello")
    assert not signature.verify(address=ALICE.address, message=b"hallo")
    assert not signature.verify(address=BOB.address, message=b"hello")
    assert Signature(str(signature)) == signature
    with pytest.raises(expected_exception=ValueError, match="64 bytes"):
        Signature(b"x")


# ---- Transaction ----


def test_several_signers(chain: LocalChain) -> None:
    alice, bob = chain.wallet(), chain.wallet()
    payment = transfer(source=bob, target=ALICE, lamports=sol(1))
    transaction = Transaction(instructions=[payment], fee_payer=alice, blockhash=chain.latest_blockhash())
    assert transaction.signers == [alice.address, bob.address]
    transaction.sign(alice)
    assert transaction.missing_signers == [bob.address]
    with pytest.raises(expected_exception=ValueError, match=f"signatures missing: {bob.address}"):
        bytes(transaction)
    with pytest.raises(expected_exception=ValueError, match="not a signer"):
        transaction.sign(ALICE)
    with pytest.raises(expected_exception=ValueError, match="not a valid signature"):
        transaction.add_signature(address=bob.address, signature=bob.sign(b"something else"))
    transaction.add_signature(address=bob.address,
                              signature=bob.sign(transaction.message_bytes))  # e.g. by a hardware wallet
    receipt = chain.send_transaction(transaction)
    assert receipt.signature == transaction.signature
    assert chain.balance(ALICE) == sol(1)


def test_transaction_size(chain: LocalChain) -> None:
    payer = chain.wallet()
    accounts = [AccountMeta(Keypair().address) for _ in range(40)]
    large = Instruction(program=SYSTEM_PROGRAM, accounts=accounts, data=b"")
    with pytest.raises(expected_exception=ValueError, match="at most 1232"):
        bytes(Transaction(instructions=[large], fee_payer=payer, blockhash=chain.latest_blockhash()).sign(payer))
    table = LookupTable(address=Keypair().address, addresses=[a.address for a in accounts])
    small = Transaction(instructions=[large], fee_payer=payer, blockhash=chain.latest_blockhash(),
                        lookup_tables=[table]).sign(payer)
    assert len(bytes(small)) < 400


def test_ready_made_instructions(chain: LocalChain) -> None:
    alice, account = chain.wallet(), Keypair()
    receipt = chain.send(
        compute_unit_limit(50_000), compute_unit_price(1_000_000), memo("hello", alice),
        create_account(payer=alice, account=account, lamports=chain.minimum_balance(10), size=10, owner=TOKEN_PROGRAM),
        signers=[alice, account])
    assert any("hello" in line for line in receipt.logs)
    assert receipt.units <= 50_000
    created = chain.account(account)
    assert created is not None and (len(created.data), created.owner) == (10, TOKEN_PROGRAM)


# ---- chain ----


def test_simulate_changes_nothing(chain: LocalChain) -> None:
    alice = chain.wallet()
    receipt = chain.simulate(transfer(source=alice, target=BOB, lamports=sol(1)), signers=[alice])
    assert receipt.units > 0 and chain.balance(BOB) == 0
    assert chain.balance(alice) == sol(100)


def test_same_transaction_twice(chain: LocalChain) -> None:
    alice = chain.wallet()
    chain.transfer(source=alice, target=BOB, lamports=1_000_000)
    chain.transfer(source=alice, target=BOB, lamports=1_000_000)
    assert chain.balance(BOB) == 2_000_000


def test_tokens(chain: LocalChain) -> None:
    alice = chain.wallet()
    mint = chain.create_mint(authority=alice, decimals=2)
    account = chain.mint_tokens(mint=mint, owner=alice, authority=alice, amount=500)
    assert account == token_address(owner=alice, mint=mint)
    chain.transfer_tokens(mint=mint, source=alice, target=BOB, amount=200)
    assert (chain.token_balance(mint=mint, owner=alice), chain.token_balance(mint=mint, owner=BOB)) == (300, 200)
    assert (chain.mint(mint).supply, chain.mint(mint).decimals) == (500, 2)
    assert chain.token_balance(mint=mint, owner=Keypair()) == 0
    with pytest.raises(TransactionFailed):
        chain.transfer_tokens(mint=mint, source=alice, target=BOB, amount=301)


def test_units() -> None:
    assert (sol(1), sol(1.5), sol("0.000000001"), sol(0.1)) == (10**9, 1_500_000_000, 1, 100_000_000)
    assert str(to_sol(1_500_000_000)) == "1.5"
    with pytest.raises(expected_exception=ValueError, match="not a whole number of lamports"):
        sol("0.0000000001")


# ---- codec: any Anchor IDL, not only Suncoil's ----

TYPES: list[dict[str, Any]] = [
    {"name": "Side", "type": {"kind": "enum", "variants": [{"name": "Bid"}, {"name": "Ask"}]}},
    {"name": "Order", "type": {"kind": "enum", "variants": [
        {"name": "Market"}, {"name": "Limit", "fields": [{"name": "price", "type": "u64"}]},
        {"name": "Pair", "fields": ["u8", "bool"]}]}},
    {"name": "Trade", "type": {"kind": "struct", "fields": [
        {"name": "side", "type": {"defined": {"name": "Side"}}}, {"name": "orders", "type": {"vec": {"defined": "Order"}}},
        {"name": "owner", "type": "publicKey"}, {"name": "note", "type": {"option": "string"}},
        {"name": "hash", "type": {"array": ["u8", 4]}}, {"name": "delta", "type": "i16"}]}},
]


def test_codec() -> None:
    codec = Codec(TYPES)
    side = codec.enums["Side"]
    trade = {"side": "Ask", "orders": ["Market", {"Limit": {"price": 5}}, {"Pair": {0: 7, 1: True}}],
             "owner": ALICE, "note": None, "hash": b"abcd", "delta": -2}
    data = codec.encode(t={"defined": {"name": "Trade"}}, value=trade)
    assert data == (b"\x01" + b"\x03\0\0\0" + b"\0" + b"\x01\x05" + bytes(7) + b"\x02\x07\x01" + ALICE.address
                    + b"\0" + b"abcd" + b"\xfe\xff")
    decoded, end = codec.decode(t={"defined": {"name": "Trade"}}, data=data)
    assert end == len(data)
    assert isinstance(decoded, Record) and isinstance(decoded.side, Enum)
    assert decoded.side == side(1)
    assert decoded.orders == [{"Market": {}}, {"Limit": {"price": 5}}, {"Pair": {"0": 7, "1": True}}]
    assert (decoded.owner, decoded.note, decoded.hash, decoded.delta) == (ALICE.address, None, b"abcd", -2)


@pytest.mark.parametrize(argnames=("t", "value", "error", "text"), argvalues=[
    ("u8", 256, ValueError, "x: 256 does not fit in u8"),
    ("u8", True, TypeError, "x must be a number"),
    ("bool", 1, TypeError, "x must be True or False"),
    ("string", b"a", TypeError, "x must be text"),
    ({"array": ["u8", 2]}, b"abc", ValueError, "exactly 2 items, not 3"),
    ({"vec": "u8"}, [1, 300], ValueError, r"x\[1\]: 300 does not fit"),
    ({"defined": "Side"}, "Buy", ValueError, "no variant 'Buy'; there are: Bid, Ask"),
    ({"defined": "Trade"}, {"side": "Bid"}, ValueError, "missing field orders"),
])
def test_codec_errors(t: Any, value: object, error: type[Exception], text: str) -> None:
    with pytest.raises(expected_exception=error, match=text):
        Codec(TYPES).encode(t=t, value=value, what="x")


def test_record() -> None:
    record = Record(balance=5)
    assert (record.balance, record["balance"]) == (5, 5)
    with pytest.raises(expected_exception=AttributeError, match="no field `owner`; there are: balance"):
        record.owner


def test_fields_hide_the_methods_of_records() -> None:
    record = Record(items=[1], get=2, copy=3)
    assert (record.items, record.get, record.copy) == ([1], 2, 3)
    assert repr(record) == "Record(items=[1], get=2, copy=3)"
    assert copy.deepcopy(record) == copy.copy(record) == {"items": [1], "get": 2, "copy": 3}
    assert Record(a=1).get("b", 5) == 5


def test_instructions_sign_with_their_keypairs() -> None:
    chain = LocalChain()
    alice, bob = chain.wallet(sol(5)), chain.wallet(sol(5))
    first, second = (transfer(source=alice, target=bob, lamports=sol(1)),
                     transfer(source=bob, target=alice, lamports=sol(2)))
    chain.send(first, second)
    assert chain.balance(bob) == sol(4)
    assert first.keypairs == [alice]  # bob only receives
    assert "keypairs" not in repr(first)
    assert first == transfer(source=alice.address, target=bob.address, lamports=sol(1))


def test_keccak256() -> None:
    """Published examples, and one longer than a block of 136 bytes."""
    assert keccak256().hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    assert keccak256(b"abc").hex() == "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45"
    assert keccak256(b"a", b"bc") == keccak256(b"abc")
    assert keccak256(b"abc") != hashlib.sha3_256(b"abc").digest()
    lengths = {keccak256(bytes(length)) for length in (0, 1, 134, 135, 136, 137, 271, 272, 273)}
    assert len(lengths) == 9


def test_read_struct(chain: LocalChain, tmp_path: Path) -> None:
    """A struct in an account that has no class."""
    path = tmp_path / "notes.py"
    path.write_text(data=NOTES, encoding="utf-8")
    notes, writer = chain.load(path), chain.wallet()
    place = Address.derive(notes.address, "notes")
    with pytest.raises(expected_exception=LookupError, match="there is no account at"):
        notes.read_struct(address=place, name="Note")
    notes.save(writer=writer, notes=place, text="hello")
    assert notes.read_struct(address=place, name="Note", offset=8) == {"number": 5, "text": "hello"}
    with pytest.raises(expected_exception=LookupError, match="has no struct `Nota`.*Note"):
        notes.read_struct(address=place, name="Nota")


NOTES = """
from typing import Annotated
from suncoil import AnyAccount, Max, Mut, Payer, create_account, instruction, struct, u64, write

@struct
class Note:
    number: u64
    text: Annotated[str, Max(20)]

@instruction
def save(writer: Payer, notes: Mut[AnyAccount], text: Annotated[str, Max(20)]) -> None:
    create_account(writer, notes, 40, seeds=("notes",))
    write(notes, 8, Note(5, text))
"""
