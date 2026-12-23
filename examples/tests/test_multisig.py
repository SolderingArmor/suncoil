"""Tests for multisig.py: a wallet that two of three owners control."""

from dataclasses import replace
from pathlib import Path

import pytest

from suncoil.addresses import SYSTEM_PROGRAM
from suncoil.client import AccountMeta, Address, Keypair, LocalChain, Program, TransactionFailed, sol, transfer


@pytest.fixture
def multisig(chain: LocalChain) -> Program:
    return chain.load(Path(__file__).parents[1] / "multisig.py")


def test_two_of_three_send_sol(chain: LocalChain, multisig: Program) -> None:
    owners = [chain.wallet() for _ in range(3)]
    multisig.create_group(creator=owners[0], id=1, owners=owners, threshold=2)
    group = multisig.Group.address(creator=owners[0], id=1)
    wallet = Address.derive(multisig.address, "wallet", group)
    chain.airdrop(address=wallet, lamports=sol(5))

    receiver = Keypair().address
    payment = transfer(source=wallet, target=receiver, lamports=sol(5))
    proposal = multisig.Proposal.address(group=group, number=0)
    multisig.propose(owner=owners[0], group=group, proposal=proposal, program=payment.program,
                     accounts=[meta.address for meta in payment.accounts], data=payment.data)

    # The group's wallet signs inside the program, not in the transaction.
    accounts = [replace(meta, signer=False) for meta in payment.accounts]

    def execute(accounts: list[AccountMeta]) -> None:
        multisig.execute(group=group, wallet=wallet, proposal=proposal, proposer=owners[0].address,
                         program=SYSTEM_PROGRAM, accounts=accounts)

    with pytest.raises(expected_exception=TransactionFailed, match="not enough approvals"):
        execute(accounts)
    with pytest.raises(expected_exception=TransactionFailed, match="already approved"):
        multisig.approve(owner=owners[0], group=group, proposal=proposal)
    with pytest.raises(expected_exception=TransactionFailed, match="not an owner"):
        multisig.approve(owner=chain.wallet(), group=group, proposal=proposal)
    multisig.approve(owner=owners[2], group=group, proposal=proposal)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong account"):
        execute([accounts[0], AccountMeta(address=Keypair().address, writable=True)])
    execute(accounts)
    assert chain.balance(receiver) == sol(5)
    with pytest.raises(TransactionFailed):  # the proposal is closed, so it cannot run twice
        execute(accounts)


def test_group_rules(chain: LocalChain, multisig: Program) -> None:
    alice, bob = chain.wallet(), chain.wallet()
    with pytest.raises(expected_exception=TransactionFailed, match="listed twice"):
        multisig.create_group(creator=alice, id=1, owners=[alice, bob, alice], threshold=2)
    with pytest.raises(expected_exception=TransactionFailed, match="threshold"):
        multisig.create_group(creator=alice, id=1, owners=[alice, bob], threshold=3)


def test_a_proposal_of_another_group(chain: LocalChain, multisig: Program) -> None:
    """Mallory approves alone in a group of their own, about money of others."""
    alice, mallory = chain.wallet(), chain.wallet()
    multisig.create_group(creator=alice, id=1, owners=[alice], threshold=1)
    multisig.create_group(creator=mallory, id=1, owners=[mallory], threshold=1)
    group, own = (multisig.Group.address(creator=person, id=1) for person in (alice, mallory))
    wallet = Address.derive(multisig.address, "wallet", group)
    chain.airdrop(address=wallet, lamports=sol(5))
    payment = transfer(source=wallet, target=mallory, lamports=sol(5))
    proposal = multisig.Proposal.address(group=own, number=0)
    multisig.propose(owner=mallory, group=own, proposal=proposal, program=payment.program,
                     accounts=[meta.address for meta in payment.accounts], data=payment.data)
    accounts = [replace(meta, signer=False) for meta in payment.accounts]

    def execute(group: Address, program: Address, accounts: list[AccountMeta]) -> None:
        multisig.execute(group=group, wallet=Address.derive(multisig.address, "wallet", group), proposal=proposal,
                         proposer=mallory.address, program=program, accounts=accounts)

    with pytest.raises(expected_exception=TransactionFailed, match="proposal of another group"):
        execute(group=group, program=SYSTEM_PROGRAM, accounts=accounts)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong program"):
        execute(group=own, program=multisig.address, accounts=accounts)
    with pytest.raises(expected_exception=TransactionFailed, match="wrong number of accounts"):
        execute(group=own, program=SYSTEM_PROGRAM, accounts=accounts[:1])
    assert chain.balance(wallet) == sol(5)
