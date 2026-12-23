"""Tests for gift_card.py: payments, dates, thieves and unusual accounts."""

import random
from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.addresses import SYSTEM_PROGRAM
from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, sol, transfer

NOW: int = 1_800_000_000
END: int = NOW + 100
U64_MAX: int = 2**64 - 1


@dataclass
class Gift:
    """A card with 5 SOL, its issuer and its recipient."""

    chain: LocalChain
    program: Program
    issuer: Keypair
    recipient: Keypair
    shop: Address
    card: Address
    rent: int

    def spend(self, amount: int, recipient: Keypair | None = None, shop: Address | None = None) -> None:
        self.program.spend(recipient=recipient or self.recipient, shop=shop or self.shop, card=self.card, amount=amount)
        self.chain.advance(slots=1)

    def top_up(self, amount: int, payer: Keypair | None = None) -> None:
        self.program.top_up(payer=payer or self.recipient, card=self.card, amount=amount)
        self.chain.advance(slots=1)

    def refund(self, issuer: Keypair | None = None) -> None:
        self.program.refund(issuer=issuer or self.issuer, card=self.card)
        self.chain.advance(slots=1)

    def create(self, id: int = 2, amount: int = 1, expires_at: int = END, recipient: Address | None = None) -> None:
        self.program.create(issuer=self.issuer, recipient=recipient or self.recipient.address, id=id, amount=amount,
                            expires_at=expires_at)
        self.chain.advance(slots=1)

    def check_balance(self, expected: int) -> None:
        """The field and the SOL in the account agree."""
        assert self.program.GiftCard.at(self.card).balance == expected
        assert self.chain.balance(self.card) == self.rent + expected


@pytest.fixture
def gift(chain: LocalChain) -> Gift:
    chain.set_time(NOW)
    program = chain.load(Path(__file__).parents[1] / "gift_card.py")
    issuer, recipient, shop = chain.wallet(), chain.wallet(), chain.wallet().address
    card = program.GiftCard.address(issuer=issuer, id=1)
    program.create(issuer=issuer, recipient=recipient.address, id=1, amount=sol(5), expires_at=END)
    created = chain.account(card)
    assert created is not None
    return Gift(chain=chain, program=program, issuer=issuer, recipient=recipient, shop=shop, card=card,
                rent=chain.minimum_balance(len(created.data)))


def test_create(gift: Gift) -> None:
    card = gift.program.GiftCard.at(gift.card)
    assert (card.issuer, card.recipient) == (gift.issuer.address, gift.recipient.address)
    assert (card.id, card.expires_at) == (1, END)
    gift.check_balance(sol(5))
    assert gift.chain.balance(gift.issuer) == sol(95) - gift.rent
    expected = Address.derive(gift.program.address, b"card", bytes(gift.issuer.address), (1).to_bytes(8, "little"))
    assert gift.card == expected


def test_whole_life(gift: Gift) -> None:
    stranger = gift.chain.wallet()
    gift.spend(sol(2))
    gift.top_up(amount=sol(1), payer=stranger)
    gift.check_balance(sol(4))
    assert gift.chain.balance(gift.shop) == sol(102)
    assert gift.chain.balance(stranger) == sol(99)
    assert gift.chain.balance(gift.recipient) == sol(100)
    gift.chain.set_time(END + 1)
    gift.refund()
    assert gift.chain.account(gift.card) is None
    assert gift.chain.balance(gift.issuer) == sol(99)


def test_last_second(gift: Gift) -> None:
    gift.chain.set_time(END)
    gift.top_up(1)
    gift.spend(2)
    with pytest.raises(TransactionFailed, match="has not expired"):
        gift.refund()
    gift.chain.set_time(END + 1)
    with pytest.raises(TransactionFailed, match="the card has expired"):
        gift.top_up(1)
    with pytest.raises(TransactionFailed, match="the card has expired"):
        gift.spend(1)
    gift.refund()


def test_spend_limits(gift: Gift) -> None:
    for amount in (sol(5) + 1, U64_MAX):
        with pytest.raises(TransactionFailed, match="not enough on the card"):
            gift.spend(amount)
    with pytest.raises(TransactionFailed, match="more than 0"):
        gift.spend(0)
    gift.spend(sol(5))
    gift.check_balance(0)
    with pytest.raises(TransactionFailed, match="not enough on the card"):
        gift.spend(1)
    # An empty card still works, and is still closed only after the date.
    with pytest.raises(TransactionFailed, match="has not expired"):
        gift.refund()
    gift.top_up(7)
    gift.check_balance(7)


def test_top_up_limits(gift: Gift) -> None:
    with pytest.raises(TransactionFailed, match="more than 0"):
        gift.top_up(0)
    for amount in (sol(1000), U64_MAX):
        with pytest.raises(TransactionFailed):
            gift.top_up(amount)
    gift.check_balance(sol(5))


def test_create_limits(gift: Gift) -> None:
    with pytest.raises(TransactionFailed, match="more than 0"):
        gift.create(amount=0)
    for expires_at in (NOW, NOW - 1, 0, -(2**63)):
        with pytest.raises(TransactionFailed, match="in the future"):
            gift.create(expires_at=expires_at)
    with pytest.raises(TransactionFailed):
        gift.create(amount=sol(1000))
    with pytest.raises(TransactionFailed):  # the card exists
        gift.create(id=1)
    gift.check_balance(sol(5))
    gift.create(id=U64_MAX, expires_at=NOW + 1)
    gift.create(id=0, expires_at=2**63 - 1)


def test_thieves(gift: Gift) -> None:
    mallory = gift.chain.wallet()
    for thief in (mallory, gift.issuer):
        with pytest.raises(TransactionFailed, match="not your card"):
            gift.spend(amount=1, recipient=thief)
    gift.chain.set_time(END + 1)
    for thief in (mallory, gift.recipient):
        with pytest.raises(TransactionFailed, match="not your card"):
            gift.refund(thief)
    gift.check_balance(sol(5))


def test_forged_card(gift: Gift) -> None:
    """A copy of the card's data in an account of another program or at another address."""
    real = gift.chain.account(gift.card)
    assert real is not None
    fake = Keypair().address
    gift.chain.set_account(address=fake, account=real)
    with pytest.raises(TransactionFailed):
        gift.program.spend(recipient=gift.recipient, shop=gift.shop, card=fake, amount=1)
    gift.chain.set_time(END + 1)
    with pytest.raises(TransactionFailed):
        gift.program.refund(issuer=gift.issuer, card=fake)


def test_people_with_several_roles(gift: Gift) -> None:
    """Any shop: also the recipient, the issuer or a wallet that is new."""
    gift.spend(amount=sol(1), shop=gift.recipient.address)
    assert gift.chain.balance(gift.recipient) == sol(101)
    before = gift.chain.balance(gift.issuer)
    gift.spend(amount=sol(1), shop=gift.issuer.address)
    assert gift.chain.balance(gift.issuer) == before + sol(1)
    new_shop = Keypair().address
    gift.spend(amount=sol(1), shop=new_shop)
    assert gift.chain.balance(new_shop) == sol(1)
    gift.top_up(amount=sol(1), payer=gift.issuer)
    gift.check_balance(sol(3))


def test_card_for_the_issuer(gift: Gift) -> None:
    gift.create(id=3, amount=sol(1), recipient=gift.issuer.address)
    card = gift.program.GiftCard.address(issuer=gift.issuer, id=3)
    gift.program.spend(recipient=gift.issuer, shop=gift.shop, card=card, amount=sol(1))
    assert gift.program.GiftCard.at(card).balance == 0


def test_card_is_not_a_shop(gift: Gift) -> None:
    """It would lower the balance although no SOL leaves the card."""
    with pytest.raises(TransactionFailed):
        gift.spend(amount=1, shop=gift.card)
    gift.check_balance(sol(5))


@pytest.mark.parametrize(argnames="gifted", argvalues=[sol(1) // 1000, sol(1)])
def test_sol_sent_to_the_address(gift: Gift, gifted: int) -> None:
    """Nobody can block a card with SOL at its address before it exists. SOL
    that is sent without ``top_up`` cannot be spent; the issuer gets it."""
    mallory = gift.chain.wallet()
    card = gift.program.GiftCard.address(issuer=gift.issuer, id=2)
    gift.chain.transfer(source=mallory, target=card, lamports=gifted)
    before = gift.chain.balance(gift.issuer)
    gift.create(id=2, amount=sol(2))
    assert gift.program.GiftCard.at(card).balance == sol(2)
    assert gift.chain.balance(card) == max(gift.rent, gifted) + sol(2)
    gift.chain.transfer(source=mallory, target=card, lamports=1)
    with pytest.raises(TransactionFailed, match="not enough on the card"):
        gift.program.spend(recipient=gift.recipient, shop=gift.shop, card=card, amount=sol(2) + 1)
    gift.chain.set_time(END + 1)
    gift.program.refund(issuer=gift.issuer, card=card)
    assert gift.chain.balance(gift.issuer) == before + gifted + 1


def test_refund_only_once(gift: Gift) -> None:
    gift.chain.set_time(END + 1)
    with pytest.raises(TransactionFailed):
        gift.chain.send(gift.program.refund.instruction(issuer=gift.issuer, card=gift.card),
                        gift.program.refund.instruction(issuer=gift.issuer, card=gift.card))
    gift.refund()
    with pytest.raises(TransactionFailed):
        gift.refund()
    gift.create(id=1, amount=3, expires_at=END + 50)  # the number is free again
    gift.check_balance(3)


@pytest.mark.parametrize(argnames="seed", argvalues=range(5))
def test_random_order(gift: Gift, seed: int) -> None:
    rng = random.Random(seed)
    balance, paid = sol(5), 0
    for _ in range(30):
        amount = rng.randrange(1, sol(3))
        if rng.random() < 0.4:
            gift.top_up(amount)
            balance += amount
        elif amount <= balance:
            gift.spend(amount)
            balance -= amount
            paid += amount
        else:
            with pytest.raises(TransactionFailed, match="not enough on the card"):
                gift.spend(amount)
        gift.check_balance(balance)
        assert gift.chain.balance(gift.shop) == sol(100) + paid
    before = gift.chain.balance(gift.issuer)
    gift.chain.set_time(END + 1)
    gift.refund()
    assert gift.chain.balance(gift.issuer) == before + balance + gift.rent


def test_closed_card_cannot_be_revived(gift: Gift) -> None:
    """SOL that arrives in the same transaction does not bring the card back."""
    gift.chain.set_time(END + 1)
    refund = gift.program.refund.instruction(issuer=gift.issuer, card=gift.card)
    payment = transfer(source=gift.issuer, target=gift.card, lamports=gift.rent)
    with pytest.raises(TransactionFailed):
        gift.chain.send(refund, payment, refund)
    gift.chain.send(refund, payment)
    left = gift.chain.account(gift.card)
    assert left is not None and len(left.data) == 0
    assert left.owner == SYSTEM_PROGRAM
    gift.create(id=1, amount=3, expires_at=END + 50)
    gift.check_balance(3)
