//! What Solana provides without an account: time, rent, hashes, returned
//! values.

use crate::errors::{code, ensure, err};
use crate::values::{Reader, Value};
use pinocchio::{
    address::Address,
    error::ProgramError,
    sysvars::{clock::Clock, rent::Rent, Sysvar},
};

/// `now()`: Unix time in seconds, as estimated by the validators.
#[inline(always)]
pub fn now() -> Result<i64, ProgramError> {
    Ok(Clock::get()?.unix_timestamp)
}

#[inline(always)]
pub fn current_slot() -> Result<u64, ProgramError> {
    Ok(Clock::get()?.slot)
}

#[inline(always)]
pub fn current_epoch() -> Result<u64, ProgramError> {
    Ok(Clock::get()?.epoch)
}

/// `minimum_balance(size)`: the lamports an account of `size` bytes must hold.
#[inline(always)]
pub fn minimum_balance(size: u64) -> Result<u64, ProgramError> {
    Rent::get()?.try_minimum_balance(size as usize)
}

macro_rules! hash {
    ($name:ident, $syscall:ident) => {
        #[inline(always)]
        pub fn $name(data: &[u8]) -> [u8; 32] {
            #[allow(unused_mut)]
            let mut hash = [0u8; 32];
            #[cfg(any(target_os = "solana", target_arch = "bpf"))]
            // SAFETY: the system call reads an array of one slice and writes 32 bytes.
            unsafe {
                pinocchio::syscalls::$syscall([data].as_ptr() as *const u8, 1, hash.as_mut_ptr());
            }
            #[cfg(not(any(target_os = "solana", target_arch = "bpf")))]
            let _ = data;
            hash
        }
    };
}
hash!(sha256, sol_sha256);
hash!(keccak256, sol_keccak256);

/// Sets the value an instruction returns.
#[inline(always)]
pub fn return_value(data: &[u8]) {
    #[cfg(any(target_os = "solana", target_arch = "bpf"))]
    // SAFETY: the pointer and length describe `data`.
    unsafe {
        pinocchio::syscalls::sol_set_return_data(data.as_ptr(), data.len() as u64)
    }
    #[cfg(not(any(target_os = "solana", target_arch = "bpf")))]
    let _ = data;
}

/// `returned_value(program, T)`: what `program` returned from the last call.
#[inline(always)]
pub fn returned_value<T: Value, const N: usize>(program: &Address) -> Result<T, ProgramError> {
    #[allow(unused_mut)]
    let (mut data, mut caller, mut length) = ([0u8; N], [0u8; 32], 0usize);
    #[cfg(any(target_os = "solana", target_arch = "bpf"))]
    // SAFETY: the system call writes at most `N` and 32 bytes.
    unsafe {
        length = pinocchio::syscalls::sol_get_return_data(data.as_mut_ptr(), N as u64, caller.as_mut_ptr()) as usize;
    }
    ensure(&caller[..] == program.as_ref(), code::NO_RETURNED_VALUE)?;
    let mut reader = Reader::new(data.get(..length).ok_or(err(code::NO_RETURNED_VALUE))?);
    T::read(&mut reader).ok_or(err(code::NO_RETURNED_VALUE))
}
