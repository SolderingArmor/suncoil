"""``Transaction``: a program looks at the instructions around it."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Max, Program, Signer, Transaction, data_size, instruction, invoke, program_id, raw, read, require,
    u8, u64,
)


@instruction
def count(transaction: Transaction) -> u64:
    result = len(transaction.instructions) * 100 + transaction.current_index
    print(result)
    return result


@instruction
def program_at(transaction: Transaction, index: u64) -> Address:
    return transaction.instructions[index].program


@instruction
def account_at(transaction: Transaction, index: u64, position: u8) -> Address:
    found = transaction.instructions[index]
    require(condition=len(found.accounts) > 0, message="no accounts")
    return found.accounts[position]


@instruction
def byte_at(transaction: Transaction, index: u64, offset: u64) -> u8:
    found = transaction.instructions[index]
    print(f"size {data_size(found)}")
    return read(account=found, offset=offset, type=u8)


@instruction
def second_to_last(transaction: Transaction) -> Address:
    return transaction.instructions[-2].program


@instruction
def marker(first: Signer, second: AnyAccount, note: Annotated[str, Max(8)], third: AnyAccount) -> None:
    print(note)


def markers(transaction: Transaction, third: Address) -> u64:
    found: u64 = 0
    for one in transaction.instructions:
        if one.calls(marker, third=third):
            found += 1
    return found


@instruction
def count_markers(transaction: Transaction, third: AnyAccount) -> u64:
    return markers(transaction=transaction, third=third.key)


@instruction
def only_directly(transaction: Transaction) -> None:
    """Refuses to be called by other programs."""
    require(condition=transaction.instructions[transaction.current_index].program == program_id(),
            message="do not call this")


@instruction
def call_it(program: Program, transaction: AnyAccount, data: Annotated[bytes, Max(8)]) -> None:
    invoke(program=program, accounts=[transaction], data=raw(data))


@instruction
def signed(transaction: Transaction, wallet: Address, price: u64, note: Annotated[str, Max(8)]) -> bool:
    return transaction.instructions[transaction.current_index - 1].verifies(wallet, "price", price, note)
