"""A wallet for people without SOL. The owner signs messages, and anybody
can send them and gets a fee from the wallet. An app can get a key of its own,
with a limit and an end. If the owner loses their key, a guardian can replace
it after some days, unless the owner objects."""

from suncoil import (
    Address, Init, Mut, Payer, Seed, Signer, Transaction, Wallet, account, address_of, i64, instruction, now, require,
    transfer_lamports, u8, u64,
)

RECOVERY_TIME: i64 = 3 * 24 * 60 * 60
# The first byte of a message, so one kind can never be read as another one.
SEND: u8 = 1
ALLOW: u8 = 2
STOP: u8 = 3


@account
class SmartWallet:
    """Holds the SOL itself: send some to its address."""

    first_owner: Address
    owner: Address
    guardian: Address
    messages: u64  # used so far; each one is valid once
    app: Address | None
    app_limit: u64
    app_until: i64
    next_owner: Address | None
    next_owner_from: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("wallet", self.first_owner)

    def use_message(self, is_signed: bool, valid_until: i64) -> None:
        require(condition=is_signed, message="the owner did not sign this")
        require(condition=now() <= valid_until, message="this message is too old")
        self.messages += 1


@instruction
def create(payer: Payer, wallet: Init[SmartWallet], first_owner: Address, guardian: Address) -> None:
    wallet.first_owner = first_owner
    wallet.owner = first_owner
    wallet.guardian = guardian


@instruction
def send(
    sender: Mut[Signer], wallet: Mut[SmartWallet], target: Mut[Wallet], transaction: Transaction, amount: u64, fee: u64,
    valid_until: i64,
) -> None:
    """The signature check of Solana's Ed25519 program comes right before."""
    check = transaction.instructions[transaction.current_index - 1]
    is_signed = check.verifies(wallet.owner, SEND, address_of(wallet), wallet.messages, target.key, amount, fee, valid_until)
    wallet.use_message(is_signed=is_signed, valid_until=valid_until)
    transfer_lamports(source=wallet, target=target, amount=amount)
    transfer_lamports(source=wallet, target=sender, amount=fee)


@instruction
def allow_app(
    sender: Mut[Signer], wallet: Mut[SmartWallet], transaction: Transaction, app: Address, limit: u64, app_until: i64,
    fee: u64, valid_until: i64,
) -> None:
    """With a limit of 0, this stops an app."""
    check = transaction.instructions[transaction.current_index - 1]
    is_signed = check.verifies(
        wallet.owner, ALLOW, address_of(wallet), wallet.messages, app, limit, app_until, fee, valid_until)
    wallet.use_message(is_signed=is_signed, valid_until=valid_until)
    wallet.app = app
    wallet.app_limit = limit
    wallet.app_until = app_until
    transfer_lamports(source=wallet, target=sender, amount=fee)


@instruction
def send_as_app(app: Signer, wallet: Mut[SmartWallet], target: Mut[Wallet], amount: u64) -> None:
    require(condition=wallet.app == app.key, message="not the app of this wallet")
    require(condition=now() <= wallet.app_until, message="the time of this app is over")
    require(condition=amount <= wallet.app_limit, message="more than the app may send")
    wallet.app_limit -= amount
    transfer_lamports(source=wallet, target=target, amount=amount)


@instruction
def start_recovery(guardian: Signer, wallet: Mut[SmartWallet], next_owner: Address) -> None:
    require(condition=wallet.guardian == guardian.key, message="not the guardian")
    wallet.next_owner = next_owner
    wallet.next_owner_from = now() + RECOVERY_TIME


@instruction
def stop_recovery(sender: Signer, wallet: Mut[SmartWallet], transaction: Transaction, valid_until: i64) -> None:
    """The owner still has the key, and stops the guardian."""
    check = transaction.instructions[transaction.current_index - 1]
    is_signed = check.verifies(wallet.owner, STOP, address_of(wallet), wallet.messages, valid_until)
    wallet.use_message(is_signed=is_signed, valid_until=valid_until)
    wallet.next_owner = None


@instruction
def finish_recovery(wallet: Mut[SmartWallet]) -> None:
    if wallet.next_owner is None:
        raise ValueError("no recovery has started")
    require(condition=now() >= wallet.next_owner_from, message="too early")
    wallet.owner = wallet.next_owner
    wallet.next_owner = None
    wallet.app = None
