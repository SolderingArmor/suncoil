"""SOL that leaves only after a delay, watched by a guardian.

The owner asks for a payment and can make it once the delay is over. Until
then the guardian can freeze the vault, which also deletes the request. Only
the owner and the guardian together can unfreeze it."""

from suncoil import (
    Address, AnyAccount, Init, Mut, Payer, Seed, Signer, account, i64, instruction, now, require, transfer_lamports, u64,
)

NOBODY: Address = Address("11111111111111111111111111111111")  # 32 zero bytes


@account
class Vault:
    creator: Address
    id: u64
    owner: Address
    pending_owner: Address  # NOBODY if there is no proposal
    guardian: Address  # never the owner
    delay: i64  # seconds
    frozen: bool
    balance: u64  # lamports that were deposited, without the rent
    request_amount: u64  # 0 if there is no request
    request_to: Address
    request_ready_at: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("vault", self.creator, self.id)

    def check_owner(self, signer: Address) -> None:
        require(self.owner == signer, "not the owner of this vault")

    def check_guardian(self, signer: Address) -> None:
        require(self.guardian == signer, "not the guardian of this vault")

    def check_not_frozen(self) -> None:
        require(not self.frozen, "the vault is frozen")

    def delete_request(self) -> None:
        self.request_amount = 0
        self.request_to = NOBODY
        self.request_ready_at = 0


@instruction
def create(creator: Payer, guardian: AnyAccount, vault: Init[Vault], id: u64, delay: i64) -> None:
    """The creator is the first owner."""
    require(delay >= 0, "the delay is negative")
    require(guardian.key != creator.key, "the guardian has to be somebody else")
    vault.creator = creator.key
    vault.id = id
    vault.owner = creator.key
    vault.guardian = guardian.key
    vault.delay = delay


@instruction
def deposit(payer: Mut[Signer], vault: Mut[Vault], amount: u64) -> None:
    """Anybody can do this, also while the vault is frozen."""
    require(amount > 0, "the amount is zero")
    transfer_lamports(source=payer, target=vault, amount=amount)
    vault.balance += amount


@instruction
def request(owner: Signer, vault: Mut[Vault], amount: u64, to: Address) -> None:
    """Replaces an earlier request, and the delay starts again."""
    vault.check_owner(owner.key)
    vault.check_not_frozen()
    require(amount > 0, "the amount is zero")
    vault.request_amount = amount
    vault.request_to = to
    vault.request_ready_at = now() + vault.delay


@instruction
def execute(owner: Signer, to: Mut[AnyAccount], vault: Mut[Vault]) -> None:
    vault.check_owner(owner.key)
    vault.check_not_frozen()
    amount = vault.request_amount
    require(amount > 0, "there is no request")
    require(vault.request_to == to.key, "the request pays somebody else")
    require(now() >= vault.request_ready_at, "the delay is not over")
    require(amount <= vault.balance, "not enough in the vault")
    vault.delete_request()
    vault.balance -= amount
    transfer_lamports(source=vault, target=to, amount=amount)


@instruction
def freeze(guardian: Signer, vault: Mut[Vault]) -> None:
    vault.check_guardian(guardian.key)
    vault.frozen = True
    vault.delete_request()


@instruction
def unfreeze(owner: Signer, guardian: Signer, vault: Mut[Vault]) -> None:
    vault.check_owner(owner.key)
    vault.check_guardian(guardian.key)
    vault.frozen = False


@instruction
def propose_owner(owner: Signer, vault: Mut[Vault], new_owner: Address) -> None:
    """Replaces an earlier proposal; NOBODY takes it back."""
    vault.check_owner(owner.key)
    if new_owner != NOBODY:
        require(new_owner != vault.guardian, "the guardian cannot become the owner")
    vault.pending_owner = new_owner


@instruction
def accept_owner(new_owner: Signer, vault: Mut[Vault]) -> None:
    """Nobody can sign for NOBODY, so this needs a proposal."""
    require(vault.pending_owner == new_owner.key, "you are not the proposed owner")
    vault.owner = new_owner.key
    vault.pending_owner = NOBODY
    vault.delete_request()
