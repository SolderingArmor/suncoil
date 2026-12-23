"""Tests for p2p_loan.py: 100 gold secure a loan of 50 silver, to repay with 60."""

from pathlib import Path
from typing import Any

import pytest

from suncoil.addresses import TOKEN_2022_PROGRAM, TOKEN_PROGRAM
from suncoil.client import AccountInfo, Address, Keypair, LocalChain, Program, TransactionFailed, token_address

START: int = 1_800_000_000
DURATION: int = 1000
NOBODY: Address = Address("11111111111111111111111111111111")


class World:
    """Alice borrows from Bob; Mallory has tokens of both kinds as well."""

    def __init__(self, chain: LocalChain) -> None:
        self.chain = chain
        chain.set_time(START)
        self.program: Program = chain.load(Path(__file__).parents[1] / "p2p_loan.py")
        self.alice, self.bob, self.mallory, self.issuer = (chain.wallet() for _ in range(4))
        self.gold = chain.create_mint(self.issuer)
        self.silver = chain.create_mint(self.issuer)
        for owner in (self.alice, self.bob, self.mallory):
            for mint in (self.gold, self.silver):
                chain.mint_tokens(mint=mint, owner=owner, authority=self.issuer, amount=1000)
        self.loan: Address = self.program.Loan.address(borrower=self.alice, id=7)
        self.vault = token_address(owner=self.loan, mint=self.gold)

    def tokens(self, owner: Keypair, mint: Address) -> Address:
        return token_address(owner=owner.address, mint=mint)

    def balances(self, owner: Keypair) -> tuple[int, int]:
        """Gold and silver."""
        gold = self.chain.token_balance(mint=self.gold, owner=owner)
        return gold, self.chain.token_balance(mint=self.silver, owner=owner)

    def second_vault(self) -> Address:
        """Another token account for gold that belongs to the loan, made by hand."""
        address = Keypair().address
        info = self.chain.account(self.vault)
        assert info is not None
        self.chain.set_account(address=address, account=info)
        return address

    def request(self, **changes: Any) -> None:
        values: dict[str, Any] = {
            "borrower": self.alice, "collateral_mint": self.gold, "loan_mint": self.silver, "loan": self.loan,
            "borrower_collateral": self.tokens(owner=self.alice, mint=self.gold), "vault": self.vault, "id": 7,
            "collateral": 100, "principal": 50, "repayment": 60, "duration": DURATION}
        self.program.request(**{**values, **changes})

    def fund(self, **changes: Any) -> None:
        values: dict[str, Any] = {
            "lender": self.bob, "loan": self.loan, "lender_tokens": self.tokens(owner=self.bob, mint=self.silver),
            "borrower_tokens": self.tokens(owner=self.alice, mint=self.silver)}
        self.program.fund(**{**values, **changes})

    def repay(self, **changes: Any) -> None:
        values: dict[str, Any] = {
            "borrower": self.alice, "loan": self.loan,
            "borrower_tokens": self.tokens(owner=self.alice, mint=self.silver),
            "lender_tokens": self.tokens(owner=self.bob, mint=self.silver),
            "borrower_collateral": self.tokens(owner=self.alice, mint=self.gold), "vault": self.vault}
        self.program.repay(**{**values, **changes})

    def claim(self, **changes: Any) -> None:
        values: dict[str, Any] = {
            "lender": self.bob, "borrower": self.alice.address, "loan": self.loan,
            "lender_collateral": self.tokens(owner=self.bob, mint=self.gold), "vault": self.vault}
        self.program.claim(**{**values, **changes})

    def cancel(self, **changes: Any) -> None:
        values: dict[str, Any] = {
            "borrower": self.alice, "loan": self.loan,
            "borrower_collateral": self.tokens(owner=self.alice, mint=self.gold), "vault": self.vault}
        self.program.cancel(**{**values, **changes})

    def assert_closed(self) -> None:
        assert self.chain.account(self.loan) is None
        assert self.chain.account(self.vault) is None


@pytest.fixture
def world(chain: LocalChain) -> World:
    return World(chain)


@pytest.fixture
def requested(world: World) -> World:
    world.request()
    return world


@pytest.fixture
def funded(requested: World) -> World:
    requested.fund()
    return requested


def test_request_and_fund(world: World) -> None:
    world.request()
    loan = world.program.Loan.at(world.loan)
    assert (loan.borrower, loan.lender, loan.id) == (world.alice.address, NOBODY, 7)
    assert (loan.collateral_mint, loan.loan_mint) == (world.gold, world.silver)
    assert (loan.collateral, loan.principal, loan.repayment) == (100, 50, 60)
    assert (loan.duration, loan.due_at) == (DURATION, 0)
    assert world.balances(world.alice) == (900, 1000)
    assert world.chain.token_account(world.vault).amount == 100

    world.chain.advance(seconds=5)
    world.fund()
    loan = world.program.Loan.at(world.loan)
    assert (loan.lender, loan.due_at) == (world.bob.address, START + 5 + DURATION)
    assert world.balances(world.alice) == (900, 1050)
    assert world.balances(world.bob) == (1000, 950)


def test_repay_at_the_last_second(world: World) -> None:
    lamports = world.chain.balance(world.alice)
    world.request()
    world.fund()
    world.chain.set_time(START + DURATION)
    with pytest.raises(TransactionFailed, match="not overdue"):
        world.claim()
    world.repay()
    assert world.balances(world.alice) == (1000, 990)
    assert world.balances(world.bob) == (1000, 1010)
    world.assert_closed()
    assert world.chain.balance(world.alice) == lamports


def test_claim_after_the_last_second(world: World) -> None:
    alice_lamports, bob_lamports = world.chain.balance(world.alice), world.chain.balance(world.bob)
    world.request()
    world.fund()
    world.chain.set_time(START + DURATION + 1)
    with pytest.raises(TransactionFailed, match="too late"):
        world.repay()
    world.claim()
    assert world.balances(world.alice) == (900, 1050)
    assert world.balances(world.bob) == (1100, 950)
    world.assert_closed()
    assert world.chain.balance(world.alice) == alice_lamports
    assert world.chain.balance(world.bob) == bob_lamports


def test_cancel_and_use_the_id_again(world: World) -> None:
    lamports = world.chain.balance(world.alice)
    world.request()
    world.cancel()
    assert world.balances(world.alice) == (1000, 1000)
    world.assert_closed()
    assert world.chain.balance(world.alice) == lamports
    with pytest.raises(TransactionFailed):
        world.fund()
    world.request()


@pytest.mark.parametrize("changes", [
    {"collateral": 0}, {"principal": 0}, {"principal": 0, "repayment": 0}, {"repayment": 49}, {"duration": 0},
    {"duration": -1}, {"collateral": 1001}])
def test_bad_numbers(world: World, changes: dict[str, int]) -> None:
    with pytest.raises(TransactionFailed):
        world.request(**changes)


def test_smallest_numbers(world: World) -> None:
    world.request(collateral=1, principal=1, repayment=1, duration=1)


def test_a_duration_beyond_the_clock_can_only_be_cancelled(world: World) -> None:
    world.request(duration=2**63 - 1)
    with pytest.raises(TransactionFailed):
        world.fund()
    world.cancel()


def test_bad_accounts_of_a_request(world: World) -> None:
    with pytest.raises(TransactionFailed, match="mints must be different"):
        world.request(loan_mint=world.gold)
    with pytest.raises(TransactionFailed, match="wrong owner"):
        world.request(borrower_collateral=world.tokens(owner=world.mallory, mint=world.gold))
    with pytest.raises(TransactionFailed, match="wrong mint"):
        world.request(borrower_collateral=world.tokens(owner=world.alice, mint=world.silver))
    with pytest.raises(TransactionFailed, match="wrong vault"):
        world.request(vault=world.tokens(owner=world.mallory, mint=world.gold))
    with pytest.raises(TransactionFailed):
        world.request(loan=world.program.Loan.address(borrower=world.bob, id=7))
    world.request()
    with pytest.raises(TransactionFailed):
        world.request()


def test_only_classic_tokens(world: World) -> None:
    new = world.chain.create_mint(world.issuer, token_program=TOKEN_2022_PROGRAM)
    with pytest.raises(TransactionFailed, match="must be in a classic"):
        world.request(loan_mint=new)
    with pytest.raises(TransactionFailed, match="must be a classic"):
        world.request(collateral_mint=new)


def test_nobody_can_block_a_request(world: World) -> None:
    """Anybody can create the vault, fill it, and send SOL to the loan before it exists."""
    world.chain.create_token_account(payer=world.mallory, owner=world.loan, mint=world.gold)
    world.chain.transfer_tokens(mint=world.gold, source=world.mallory, target=world.loan, amount=3)
    world.chain.transfer(source=world.mallory, target=world.loan, lamports=1_000_000)
    world.request()
    world.fund()
    world.repay()
    assert world.balances(world.alice) == (1003, 990)
    world.assert_closed()


def test_tokens_sent_to_the_vault_block_nothing(funded: World) -> None:
    funded.chain.transfer_tokens(mint=funded.gold, source=funded.mallory, target=funded.loan, amount=1)
    funded.chain.advance(seconds=DURATION + 1)
    funded.claim()
    assert funded.balances(funded.bob) == (1101, 950)
    funded.assert_closed()


def test_fund_only_once(funded: World) -> None:
    with pytest.raises(TransactionFailed, match="already funded"):
        funded.fund()
    with pytest.raises(TransactionFailed, match="already funded"):
        funded.fund(lender=funded.mallory, lender_tokens=funded.tokens(owner=funded.mallory, mint=funded.silver))
    with pytest.raises(TransactionFailed, match="already funded"):
        funded.cancel()


def test_bad_accounts_when_funding(requested: World) -> None:
    world = requested
    with pytest.raises(TransactionFailed, match="wrong owner"):
        world.fund(borrower_tokens=world.tokens(owner=world.mallory, mint=world.silver))
    with pytest.raises(TransactionFailed, match="wrong owner"):
        world.fund(lender_tokens=world.tokens(owner=world.mallory, mint=world.silver))
    with pytest.raises(TransactionFailed, match="wrong mint"):
        world.fund(lender_tokens=world.tokens(owner=world.bob, mint=world.gold),
                   borrower_tokens=world.tokens(owner=world.alice, mint=world.gold))


def test_before_it_is_funded(requested: World) -> None:
    requested.chain.advance(seconds=DURATION * 2)
    with pytest.raises(TransactionFailed, match="not funded"):
        requested.repay()
    with pytest.raises(TransactionFailed, match="not funded"):
        requested.claim()


def test_strangers(requested: World) -> None:
    world = requested
    gold = world.tokens(owner=world.mallory, mint=world.gold)
    silver = world.tokens(owner=world.mallory, mint=world.silver)
    with pytest.raises(TransactionFailed, match="not your loan"):
        world.cancel(borrower=world.mallory, borrower_collateral=gold)
    world.fund()
    with pytest.raises(TransactionFailed, match="not your loan"):
        world.repay(borrower=world.mallory, borrower_tokens=silver, borrower_collateral=gold)
    world.chain.advance(seconds=DURATION + 1)
    with pytest.raises(TransactionFailed, match="not your loan"):
        world.claim(lender=world.mallory, lender_collateral=gold)


def test_bad_accounts_when_repaying(funded: World) -> None:
    world = funded
    with pytest.raises(TransactionFailed, match="wrong owner"):
        world.repay(lender_tokens=world.tokens(owner=world.mallory, mint=world.silver))
    with pytest.raises(TransactionFailed, match="wrong mint"):
        world.repay(lender_tokens=world.tokens(owner=world.bob, mint=world.gold))
    with pytest.raises(TransactionFailed, match="wrong owner"):
        world.repay(borrower_tokens=world.tokens(owner=world.mallory, mint=world.silver))
    with pytest.raises(TransactionFailed, match="wrong owner"):
        world.repay(borrower_collateral=world.tokens(owner=world.mallory, mint=world.gold))
    with pytest.raises(TransactionFailed):
        world.repay(lender_tokens=world.tokens(owner=world.alice, mint=world.silver))


def test_bad_accounts_when_claiming(funded: World) -> None:
    world = funded
    world.chain.advance(seconds=DURATION + 1)
    with pytest.raises(TransactionFailed, match="wrong borrower"):
        world.claim(borrower=world.mallory.address)
    with pytest.raises(TransactionFailed, match="wrong owner"):
        world.claim(lender_collateral=world.tokens(owner=world.mallory, mint=world.gold))


def test_the_vault_is_the_associated_account(requested: World) -> None:
    """Else the loan would be gone, and the collateral locked forever."""
    world = requested
    other = world.second_vault()
    with pytest.raises(TransactionFailed, match="wrong vault"):
        world.cancel(vault=other)
    world.fund()
    with pytest.raises(TransactionFailed, match="wrong vault"):
        world.repay(vault=other)
    world.chain.advance(seconds=DURATION + 1)
    with pytest.raises(TransactionFailed, match="wrong vault"):
        world.claim(vault=other)


def test_the_vault_of_another_loan(funded: World) -> None:
    world = funded
    loan: Address = world.program.Loan.address(borrower=world.alice, id=8)
    vault = token_address(owner=loan, mint=world.gold)
    world.request(id=8, loan=loan, vault=vault, collateral=1)
    with pytest.raises(TransactionFailed, match="wrong vault"):
        world.cancel(loan=loan)
    world.cancel(loan=loan, vault=vault)


def test_other_token_accounts_work(funded: World) -> None:
    """The lender cannot block the repayment by giving the associated account away."""
    world = funded
    other = Keypair().address
    info = world.chain.account(world.tokens(owner=world.bob, mint=world.silver))
    assert info is not None
    world.chain.set_account(address=other, account=info)
    world.repay(lender_tokens=other)
    assert world.chain.token_account(other).amount == 950 + 60


def test_a_borrower_whose_wallet_belongs_to_a_program(funded: World) -> None:
    """The borrower cannot block the claim by giving the wallet to another program."""
    world = funded
    world.chain.set_account(
        address=world.alice.address,
        account=AccountInfo(lamports=10**9, owner=TOKEN_PROGRAM, data=b"", executable=False))
    world.chain.advance(seconds=DURATION + 1)
    world.claim()
    world.assert_closed()


def test_an_empty_wallet_of_the_borrower(funded: World) -> None:
    world = funded
    world.chain.set_account(
        address=world.alice.address,
        account=AccountInfo(lamports=0, owner=NOBODY, data=b"", executable=False))
    world.chain.advance(seconds=DURATION + 1)
    world.claim()
    world.assert_closed()


@pytest.mark.parametrize("is_late", [False, True])
def test_a_loan_to_oneself_locks_nothing(requested: World, is_late: bool) -> None:
    world = requested
    other = Keypair().address
    info = world.chain.account(world.tokens(owner=world.alice, mint=world.silver))
    assert info is not None
    world.chain.set_account(address=other, account=info)
    world.fund(lender=world.alice, lender_tokens=other)
    if is_late:
        world.chain.advance(seconds=DURATION + 1)
        world.claim(lender=world.alice, lender_collateral=world.tokens(owner=world.alice, mint=world.gold))
    else:
        world.repay(lender_tokens=other)
    assert world.balances(world.alice)[0] == 1000
    world.assert_closed()
