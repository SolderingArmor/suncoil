"""A reward for work, with a bond of the worker and a judge."""

from suncoil import (
    Address, AnyAccount, Init, Mut, Payer, Seed, Signer, account, close_account, i64, instruction, now, require,
    transfer_lamports, u64,
)


@account
class Bounty:
    """Holds the reward and, after somebody accepted, the bond."""

    poster: Address
    judge: Address
    worker: Address  # all zeros while nobody has accepted
    id: u64
    reward: u64
    bond: u64
    work_seconds: i64
    deadline: i64  # 0 while nobody has accepted

    def seeds(self) -> tuple[Seed, ...]:
        """One bounty per poster and id."""
        return ("bounty", self.poster, self.id)

    @property
    def is_accepted(self) -> bool:
        """The deadline of an accepted bounty is later than 1970, so never 0."""
        return self.deadline != 0


@instruction
def post(
    poster: Payer, judge: AnyAccount, bounty: Init[Bounty], id: u64, reward: u64, bond: u64, work_seconds: i64,
) -> None:
    """Offers a reward and pays it in."""
    require(reward > 0, "the reward must be more than 0")
    require(work_seconds > 0, "the time for the work must be more than 0")
    bounty.poster = poster.key
    bounty.judge = judge.key
    bounty.id = id
    bounty.reward = reward
    bounty.bond = bond
    bounty.work_seconds = work_seconds
    transfer_lamports(source=poster, target=bounty, amount=reward)


@instruction
def accept(worker: Mut[Signer], bounty: Mut[Bounty]) -> None:
    """The first who pays the bond becomes the worker."""
    require(not bounty.is_accepted, "somebody has already accepted")
    require(bounty.poster != worker.key, "the poster cannot be the worker")
    bounty.worker = worker.key
    bounty.deadline = now() + bounty.work_seconds
    transfer_lamports(source=worker, target=bounty, amount=bounty.bond)


# The people who get money without signing are `AnyAccount`, not `Wallet`:
# nobody can block a payment by giving their wallet to another program.


@instruction
def approve(poster: Mut[Signer], worker: Mut[AnyAccount], bounty: Mut[Bounty]) -> None:
    """The poster likes the work: the worker gets everything."""
    require(bounty.poster == poster.key, "not your bounty")
    require(bounty.is_accepted, "nobody has accepted")
    require(bounty.worker == worker.key, "not the worker of this bounty")
    transfer_lamports(source=bounty, target=worker, amount=bounty.reward + bounty.bond)
    close_account(account=bounty, target=poster)


@instruction
def decide(
    judge: Signer, poster: Mut[AnyAccount], worker: Mut[AnyAccount], bounty: Mut[Bounty], worker_part: u64,
) -> None:
    """The judge divides reward and bond, up to and including the deadline."""
    require(bounty.judge == judge.key, "not the judge of this bounty")
    require(bounty.is_accepted, "nobody has accepted")
    require(bounty.poster == poster.key, "not the poster of this bounty")
    require(bounty.worker == worker.key, "not the worker of this bounty")
    require(now() <= bounty.deadline, "the deadline is over")
    require(worker_part <= bounty.reward + bounty.bond, "more than reward and bond")
    transfer_lamports(source=bounty, target=worker, amount=worker_part)
    close_account(account=bounty, target=poster)  # with the rest


@instruction
def expire(poster: Mut[Signer], bounty: Mut[Bounty]) -> None:
    """After the deadline the poster gets everything."""
    require(bounty.poster == poster.key, "not your bounty")
    require(bounty.is_accepted, "nobody has accepted")
    require(now() > bounty.deadline, "the worker still has time")
    close_account(account=bounty, target=poster)


@instruction
def cancel(poster: Mut[Signer], bounty: Mut[Bounty]) -> None:
    """Takes the reward back while nobody has accepted."""
    require(bounty.poster == poster.key, "not your bounty")
    require(not bounty.is_accepted, "somebody has already accepted")
    close_account(account=bounty, target=poster)
