"""Work for money between people who do not know each other. The client pays
each step into a safe before the work begins. If they do not agree about the
result, somebody whom both chose before decides."""

from enum import Enum
from typing import Annotated

from suncoil import (
    Address, AnyAccount, Exactly, Init, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    close_account, close_token_account, create_token_account, i64, instruction, mul_div, now, require, struct,
    transfer_tokens, u8, u64,
)

DAY: i64 = 24 * 60 * 60
TIME_TO_CHECK: i64 = 7 * DAY  # then the work counts as accepted
TIME_TO_DECIDE: i64 = 30 * DAY  # then both get a half
MAX_STEPS: u64 = 10


class Status(Enum):
    PLANNED = 0
    PAID_IN = 1
    DELIVERED = 2
    DISPUTED = 3
    DONE = 4

    @property
    def is_open(self) -> bool:
        return self in (Status.PAID_IN, Status.DELIVERED, Status.DISPUTED)


@struct
class Step:
    title: Annotated[str, Max(60)]
    price: u64
    days: u8
    status: Status = Status.PLANNED
    until: i64 = 0  # the next deadline
    work: Annotated[bytes, Exactly(32)] | None = None  # the hash of what was delivered


@struct
class Plan:
    title: Annotated[str, Max(60)]
    price: u64
    days: u8


@account
class Job:
    client: Address
    id: u64
    worker: Address
    judge: Address
    judge_fee: u8  # percent of a disputed step
    mint: Address
    safe: Address
    is_accepted: bool
    steps: Annotated[list[Step], Max(MAX_STEPS)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("job", self.client, self.id)

    def step(self, number: u8, *allowed: Status) -> Step:
        require(condition=self.is_accepted, message="the worker has not accepted the job")
        step = self.steps[number]
        require(condition=step.status in allowed, message="not possible now")
        return step


@instruction
def offer(
    client: Payer, job: Init[Job], mint: Mint, safe: Mut[AnyAccount], id: u64, worker: Address, judge: Address,
    judge_fee: u8, plans: Annotated[list[Plan], Max(MAX_STEPS)],
) -> None:
    require(condition=len({client.key, worker, judge}) == 3, message="three different people")
    require(condition=judge_fee <= 20, message="a fee up to 20 %")
    require(condition=len(plans) > 0 and all(plan.price > 0 and plan.days > 0 for plan in plans),
            message="steps with a price and a time")
    job.client = client.key
    job.id = id
    job.worker = worker
    job.judge = judge
    job.judge_fee = judge_fee
    job.mint = mint.key
    job.safe = safe.key
    job.steps = [Step(title=plan.title, price=plan.price, days=plan.days) for plan in plans]
    create_token_account(payer=client, account=safe, owner=job, mint=mint)


@instruction
def accept(worker: Signer, job: Mut[Job], steps: u8, total: u64) -> None:
    require(condition=job.worker == worker.key and not job.is_accepted, message="not for you, or accepted already")
    require(condition=(len(job.steps), sum(step.price for step in job.steps)) == (steps, total),
            message="another offer")
    job.is_accepted = True


@instruction
def pay_in(client: Signer, job: Mut[Job], source: Mut[TokenAccount], safe: Mut[TokenAccount], number: u8) -> None:
    """The worker can begin with this step."""
    require(condition=job.client == client.key and job.safe == safe.key, message="not your job")
    step = job.step(number, Status.PLANNED)
    transfer_tokens(source=source, target=safe, authority=client, amount=step.price)
    job.steps[number].status = Status.PAID_IN
    job.steps[number].until = now() + i64(step.days) * DAY


@instruction
def deliver(worker: Signer, job: Mut[Job], number: u8, work: Annotated[bytes, Exactly(32)]) -> None:
    """``work`` is the hash of the files, so nobody can later say that they
    were others. A new version is possible until the client accepts."""
    require(condition=job.worker == worker.key, message="not your job")
    job.step(number, Status.PAID_IN, Status.DELIVERED)
    step = job.steps[number]
    step.work = work
    step.status = Status.DELIVERED
    step.until = now() + TIME_TO_CHECK


@instruction
def approve(
    sender: Signer, job: Mut[Job], safe: Mut[TokenAccount], worker_tokens: Mut[TokenAccount], number: u8,
) -> None:
    """Pays the worker. The client does this, or anybody after a week."""
    require(condition=job.safe == safe.key and worker_tokens.owner == job.worker, message="wrong accounts")
    step = job.step(number, Status.PAID_IN, Status.DELIVERED)
    is_late = step.status == Status.DELIVERED and now() >= step.until
    require(condition=sender.key == job.client or is_late, message="the client still has time")
    job.steps[number].status = Status.DONE
    transfer_tokens(source=safe, target=worker_tokens, authority=job, amount=step.price)


@instruction
def take_back(
    sender: Signer, job: Mut[Job], safe: Mut[TokenAccount], client_tokens: Mut[TokenAccount], number: u8,
) -> None:
    """Nothing came in time, or the worker gives up."""
    require(condition=job.safe == safe.key and client_tokens.owner == job.client, message="wrong accounts")
    step = job.step(number, Status.PAID_IN)
    is_late = sender.key == job.client and now() >= step.until
    require(condition=sender.key == job.worker or is_late, message="the worker still has time")
    job.steps[number].status = Status.DONE
    transfer_tokens(source=safe, target=client_tokens, authority=job, amount=step.price)


@instruction
def dispute(sender: Signer, job: Mut[Job], number: u8) -> None:
    """The client or the worker asks the judge."""
    require(condition=sender.key in (job.client, job.worker), message="not your job")
    job.step(number, Status.DELIVERED)
    job.steps[number].status = Status.DISPUTED
    job.steps[number].until = now() + TIME_TO_DECIDE


@instruction
def decide(
    sender: Signer, job: Mut[Job], safe: Mut[TokenAccount], worker_tokens: Mut[TokenAccount],
    client_tokens: Mut[TokenAccount], judge_tokens: Mut[TokenAccount], number: u8, percent: u8,
) -> None:
    """The worker gets ``percent`` of what the judge leaves. If the judge does
    nothing for a month, anybody can send this for a half each."""
    require(condition=job.safe == safe.key, message="wrong safe")
    require(condition=(worker_tokens.owner, client_tokens.owner) == (job.worker, job.client), message="wrong accounts")
    require(condition=percent <= 100, message="at most 100 %")
    step = job.step(number, Status.DISPUTED)
    is_judge = sender.key == job.judge
    require(condition=is_judge or (now() >= step.until and percent == 50), message="not the judge of this job")
    price = step.price
    fee = mul_div(a=price, b=u64(job.judge_fee), divisor=100) if is_judge else 0
    for_worker = mul_div(a=price - fee, b=u64(percent), divisor=100)
    job.steps[number].status = Status.DONE
    transfer_tokens(source=safe, target=judge_tokens, authority=job, amount=fee)
    transfer_tokens(source=safe, target=worker_tokens, authority=job, amount=for_worker)
    transfer_tokens(source=safe, target=client_tokens, authority=job, amount=price - fee - for_worker)


@instruction
def close(client: Mut[Signer], job: Mut[Job], safe: Mut[TokenAccount], client_tokens: Mut[TokenAccount]) -> None:
    """When no step is open. Steps that were only planned are dropped."""
    require(condition=job.client == client.key and job.safe == safe.key, message="not your job")
    require(condition=not any(step.status.is_open for step in job.steps), message="a step is still open")
    if safe.amount > 0:  # somebody sent tokens here
        transfer_tokens(source=safe, target=client_tokens, authority=job, amount=safe.amount)
    close_token_account(account=safe, target=client, authority=job)
    close_account(account=job, target=client)
