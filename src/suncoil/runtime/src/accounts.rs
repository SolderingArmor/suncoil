//! Account checks, creation, lamports and closing.

use crate::errors::{code, ensure, err};
use crate::memory::hold;
use crate::values::{Reader, Value, Writer};
use pinocchio::{
    address::Address,
    cpi::{invoke_signed, Seed, Signer},
    error::ProgramError,
    instruction::{InstructionAccount, InstructionView},
    sysvars::{rent::Rent, Sysvar},
    AccountView, ProgramResult,
};

pub const SYSTEM_PROGRAM_ID: Address = Address::new_from_array([0; 32]);

/// An optional account is there unless the program's own address is in its
/// place, as in Anchor.
#[inline(always)]
pub fn is_given(a: &AccountView, program_id: &Address) -> bool {
    a.address() != program_id
}

#[inline(always)]
pub fn check_signer(a: &AccountView) -> ProgramResult {
    ensure(a.is_signer(), code::CONSTRAINT_SIGNER)
}

#[inline(always)]
pub fn check_writable(a: &AccountView) -> ProgramResult {
    ensure(a.is_writable(), code::CONSTRAINT_MUT)
}

#[inline(always)]
pub fn check_system_owned(a: &AccountView) -> ProgramResult {
    ensure(a.owned_by(&SYSTEM_PROGRAM_ID), code::ACCOUNT_NOT_SYSTEM_OWNED)
}

#[inline(always)]
pub fn check_system_program(a: &AccountView) -> ProgramResult {
    ensure(a.address() == &SYSTEM_PROGRAM_ID, code::INVALID_PROGRAM_ID)
}

/// Two account parameters must not be the same account when either is
/// written: each is loaded into its own copy, so writes through one would be
/// invisible to (or overwritten by) the other.
#[inline(always)]
pub fn check_distinct(a: &AccountView, b: &AccountView) -> ProgramResult {
    ensure(a.address() != b.address(), code::CONSTRAINT_DUPLICATE_MUTABLE_ACCOUNT)
}

/// `Annotated[Program, At(address)]`
#[inline(always)]
pub fn check_address(a: &AccountView, expected: &Address) -> ProgramResult {
    ensure(a.address() == expected, code::CONSTRAINT_ADDRESS)
}

/// The accounts passed on with `*rest` must not include one whose data this
/// instruction holds and may have changed.
#[inline(always)]
pub fn check_not_in(a: &AccountView, rest: &[AccountView]) -> ProgramResult {
    rest.iter().try_for_each(|other| check_distinct(a, other))
}

#[inline(always)]
pub fn check_executable(a: &AccountView) -> ProgramResult {
    ensure(a.executable(), code::INVALID_PROGRAM_ID)
}

/// Checks that `a` holds an account of the expected type (owner, exact size,
/// discriminator) and decodes it. `T::SIZE` does not include the discriminator.
#[inline(always)]
pub fn load<T: Value + 'static>(
    a: &AccountView,
    program_id: &Address,
    discriminator: &[u8; 8],
) -> Result<&'static mut T, ProgramError> {
    let value = hold::<T>()?;
    load_into(a, program_id, discriminator, value)?;
    Ok(value)
}

/// Like `load`, into a value that is `T::ZERO`.
#[inline(always)]
fn load_into<T: Value>(
    a: &AccountView,
    program_id: &Address,
    discriminator: &[u8; 8],
    value: &mut T,
) -> ProgramResult {
    ensure(a.owned_by(program_id), code::ACCOUNT_OWNED_BY_WRONG_PROGRAM)?;
    let data = a.try_borrow()?;
    ensure(data.starts_with(discriminator), code::ACCOUNT_DISCRIMINATOR_MISMATCH)?;
    ensure(data.len() == 8 + T::SIZE, code::ACCOUNT_DID_NOT_DESERIALIZE)?;
    value.fill(&mut Reader::own(&data[8..])).ok_or(err(code::ACCOUNT_DID_NOT_DESERIALIZE))
}

/// Decodes an account again after a call that may have changed it.
#[inline(always)]
pub fn reload<T: Value>(
    a: &AccountView,
    program_id: &Address,
    discriminator: &[u8; 8],
    value: &mut T,
) -> ProgramResult {
    *value = T::ZERO;
    load_into(a, program_id, discriminator, value)
}

/// Writes an account back.
#[inline(always)]
pub fn store<T: Value>(a: &mut AccountView, discriminator: &[u8; 8], value: &T) -> ProgramResult {
    let mut data = a.try_borrow_mut()?;
    ensure(data.len() == 8 + T::SIZE, code::ACCOUNT_DID_NOT_DESERIALIZE)?;
    let mut writer = Writer::new(&mut data);
    writer.bytes(discriminator);
    value.write(&mut writer);
    writer.zero_rest();
    Ok(())
}

/// `read(account, offset, T)`
#[inline(always)]
pub fn read<T: Value>(a: &AccountView, offset: u64) -> Result<T, ProgramError> {
    let data = a.try_borrow()?;
    let rest = usize::try_from(offset).ok().and_then(|start| data.get(start..));
    rest.and_then(|rest| T::read(&mut Reader::new(rest))).ok_or(err(code::OUTSIDE_ACCOUNT_DATA))
}

/// `write(account, offset, value)`
#[inline(always)]
pub fn write(a: &mut AccountView, offset: u64, bytes: &[u8]) -> ProgramResult {
    let mut data = a.try_borrow_mut()?;
    let start = usize::try_from(offset).map_err(|_| err(code::OUTSIDE_ACCOUNT_DATA))?;
    let rest = data.get_mut(start..).ok_or(err(code::OUTSIDE_ACCOUNT_DATA))?;
    rest.get_mut(..bytes.len()).ok_or(err(code::OUTSIDE_ACCOUNT_DATA))?.copy_from_slice(bytes);
    Ok(())
}

/// `resize(account, size)`: new bytes are zero.
#[inline(always)]
pub fn resize(a: &mut AccountView, size: u64) -> ProgramResult {
    use pinocchio::Resize;
    a.resize(usize::try_from(size).map_err(|_| err(code::OUTSIDE_ACCOUNT_DATA))?)
}

// ---- System Program calls ----------------------------------------------------

const CREATE_ACCOUNT: u32 = 0;
const ASSIGN: u32 = 1;
const TRANSFER: u32 = 2;
const ALLOCATE: u32 = 8;

/// System Program instruction data: a `u32` tag, then the fields.
struct SystemData {
    bytes: [u8; 52],
    length: usize,
}

impl SystemData {
    #[inline(always)]
    fn new(tag: u32) -> Self {
        SystemData { bytes: [0; 52], length: 0 }.field(&tag.to_le_bytes())
    }

    #[inline(always)]
    fn field(mut self, field: &[u8]) -> Self {
        self.bytes[self.length..self.length + field.len()].copy_from_slice(field);
        self.length += field.len();
        self
    }

    #[inline(always)]
    fn as_bytes(&self) -> &[u8] {
        &self.bytes[..self.length]
    }
}

/// `transfer_lamports(source, target, amount)` from a signer.
#[inline(always)]
pub fn transfer(source: &AccountView, target: &AccountView, amount: u64, signers: &[Signer]) -> ProgramResult {
    let data = SystemData::new(TRANSFER).field(&amount.to_le_bytes());
    let accounts =
        [InstructionAccount::writable_signer(source.address()), InstructionAccount::writable(target.address())];
    let instruction = InstructionView { program_id: &SYSTEM_PROGRAM_ID, accounts: &accounts, data: data.as_bytes() };
    let before = target.lamports();
    invoke_signed(&instruction, &[source, target], signers)?;
    note_received(target, before, amount)
}

/// Corrects the balance of `target` after a called program paid it `amount`.
///
/// Solana does not tell the caller about changes of an executable account. It still has the
/// old balance then, and Solana takes that for a withdrawal and rejects the
/// transaction. Anybody can deploy a program at the address of their wallet, and could block
/// others in this way, e.g. the winner of an auction in which they are the seller.
///
/// This cannot create lamports: Solana compares every balance with its own in the end.
#[inline(always)]
pub(crate) fn note_received(target: &AccountView, before: u64, amount: u64) -> ProgramResult {
    if target.executable() && target.lamports() == before {
        let balance = before.checked_add(amount).ok_or(ProgramError::ArithmeticOverflow)?;
        // A copy of the pointer: the balance changes in the account itself.
        let mut receiver = *target;
        receiver.set_lamports(balance);
    }
    Ok(())
}

/// Creates `account` (which must sign) with `space` bytes, rent-exempt,
/// owned by `owner`, paid by `payer`. Like Anchor, an address that already
/// holds lamports (sent by anyone, e.g. to block creation) is topped up,
/// allocated and assigned instead of failing.
#[inline(always)]
pub fn create_account(payer: &AccountView, account: &AccountView, space: usize, owner: &Address) -> ProgramResult {
    create(payer, account, account.lamports(), space, space, owner, &[])
}

/// `create_account(payer, account, size)`: an account without a class.
#[inline(never)]
pub fn create_raw(
    payer: &AccountView,
    account: &AccountView,
    size: u64,
    program_id: &Address,
    signers: &[Signer],
) -> ProgramResult {
    check_system_owned(account)?;
    let space = usize::try_from(size).map_err(|_| err(code::OUTSIDE_ACCOUNT_DATA))?;
    create(payer, account, account.lamports(), space, space, program_id, signers)
}

/// `prefunded` is the account's balance before the instruction body ran.
/// Lamports the body sent to the account are a deposit: they do not count
/// towards the rent. `rent_space` is the size that the rent is paid for: an
/// account may grow later.
#[allow(clippy::too_many_arguments)]
#[inline(always)]
pub(crate) fn create(
    payer: &AccountView,
    account: &AccountView,
    prefunded: u64,
    space: usize,
    rent_space: usize,
    owner: &Address,
    signers: &[Signer],
) -> ProgramResult {
    let rent = Rent::get()?.try_minimum_balance(rent_space)?;
    let space = (space as u64).to_le_bytes();
    if account.lamports() == 0 {
        let data = SystemData::new(CREATE_ACCOUNT).field(&rent.to_le_bytes()).field(&space).field(owner.as_ref());
        let accounts = [
            InstructionAccount::writable_signer(payer.address()),
            InstructionAccount::writable_signer(account.address()),
        ];
        let instruction =
            InstructionView { program_id: &SYSTEM_PROGRAM_ID, accounts: &accounts, data: data.as_bytes() };
        return invoke_signed(&instruction, &[payer, account], signers);
    }
    if rent > prefunded {
        transfer(payer, account, rent - prefunded, &[])?;
    }
    let accounts = [InstructionAccount::writable_signer(account.address())];
    for data in [SystemData::new(ALLOCATE).field(&space), SystemData::new(ASSIGN).field(owner.as_ref())] {
        let instruction =
            InstructionView { program_id: &SYSTEM_PROGRAM_ID, accounts: &accounts, data: data.as_bytes() };
        invoke_signed(&instruction, &[account], signers)?;
    }
    Ok(())
}

// ---- Program-derived addresses (ADR 0003) ------------------------------------

/// Creates a PDA account: `account` must be the canonical PDA of `seeds`
/// (`ConstraintSeeds` otherwise). The program signs the creation with the
/// seeds and the bump. Returns the bump, which the caller stores.
///
/// The bump search uses SHA-256 and an on-curve check per candidate, which is
/// cheaper than the `find_program_address` syscall (1500 CU per candidate).
#[inline(always)]
pub fn create_pda<const N: usize>(
    payer: &AccountView,
    account: &AccountView,
    prefunded: u64,
    space: usize,
    program_id: &Address,
    seeds: &[&[u8]; N],
) -> Result<u8, ProgramError> {
    let bump = find_bump(account, program_id, seeds)?;
    with_pda_signer(seeds, bump, |signers| create(payer, account, prefunded, space, space, program_id, signers))?;
    Ok(bump)
}

/// Checks that `account` is the PDA of `seeds` with the stored `bump`: one
/// SHA-256, no bump search (`ConstraintSeeds` otherwise).
#[inline(always)]
pub fn check_pda<const N: usize>(
    account: &AccountView,
    program_id: &Address,
    seeds: &[&[u8]; N],
    bump: u8,
) -> ProgramResult {
    let address =
        Address::try_derive_address(seeds, Some(bump), program_id).map_err(|_| err(code::CONSTRAINT_SEEDS))?;
    ensure(account.address() == &address, code::CONSTRAINT_SEEDS)
}

/// `find_address(*seeds)`: the canonical PDA of `seeds`.
#[inline(always)]
pub fn find_address<const N: usize>(program_id: &Address, seeds: &[&[u8]; N]) -> Result<Address, ProgramError> {
    let (address, _) = Address::derive_program_address(seeds, program_id).ok_or(err(code::CONSTRAINT_SEEDS))?;
    Ok(address)
}

/// The bump of `account`, which must be the canonical PDA of `seeds`.
#[inline(always)]
pub fn find_bump<const N: usize>(
    account: &AccountView,
    program_id: &Address,
    seeds: &[&[u8]; N],
) -> Result<u8, ProgramError> {
    let (address, bump) = Address::derive_program_address(seeds, program_id).ok_or(err(code::CONSTRAINT_SEEDS))?;
    ensure(account.address() == &address, code::CONSTRAINT_SEEDS)?;
    Ok(bump)
}

/// Calls `f` with the signature of the PDA of `seeds` and `bump`.
#[inline(always)]
pub fn with_pda_signer<const N: usize, R>(seeds: &[&[u8]; N], bump: u8, f: impl FnOnce(&[Signer]) -> R) -> R {
    let bump_seed = [bump];
    let signer_seeds: [Seed; 16] =
        core::array::from_fn(|i| if i < N { Seed::from(seeds[i]) } else { Seed::from(&bump_seed[..]) });
    f(&[Signer::from(&signer_seeds[..=N])])
}

// ---- Lamports of program accounts --------------------------------------------

/// `transfer_lamports(source, target, amount)` from an account of this program, which
/// must keep its rent-exempt minimum.
#[inline(always)]
pub fn withdraw(source: &mut AccountView, target: &mut AccountView, amount: u64) -> ProgramResult {
    let left = source.lamports().checked_sub(amount).ok_or(ProgramError::InsufficientFunds)?;
    let minimum = Rent::get()?.try_minimum_balance(source.data_len())?;
    ensure(left >= minimum, code::CONSTRAINT_RENT_EXEMPT)?;
    source.set_lamports(left);
    // Read after the write above, so passing one account as both is a no-op.
    let balance = target.lamports().checked_add(amount).ok_or(ProgramError::ArithmeticOverflow)?;
    target.set_lamports(balance);
    Ok(())
}

/// `close(account, target)`: sends all lamports to `target` and deletes the
/// account. It becomes an empty system account, so it cannot be revived with
/// its old data.
#[inline(always)]
pub fn close(account: &mut AccountView, target: &mut AccountView) -> ProgramResult {
    ensure(account.address() != target.address(), code::CONSTRAINT_CLOSE)?;
    let balance = target.lamports().checked_add(account.lamports()).ok_or(ProgramError::ArithmeticOverflow)?;
    target.set_lamports(balance);
    account.set_lamports(0);
    account.close()
}
