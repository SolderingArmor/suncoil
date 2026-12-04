//! Reference counter program, written by hand in the style Suncoil's Rust
//! back end would generate. Behaviour is specified in ../SPEC.md and tested
//! by ../tests/test_counter.py.
//!
//! Equivalent Suncoil source:
//!
//! ```python
//! @account
//! class Counter:
//!     authority: Address
//!     count: u64
//!     bump: u8
//!
//! @instruction
//! def initialize(authority: Signer, counter: Init[Pda[Counter, "counter", authority]]) -> None:
//!     counter.authority = authority.key
//!
//! @instruction
//! def increment(authority: Signer, counter: Mut[Pda[Counter, "counter", authority]], amount: u64) -> None:
//!     counter.count += amount
//! ```
#![no_std]

use pinocchio::{
    address::Address,
    cpi::{Seed, Signer},
    error::ProgramError,
    no_allocator, nostd_panic_handler, program_entrypoint, AccountView, ProgramResult,
};
use pinocchio_system::instructions::CreateAccount;

program_entrypoint!(process_instruction);
no_allocator!();
nostd_panic_handler!();

// ---- Layout (Anchor-compatible) -------------------------------------------

const COUNTER_DISC: [u8; 8] = [255, 176, 4, 245, 188, 253, 124, 25]; // sha256("account:Counter")[:8]
const IX_INITIALIZE: [u8; 8] = [175, 175, 109, 31, 13, 152, 155, 237]; // sha256("global:initialize")[:8]
const IX_INCREMENT: [u8; 8] = [11, 18, 104, 9, 104, 174, 59, 33]; // sha256("global:increment")[:8]

const OFF_AUTHORITY: usize = 8;
const OFF_COUNT: usize = 40;
const OFF_BUMP: usize = 48;
const COUNTER_SIZE: usize = 49;

const SEED_COUNTER: &[u8] = b"counter";
const SYSTEM_PROGRAM_ID: Address = Address::new_from_array([0; 32]);

// ---- Errors (Anchor error codes) ------------------------------------------

#[repr(u32)]
enum Error {
    InstructionFallbackNotFound = 101,
    InstructionDidNotDeserialize = 102,
    ConstraintMut = 2000,
    ConstraintSigner = 2002,
    ConstraintSeeds = 2006,
    AccountDiscriminatorMismatch = 3002,
    AccountDidNotDeserialize = 3003,
    AccountOwnedByWrongProgram = 3007,
    InvalidProgramId = 3008,
    AccountNotSystemOwned = 3011,
    NotEnoughAccountKeys = 3005,
    Overflow = 6000, // first user error code
}

impl From<Error> for ProgramError {
    #[inline(always)]
    fn from(e: Error) -> Self {
        ProgramError::Custom(e as u32)
    }
}

#[inline(always)]
fn require(cond: bool, e: Error) -> ProgramResult {
    if cond {
        Ok(())
    } else {
        Err(e.into())
    }
}

// ---- Dispatch -------------------------------------------------------------

pub fn process_instruction(
    program_id: &Address,
    accounts: &mut [AccountView],
    data: &[u8],
) -> ProgramResult {
    require(data.len() >= 8, Error::InstructionFallbackNotFound)?;
    let (disc, args) = data.split_at(8);
    if disc == IX_INITIALIZE {
        initialize(program_id, accounts, args)
    } else if disc == IX_INCREMENT {
        increment(program_id, accounts, args)
    } else {
        Err(Error::InstructionFallbackNotFound.into())
    }
}

// ---- initialize(authority: Signer, counter: Init[Pda[Counter, "counter", authority]]) ----

#[inline(never)]
fn initialize(program_id: &Address, accounts: &mut [AccountView], args: &[u8]) -> ProgramResult {
    require(args.is_empty(), Error::InstructionDidNotDeserialize)?;
    let [authority, counter, system_program, ..] = accounts else {
        return Err(Error::NotEnoughAccountKeys.into());
    };

    // authority: Signer (also pays rent, so writable)
    require(authority.is_signer(), Error::ConstraintSigner)?;
    require(authority.is_writable(), Error::ConstraintMut)?;
    // counter: Init[...]
    require(counter.is_writable(), Error::ConstraintMut)?;
    require(counter.owned_by(&SYSTEM_PROGRAM_ID), Error::AccountNotSystemOwned)?;
    // Pda[...]: canonical bump
    let (expected, bump) =
        Address::find_program_address(&[SEED_COUNTER, authority.address().as_ref()], program_id);
    require(counter.address() == &expected, Error::ConstraintSeeds)?;
    // system program
    require(system_program.address() == &SYSTEM_PROGRAM_ID, Error::InvalidProgramId)?;

    let bump_seed = [bump];
    let seeds = [
        Seed::from(SEED_COUNTER),
        Seed::from(authority.address().as_ref()),
        Seed::from(&bump_seed),
    ];
    CreateAccount::with_minimum_balance(authority, counter, COUNTER_SIZE as u64, program_id, None)?
        .invoke_signed(&[Signer::from(&seeds)])?;

    let mut d = counter.try_borrow_mut()?;
    d[..8].copy_from_slice(&COUNTER_DISC);
    d[OFF_AUTHORITY..OFF_COUNT].copy_from_slice(authority.address().as_ref());
    d[OFF_COUNT..OFF_BUMP].copy_from_slice(&0u64.to_le_bytes());
    d[OFF_BUMP] = bump;
    Ok(())
}

// ---- increment(authority: Signer, counter: Mut[Pda[...]], amount: u64) ----

#[inline(never)]
fn increment(program_id: &Address, accounts: &mut [AccountView], args: &[u8]) -> ProgramResult {
    let amount: [u8; 8] = args
        .try_into()
        .map_err(|_| ProgramError::from(Error::InstructionDidNotDeserialize))?;
    let amount = u64::from_le_bytes(amount);
    let [authority, counter, ..] = accounts else {
        return Err(Error::NotEnoughAccountKeys.into());
    };

    require(authority.is_signer(), Error::ConstraintSigner)?;
    require(counter.is_writable(), Error::ConstraintMut)?;
    require(counter.owned_by(program_id), Error::AccountOwnedByWrongProgram)?;
    require(counter.data_len() == COUNTER_SIZE, Error::AccountDidNotDeserialize)?;
    let counter_address = *counter.address();

    let mut d = counter.try_borrow_mut()?;
    require(d[..8] == COUNTER_DISC, Error::AccountDiscriminatorMismatch)?;
    // Pda[...]: stored canonical bump, set at init by this program.
    let expected = Address::derive_address(
        &[SEED_COUNTER, authority.address().as_ref()],
        Some(d[OFF_BUMP]),
        program_id,
    );
    require(counter_address == expected, Error::ConstraintSeeds)?;

    let count = u64::from_le_bytes(d[OFF_COUNT..OFF_BUMP].try_into().unwrap());
    let count = count.checked_add(amount).ok_or(ProgramError::from(Error::Overflow))?;
    d[OFF_COUNT..OFF_BUMP].copy_from_slice(&count.to_le_bytes());
    Ok(())
}
