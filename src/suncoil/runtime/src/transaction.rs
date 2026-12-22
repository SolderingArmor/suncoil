//! The instructions of the running transaction, from the Instructions sysvar.
//!
//! Its data: the number of instructions (u16), where each one starts (u16
//! each), the instructions, and the index of the running one (u16). An
//! instruction is: the number of its accounts (u16), for each account a byte
//! of flags and its address, the address of the program, the length of the
//! data (u16), and the data.
//!
//! The compiler checks the address of the sysvar before it calls these
//! functions. An index is a number of an instruction, from 0.

use crate::accounts::read as read_account;
use crate::errors::{code, ensure, err};
use crate::values::{Reader, Value};
use pinocchio::{address::Address, error::ProgramError, AccountView};

const ACCOUNT_SIZE: u64 = 33;
const ED25519_PROGRAM: Address = Address::new_from_array([
    3, 125, 70, 214, 124, 147, 251, 190, 18, 249, 66, 143, 131, 141, 64, 255, 5, 112, 116, 73, 39, 244, 138, 100, 252,
    202, 112, 68, 128, 0, 0, 0,
]);

#[inline(always)]
fn number(a: &AccountView, offset: u64) -> Result<u64, ProgramError> {
    Ok(read_account::<u16>(a, offset)? as u64)
}

/// `len(transaction.instructions)`
#[inline(always)]
pub fn count(a: &AccountView) -> Result<u64, ProgramError> {
    number(a, 0)
}

/// `transaction.current_index`
#[inline(always)]
pub fn current_index(a: &AccountView) -> Result<u64, ProgramError> {
    number(a, a.data_len() as u64 - 2)
}

/// `transaction.instructions[index]`: the index, if there is such an
/// instruction.
#[inline(always)]
pub fn at(a: &AccountView, index: u64) -> Result<u64, ProgramError> {
    ensure(index < count(a)?, code::INDEX_OUT_OF_RANGE)?;
    Ok(index)
}

/// `transaction.instructions[-back]`
#[inline(always)]
pub fn from_end(a: &AccountView, back: u64) -> Result<u64, ProgramError> {
    count(a)?.checked_sub(back).ok_or(err(code::INDEX_OUT_OF_RANGE))
}

/// Where an instruction starts. `index` is less than `count`.
#[inline(always)]
fn start(a: &AccountView, index: u64) -> Result<u64, ProgramError> {
    number(a, 2 + 2 * index)
}

/// Where the address of the called program is; the data follows it.
#[inline(always)]
fn program_offset(a: &AccountView, index: u64) -> Result<u64, ProgramError> {
    let start = start(a, index)?;
    Ok(start + 2 + ACCOUNT_SIZE * number(a, start)?)
}

/// `instruction.program`
#[inline(never)]
pub fn program(a: &AccountView, index: u64) -> Result<Address, ProgramError> {
    read_account(a, program_offset(a, index)?)
}

/// `len(instruction.accounts)`
#[inline(never)]
pub fn account_count(a: &AccountView, index: u64) -> Result<u64, ProgramError> {
    number(a, start(a, index)?)
}

/// `instruction.accounts[position]`
#[inline(never)]
pub fn account(a: &AccountView, index: u64, position: u64) -> Result<Address, ProgramError> {
    ensure(position < account_count(a, index)?, code::INDEX_OUT_OF_RANGE)?;
    read_account(a, start(a, index)? + 2 + ACCOUNT_SIZE * position + 1)
}

/// `data_size(instruction)`
#[inline(never)]
pub fn data_size(a: &AccountView, index: u64) -> Result<u64, ProgramError> {
    number(a, program_offset(a, index)? + 32)
}

/// Gives `f` the data of an instruction, and nothing after it.
#[inline(always)]
fn with_data<R>(a: &AccountView, index: u64, f: impl FnOnce(&[u8]) -> R) -> Result<R, ProgramError> {
    let from = program_offset(a, index)? as usize + 34;
    let to = from + data_size(a, index)? as usize;
    let data = a.try_borrow()?;
    Ok(f(data.get(from..to).ok_or(err(code::OUTSIDE_ACCOUNT_DATA))?))
}

/// `read(instruction, offset, T)`
#[inline(always)]
pub fn read<T: Value>(a: &AccountView, index: u64, offset: u64) -> Result<T, ProgramError> {
    let value = with_data(a, index, |data| {
        let rest = usize::try_from(offset).ok().and_then(|start| data.get(start..))?;
        T::read(&mut Reader::new(rest))
    })?;
    value.ok_or(err(code::OUTSIDE_ACCOUNT_DATA))
}

/// `instruction.calls(function, name=address)`: an instruction of this
/// program, with these accounts at these positions.
#[inline(never)]
pub fn calls(
    a: &AccountView,
    index: u64,
    program_id: &Address,
    discriminator: &[u8],
    accounts: &[(u64, Address)],
) -> Result<bool, ProgramError> {
    if program(a, index)? != *program_id || !with_data(a, index, |data| data.starts_with(discriminator))? {
        return Ok(false);
    }
    let given = account_count(a, index)?;
    for (position, address) in accounts {
        if *position >= given || account(a, index, *position)? != *address {
            return Ok(false);
        }
    }
    Ok(true)
}

/// `instruction.verifies(signer, message)`: a call of the Ed25519 program
/// with one signature, whose parts are all in the instruction itself, at the
/// usual places. Anything else could check a signature of other data.
#[inline(never)]
pub fn verifies(a: &AccountView, index: u64, signer: &Address, message: &[u8]) -> Result<bool, ProgramError> {
    if program(a, index)? != ED25519_PROGRAM {
        return Ok(false);
    }
    let [low, high] = (message.len() as u16).to_le_bytes();
    // One signature, a zero byte, then: where the signature is, the address,
    // the message and its size. 0xffff means "in this instruction".
    let head = [1, 0, 48, 0, 0xff, 0xff, 16, 0, 0xff, 0xff, 112, 0, low, high, 0xff, 0xff];
    with_data(a, index, |data| {
        data.len() == 112 + message.len()
            && data[..16] == head
            && data[16..48] == signer.as_array()[..]
            && data[112..] == *message
    })
}
