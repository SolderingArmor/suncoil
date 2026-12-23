"""Lock tokens for up to two years and share the income of a project. Who
locks more for longer gets more, and each week the lock counts a bit less.
Known from Curve ("ve tokens"). Everything happens in whole weeks."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Exactly, Init, Mint, Mut, Payer, Seed, Signer, TokenAccount, account, address_of,
    close_account, create_token_account, i64, instruction, mul_div, now, require, transfer_tokens, u64, u128,
)

WEEK: i64 = 7 * 24 * 60 * 60
MAX_WEEKS: u64 = 104
KEPT: u64 = 52  # so many weeks can still be claimed

Weeks = Annotated[list[u64], Exactly(104)]
History = Annotated[list[u64], Exactly(52)]


@account
class Escrow:
    mint: Address
    safe: Address  # with the locked tokens and the income
    started_at: i64
    week: u64  # everything below is up to date for this week
    active: u64  # tokens in locks that count
    power: u128  # sum of tokens * weeks that are left
    joining: u64  # they count from the next week on
    joining_power: u128
    ending: Weeks  # tokens by the week in which their lock ends
    powers: Annotated[list[u128], Exactly(52)]  # of the last weeks
    income: History
    unclaimed: History

    def seeds(self) -> tuple[Seed, ...]:
        return ("escrow", self.mint)

    @property
    def this_week(self) -> u64:
        return u64((now() - self.started_at) // WEEK)

    def next_week(self) -> None:
        self.week += 1
        self.power -= u128(self.active)  # each token counts one week less
        self.active -= self.ending[self.week % MAX_WEEKS]
        self.ending[self.week % MAX_WEEKS] = 0
        self.active += self.joining
        self.power += self.joining_power
        self.joining, self.joining_power = 0, 0
        place = self.week % KEPT
        # What nobody claimed for a year, and income without locks, comes again.
        rest = self.unclaimed[place]
        before = (self.week - 1) % KEPT
        if self.powers[before] == 0:
            rest += self.unclaimed[before]
            self.income[before], self.unclaimed[before] = 0, 0
        self.powers[place] = self.power
        self.income[place] = rest
        self.unclaimed[place] = rest

    def check_time(self) -> None:
        require(condition=self.week == self.this_week, message="send `update` first")


@account
class Lock:
    escrow: Address
    owner: Address
    amount: u64
    first_week: u64
    end_week: u64
    next_claim: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("lock", self.escrow, self.owner)

    def power(self, week: u64) -> u128:
        if self.first_week <= week < self.end_week:
            return u128(self.amount) * u128(self.end_week - week)
        return 0


@instruction
def create(payer: Payer, escrow: Init[Escrow], mint: Mint, safe: Mut[AnyAccount]) -> None:
    escrow.mint = mint.key
    escrow.safe = safe.key
    escrow.started_at = now()
    create_token_account(payer=payer, account=safe, owner=escrow, mint=mint)


@instruction
def update(escrow: Mut[Escrow]) -> u64:
    """Goes on by up to 20 weeks. Returns how many are left."""
    for _ in range(20):
        if escrow.week == escrow.this_week:
            break
        escrow.next_week()
    return escrow.this_week - escrow.week


@instruction
def lock(
    owner: Payer, escrow: Mut[Escrow], lock: Init[Lock], source: Mut[TokenAccount], safe: Mut[TokenAccount],
    amount: u64, weeks: u64,
) -> None:
    require(condition=escrow.safe == safe.key, message="wrong safe")
    require(condition=amount > 0 and 1 <= weeks < MAX_WEEKS, message="some tokens, for 1 to 103 weeks")
    escrow.check_time()
    lock.escrow = address_of(escrow)
    lock.owner = owner.key
    lock.amount = amount
    lock.first_week = escrow.week + 1
    lock.end_week = lock.first_week + weeks
    lock.next_claim = lock.first_week
    escrow.joining += amount
    escrow.joining_power += lock.power(lock.first_week)
    escrow.ending[lock.end_week % MAX_WEEKS] += amount
    transfer_tokens(source=source, target=safe, authority=owner, amount=amount)


@instruction
def pay_income(
    payer: Signer, escrow: Mut[Escrow], source: Mut[TokenAccount], safe: Mut[TokenAccount], amount: u64,
) -> None:
    """Shared by the locks that count in this week."""
    require(condition=escrow.safe == safe.key, message="wrong safe")
    escrow.check_time()
    escrow.income[escrow.week % KEPT] += amount
    escrow.unclaimed[escrow.week % KEPT] += amount
    transfer_tokens(source=source, target=safe, authority=payer, amount=amount)


@instruction
def claim(
    owner: Signer, escrow: Mut[Escrow], lock: Mut[Lock], safe: Mut[TokenAccount], target: Mut[TokenAccount],
) -> u64:
    """The income of all weeks that are over. Weeks older than a year are lost."""
    require(condition=lock.owner == owner.key and lock.escrow == address_of(escrow), message="not your lock")
    require(condition=escrow.safe == safe.key, message="wrong safe")
    escrow.check_time()
    oldest = escrow.week + 1 - KEPT if escrow.week >= KEPT else 0
    total: u64 = 0
    for week in range(max(lock.next_claim, oldest), min(escrow.week, lock.end_week)):
        place = week % KEPT
        if escrow.powers[place] > 0:
            part = u64(mul_div(a=u128(escrow.income[place]), b=lock.power(week), divisor=escrow.powers[place]))
            escrow.unclaimed[place] -= part
            total += part
    lock.next_claim = max(lock.next_claim, escrow.week)
    transfer_tokens(source=safe, target=target, authority=escrow, amount=total)
    return total


@instruction
def unlock(
    owner: Mut[Signer], escrow: Mut[Escrow], lock: Mut[Lock], safe: Mut[TokenAccount], target: Mut[TokenAccount],
) -> None:
    """Claim the income before; this deletes the lock."""
    require(condition=lock.owner == owner.key and lock.escrow == address_of(escrow), message="not your lock")
    require(condition=escrow.safe == safe.key, message="wrong safe")
    escrow.check_time()
    require(condition=escrow.week >= lock.end_week, message="still locked")
    require(condition=lock.next_claim >= lock.end_week, message="claim the income first")
    transfer_tokens(source=safe, target=target, authority=escrow, amount=lock.amount)
    close_account(account=lock, target=owner)
