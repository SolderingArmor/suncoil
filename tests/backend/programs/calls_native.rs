//! Called from calls.py with @rust("calls_native.rs").

use suncoil_rt::ProgramError;

/// The largest integer whose square is at most `value`.
pub fn integer_root(value: u64) -> Result<u64, ProgramError> {
    if value > 1 << 40 {
        return Err(ProgramError::InvalidArgument);
    }
    Ok(value.isqrt())
}
