"""Tests for freelance.py: deadlines, disputes, and random jobs in which no
token may get lost."""

import random
from dataclasses import dataclass
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, TransactionFailed, token_address

DAY = 24 * 3600
WORK = bytes(range(32))
Balances = tuple[int, int, int]


@dataclass
class Job:
    chain: LocalChain
    program: Program
    client: Keypair
    worker: Keypair
    judge: Keypair
    coin: Address
    address: Address
    prices: list[int]

    def tokens(self, person: Keypair) -> Address:
        return token_address(owner=person, mint=self.coin)

    @property
    def safe(self) -> Address:
        return token_address(owner=self.address, mint=self.coin)

    @property
    def balances(self) -> Balances:
        client, worker, judge = (self.chain.token_balance(mint=self.coin, owner=who)
                                 for who in (self.client, self.worker, self.judge))
        return client, worker, judge

    def pay_in(self, number: int = 0) -> None:
        self.program.pay_in(client=self.client, job=self.address, source=self.tokens(self.client), safe=self.safe, number=number)
        self.chain.advance(slots=1)

    def deliver(self, number: int = 0, work: bytes = WORK) -> None:
        self.program.deliver(worker=self.worker, job=self.address, number=number, work=work)
        self.chain.advance(slots=1)

    def approve(self, sender: Keypair, number: int = 0, target: Address | None = None) -> None:
        self.program.approve(sender=sender, job=self.address, safe=self.safe, number=number,
                             worker_tokens=target or self.tokens(self.worker))
        self.chain.advance(slots=1)

    def take_back(self, sender: Keypair, number: int = 0) -> None:
        self.program.take_back(sender=sender, job=self.address, safe=self.safe, client_tokens=self.tokens(self.client), number=number)
        self.chain.advance(slots=1)

    def dispute(self, sender: Keypair, number: int = 0) -> None:
        self.program.dispute(sender=sender, job=self.address, number=number)
        self.chain.advance(slots=1)

    def decide(self, sender: Keypair, percent: int, number: int = 0) -> None:
        self.program.decide(sender=sender, job=self.address, safe=self.safe, worker_tokens=self.tokens(self.worker),
                            client_tokens=self.tokens(self.client), judge_tokens=self.tokens(self.judge), number=number,
                            percent=percent)
        self.chain.advance(slots=1)

    def close(self) -> None:
        self.program.close(client=self.client, job=self.address, safe=self.safe, client_tokens=self.tokens(self.client))


def new_job(chain: LocalChain, prices: list[int], fee: int = 10, is_accepted: bool = True) -> Job:
    chain.set_time(1_800_000_000)
    program = chain.load(Path(__file__).parents[1] / "freelance.py")
    client, worker, judge = (chain.wallet() for _ in range(3))
    coin = chain.create_mint(authority=client, decimals=6)
    for person, amount in ((client, 10_000), (worker, 0), (judge, 0)):
        chain.create_token_account(payer=client, owner=person, mint=coin)
        if amount:
            chain.mint_tokens(mint=coin, owner=person, authority=client, amount=amount)
    program.offer(client=client, mint=coin,
                  safe=token_address(owner=program.Job.address(client=client, id=1), mint=coin), id=1,
                  worker=worker, judge=judge, judge_fee=fee,
                  plans=[{"title": f"step {i}", "price": price, "days": 5} for i, price in enumerate(prices)])
    job = Job(chain=chain, program=program, client=client, worker=worker, judge=judge, coin=coin,
              address=program.Job.address(client=client, id=1), prices=prices)
    if is_accepted:
        program.accept(worker=worker, job=job.address, steps=len(prices), total=sum(prices))
    return job


def test_good_work(chain: LocalChain) -> None:
    job = new_job(chain=chain, prices=[1000, 2000])
    job.pay_in()
    with pytest.raises(expected_exception=TransactionFailed, match="not possible now"):
        job.deliver(1)
    job.deliver()
    with pytest.raises(expected_exception=TransactionFailed, match="wrong accounts"):
        job.approve(sender=job.client, target=job.tokens(job.client))
    job.approve(job.client)
    assert job.balances == (9000, 1000, 0)
    with pytest.raises(expected_exception=TransactionFailed, match="not possible now"):
        job.approve(job.client)
    job.close()
    assert not job.program.Job.exists(client=job.client, id=1)


def test_the_worker_checks_the_offer(chain: LocalChain) -> None:
    job = new_job(chain=chain, prices=[1000], is_accepted=False)
    with pytest.raises(expected_exception=TransactionFailed, match="has not accepted"):
        job.pay_in()
    with pytest.raises(expected_exception=TransactionFailed, match="has not accepted"):
        job.deliver()
    with pytest.raises(expected_exception=TransactionFailed, match="has not accepted"):
        job.approve(job.client)
    for steps, total in ((1, 1001), (2, 1000)):
        with pytest.raises(expected_exception=TransactionFailed, match="another offer"):
            job.program.accept(worker=job.worker, job=job.address, steps=steps, total=total)
    with pytest.raises(expected_exception=TransactionFailed, match="not for you"):
        job.program.accept(worker=job.judge, job=job.address, steps=1, total=1000)


def test_wrong_offers(chain: LocalChain) -> None:
    job = new_job(chain=chain, prices=[1000])
    safe = token_address(owner=job.program.Job.address(client=job.client, id=2), mint=job.coin)
    good: dict[str, object] = {"worker": job.worker, "judge": job.judge, "judge_fee": 20,
                               "plans": [{"title": "logo", "price": 1, "days": 1}]}
    wrong: list[tuple[str, dict[str, object]]] = [
        ("three different people", {"worker": job.client}),
        ("three different people", {"judge": job.client}),
        ("three different people", {"judge": job.worker}),
        ("a fee up to 20 %", {"judge_fee": 21}),
        ("steps with a price and a time", {"plans": []}),
        ("steps with a price and a time", {"plans": [{"title": "logo", "price": 0, "days": 1}]}),
        ("steps with a price and a time", {"plans": [{"title": "logo", "price": 1, "days": 0}]}),
    ]
    for message, changes in wrong:
        with pytest.raises(expected_exception=TransactionFailed, match=message):
            job.program.offer(client=job.client, mint=job.coin, safe=safe, id=2, **{**good, **changes})
    job.program.offer(client=job.client, mint=job.coin, safe=safe, id=2, **good)


def test_a_silent_client(chain: LocalChain) -> None:
    job = new_job(chain=chain, prices=[1000])
    job.pay_in()
    job.deliver()
    chain.advance(seconds=7 * DAY - 10)
    with pytest.raises(expected_exception=TransactionFailed, match="still has time"):
        job.approve(job.worker)
    chain.advance(seconds=10)
    job.approve(job.worker)
    assert job.balances == (9000, 1000, 0)


def test_no_work(chain: LocalChain) -> None:
    job = new_job(chain=chain, prices=[1000, 500])
    job.pay_in()
    job.pay_in(1)
    with pytest.raises(expected_exception=TransactionFailed, match="still has time"):
        job.take_back(job.client)
    job.take_back(job.worker)  # gives up
    with pytest.raises(expected_exception=TransactionFailed, match="a step is still open"):
        job.close()
    chain.advance(seconds=5 * DAY)
    job.take_back(sender=job.client, number=1)
    assert job.balances == (10_000, 0, 0)


@pytest.mark.parametrize(argnames="percent, expected",
                         argvalues=[(0, (9900, 0, 100)), (100, (9000, 900, 100)), (33, (9603, 297, 100))])
def test_the_judge(chain: LocalChain, percent: int, expected: Balances) -> None:
    job = new_job(chain=chain, prices=[1000])
    job.pay_in()
    with pytest.raises(expected_exception=TransactionFailed, match="not possible now"):
        job.dispute(job.client)
    job.deliver()
    with pytest.raises(expected_exception=TransactionFailed, match="not your job"):
        job.dispute(job.judge)
    job.dispute(job.client)
    with pytest.raises(expected_exception=TransactionFailed, match="not possible now"):
        job.approve(job.client)
    with pytest.raises(expected_exception=TransactionFailed, match="not the judge"):
        job.decide(sender=job.worker, percent=100)
    with pytest.raises(expected_exception=TransactionFailed, match="at most 100"):
        job.decide(sender=job.judge, percent=101)
    job.decide(sender=job.judge, percent=percent)
    assert job.balances == expected


def test_a_silent_judge(chain: LocalChain) -> None:
    job = new_job(chain=chain, prices=[1001])
    job.pay_in()
    job.deliver()
    job.dispute(job.worker)
    chain.advance(seconds=30 * DAY)
    with pytest.raises(expected_exception=TransactionFailed, match="not the judge"):
        job.decide(sender=job.worker, percent=51)
    job.decide(sender=job.worker, percent=50)
    assert job.balances == (10_000 - 1001 + 501, 500, 0)


def test_random_jobs(chain: LocalChain) -> None:
    rng = random.Random(5)
    prices = [rng.randrange(start=1, stop=900) for _ in range(10)]
    job = new_job(chain=chain, prices=prices, fee=7)
    status = ["PLANNED"] * 10
    client, worker, judge = 10_000, 0, 0
    for _ in range(150):
        number, name = rng.randrange(10), rng.choice(["pay_in", "deliver", "approve", "take_back", "dispute", "decide"])
        sender = {"approve": job.client, "take_back": job.worker, "dispute": rng.choice([job.client, job.worker]), "decide": job.judge}.get(name)
        needed = {"pay_in": ["PLANNED"], "deliver": ["PAID_IN", "DELIVERED"], "approve": ["PAID_IN", "DELIVERED"],
                  "take_back": ["PAID_IN"], "dispute": ["DELIVERED"], "decide": ["DISPUTED"]}[name]
        percent = rng.randrange(101)
        arguments = [sender] if sender else []
        arguments += [percent] if name == "decide" else []  # type: ignore[list-item]  # a number next to keypairs
        if status[number] not in needed:
            with pytest.raises(expected_exception=TransactionFailed, match="not possible now"):
                getattr(job, name)(*arguments, number)
            continue
        getattr(job, name)(*arguments, number)
        price = prices[number]
        match name:
            case "pay_in":
                client -= price
            case "approve":
                worker += price
            case "take_back":
                client += price
            case "decide":
                fee = price * 7 // 100
                part = (price - fee) * percent // 100
                client, worker, judge = client + price - fee - part, worker + part, judge + fee
        status[number] = {"pay_in": "PAID_IN", "deliver": "DELIVERED", "dispute": "DISPUTED"}.get(name, "DONE")
        assert job.balances == (client, worker, judge)
        steps = job.program.Job.at(job.address).steps
        assert [step.status.name for step in steps] == status
    assert status.count("DONE") > 5
