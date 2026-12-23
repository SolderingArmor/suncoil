"""Tests for split_jar.py. Run them with ``suncoil test`` or ``pytest``."""

from pathlib import Path

import pytest

from suncoil.client import AccountMeta, Address, Instruction, Keypair, LocalChain, Program, TransactionFailed, sol


@pytest.fixture
def program(chain: LocalChain) -> Program:
    return chain.load(Path(__file__).parents[1] / "split_jar.py")


@pytest.fixture
def creator(chain: LocalChain) -> Keypair:
    return chain.wallet(sol(10))


@pytest.fixture
def partner(chain: LocalChain) -> Keypair:
    return chain.wallet(sol(10))


def open_jar(program: Program, creator: Keypair, partner: Keypair, bps: int = 2_500, id: int = 7) -> Address:
    """Opens a jar and returns its address."""
    program.open(creator=creator, partner=partner, id=id, partner_bps=bps)
    return program.Jar.address(creator=creator, id=id)


def dues(program: Program, jar: Address) -> tuple[int, int]:
    """What the creator and the partner are due."""
    record = program.Jar.at(jar)
    return record.creator_due, record.partner_due


def without_signature(instruction: Instruction, address: Address) -> Instruction:
    """The same call, where `address` is only named and does not sign."""
    accounts: list[AccountMeta] = []
    for meta in instruction.accounts:
        is_signer = meta.signer and meta.address != address
        accounts.append(AccountMeta(address=meta.address, signer=is_signer, writable=meta.writable))
    keypairs = [keypair for keypair in instruction.keypairs if keypair.address != address]
    return Instruction(program=instruction.program, accounts=accounts, data=instruction.data, keypairs=keypairs)


def test_whole_life(chain: LocalChain, program: Program, creator: Keypair, partner: Keypair) -> None:
    tipper = chain.wallet(sol(10))
    jar = open_jar(program=program, creator=creator, partner=partner)
    record = program.Jar.at(jar)
    assert (record.creator, record.partner) == (creator.address, partner.address)
    assert (record.id, record.partner_bps) == (7, 2_500)
    assert dues(program=program, jar=jar) == (0, 0)
    assert jar == Address.derive(program.address, "jar", bytes(creator.address), (7).to_bytes(8, "little"))

    rent = chain.balance(jar)
    creator_before = chain.balance(creator)
    program.tip(tipper=tipper, jar=jar, amount=sol(1) + 3)
    assert chain.balance(tipper) == sol(9) - 3
    assert chain.balance(jar) == rent + sol(1) + 3
    assert dues(program=program, jar=jar) == (sol(1) * 3 // 4 + 3, sol(1) // 4)

    program.withdraw(member=partner, jar=jar)
    assert chain.balance(partner) == sol(10) + sol(1) // 4
    assert dues(program=program, jar=jar) == (sol(1) * 3 // 4 + 3, 0)
    with pytest.raises(TransactionFailed, match="nothing to withdraw"):
        program.withdraw(member=partner, jar=jar)

    program.withdraw(member=creator, jar=jar)
    assert chain.balance(creator) == creator_before + sol(1) * 3 // 4 + 3
    assert chain.balance(jar) == rent
    with pytest.raises(TransactionFailed, match="nothing to withdraw"):
        program.withdraw(member=creator, jar=jar)


@pytest.mark.parametrize(
    ("bps", "amount", "partner_part"),
    [(0, 99, 0), (10_000, 99, 99), (1, 9_999, 0), (1, 10_000, 1), (3_333, 10, 3), (9_999, 1, 0)],
)
def test_rounding(
    chain: LocalChain, program: Program, creator: Keypair, partner: Keypair, bps: int, amount: int, partner_part: int
) -> None:
    jar = open_jar(program=program, creator=creator, partner=partner, bps=bps)
    program.tip(tipper=chain.wallet(), jar=jar, amount=amount)
    assert dues(program=program, jar=jar) == (amount - partner_part, partner_part)


def test_very_large_tip(chain: LocalChain, program: Program, creator: Keypair, partner: Keypair) -> None:
    """More than u64 // 10000, so a plain product would not fit."""
    amount = 10**17
    jar = open_jar(program=program, creator=creator, partner=partner, bps=9_999)
    program.tip(tipper=chain.wallet(2 * amount), jar=jar, amount=amount)
    assert dues(program=program, jar=jar) == (10**13, amount - 10**13)


def test_open_refuses(chain: LocalChain, program: Program, creator: Keypair, partner: Keypair) -> None:
    with pytest.raises(TransactionFailed, match="at most 10000"):
        open_jar(program=program, creator=creator, partner=partner, bps=10_001)
    with pytest.raises(TransactionFailed, match="different"):
        open_jar(program=program, creator=creator, partner=creator)
    jar = open_jar(program=program, creator=creator, partner=partner)
    program.tip(tipper=partner, jar=jar, amount=100)
    with pytest.raises(TransactionFailed, match="already exists"):
        open_jar(program=program, creator=creator, partner=chain.wallet())
    open_jar(program=program, creator=creator, partner=partner, id=2**64 - 1)


def test_sent_lamports_block_nothing(
    chain: LocalChain, program: Program, creator: Keypair, partner: Keypair
) -> None:
    """SOL sent to the address, before or after opening, belongs to nobody."""
    address = program.Jar.address(creator=creator, id=7)
    chain.transfer(source=partner, target=address, lamports=sol(1))
    jar = open_jar(program=program, creator=creator, partner=partner)
    chain.transfer(source=partner, target=jar, lamports=500)
    assert dues(program=program, jar=jar) == (0, 0)
    held = chain.balance(jar)
    program.tip(tipper=partner, jar=jar, amount=1_000)
    program.withdraw(member=creator, jar=jar)
    program.withdraw(member=partner, jar=jar)
    assert chain.balance(jar) == held


def test_tip_refuses(chain: LocalChain, program: Program, creator: Keypair, partner: Keypair) -> None:
    jar = open_jar(program=program, creator=creator, partner=partner)
    with pytest.raises(TransactionFailed, match="more than 0"):
        program.tip(tipper=partner, jar=jar, amount=0)
    with pytest.raises(TransactionFailed):
        program.tip(tipper=partner, jar=jar, amount=sol(11))
    with pytest.raises(TransactionFailed):
        program.tip(tipper=partner, jar=chain.wallet(), amount=1)
    assert dues(program=program, jar=jar) == (0, 0)


def test_strangers_get_nothing(chain: LocalChain, program: Program, creator: Keypair, partner: Keypair) -> None:
    mallory = chain.wallet()
    jar = open_jar(program=program, creator=creator, partner=partner)
    own_jar = open_jar(program=program, creator=mallory, partner=partner)
    program.tip(tipper=mallory, jar=jar, amount=sol(1))
    with pytest.raises(TransactionFailed, match="not a member"):
        program.withdraw(member=mallory, jar=jar)
    with pytest.raises(TransactionFailed, match="nothing to withdraw"):
        program.withdraw(member=mallory, jar=own_jar)


def test_change_split(chain: LocalChain, program: Program, creator: Keypair, partner: Keypair) -> None:
    jar = open_jar(program=program, creator=creator, partner=partner)
    program.tip(tipper=partner, jar=jar, amount=1_000)
    program.change_split(creator=creator, partner=partner, jar=jar, partner_bps=10_000)
    assert dues(program=program, jar=jar) == (750, 250)
    program.tip(tipper=partner, jar=jar, amount=1_000)
    assert dues(program=program, jar=jar) == (750, 1_250)


def test_change_split_needs_both(chain: LocalChain, program: Program, creator: Keypair, partner: Keypair) -> None:
    mallory = chain.wallet()
    jar = open_jar(program=program, creator=creator, partner=partner)
    with pytest.raises(TransactionFailed, match="not the partner"):
        program.change_split(creator=creator, partner=mallory, jar=jar, partner_bps=0)
    with pytest.raises(TransactionFailed, match="not the creator"):
        program.change_split(creator=mallory, partner=partner, jar=jar, partner_bps=0)
    with pytest.raises(TransactionFailed, match="not the creator"):
        program.change_split(creator=partner, partner=creator, jar=jar, partner_bps=0)
    with pytest.raises(TransactionFailed, match="at most 10000"):
        program.change_split(creator=creator, partner=partner, jar=jar, partner_bps=10_001)
    assert program.Jar.at(jar).partner_bps == 2_500


def test_missing_signatures(program: Program, creator: Keypair, partner: Keypair, chain: LocalChain) -> None:
    """The accounts are right, but their owner has not signed."""
    jar = open_jar(program=program, creator=creator, partner=partner)
    program.tip(tipper=partner, jar=jar, amount=1_000)
    split = program.change_split.instruction(creator=creator, partner=partner, jar=jar, partner_bps=0)
    take = program.withdraw.instruction(member=creator, jar=jar)
    for instruction, unsigned in ((split, creator), (split, partner), (take, creator)):
        with pytest.raises(TransactionFailed, match="sign"):
            chain.send(without_signature(instruction=instruction, address=unsigned.address))
