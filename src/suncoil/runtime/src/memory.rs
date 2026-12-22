//! Account data is held on the heap, because a function's stack frame has
//! only 4096 bytes.

use crate::errors::{code, err};
use crate::values::Value;
use pinocchio::error::ProgramError;

/// Every program starts with a heap of this size, filled with zeros.
#[cfg(any(target_os = "solana", target_arch = "bpf"))]
const HEAP_SIZE: usize = 32 * 1024;

/// A place for a value, holding `T::ZERO`, that lives until the instruction ends.
#[cfg(any(target_os = "solana", target_arch = "bpf"))]
#[inline(always)]
pub fn hold<T: Value + 'static>() -> Result<&'static mut T, ProgramError> {
    // The first 8 bytes of the heap count the bytes in use after them.
    let used = pinocchio::entrypoint::HEAP_START_ADDRESS as *mut usize;
    // SAFETY: the runtime maps the heap, writable, for this program alone;
    // generated programs have no other allocator. Each range is given out once.
    unsafe {
        let align = core::mem::align_of::<T>().max(8);
        let start = (*used + 8).next_multiple_of(align);
        let end = start + core::mem::size_of::<T>();
        if end > HEAP_SIZE {
            return Err(err(code::OUT_OF_MEMORY));
        }
        *used = end - 8;
        let place = (used as *mut u8).add(start) as *mut T;
        place.write(T::ZERO);
        Ok(&mut *place)
    }
}

/// Outside the chain there is no such heap.
#[cfg(not(any(target_os = "solana", target_arch = "bpf")))]
pub fn hold<T: Value + 'static>() -> Result<&'static mut T, ProgramError> {
    Err(err(code::OUT_OF_MEMORY))
}
