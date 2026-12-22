//! Checked integer arithmetic with Python semantics.

use crate::errors::{code, err};
use pinocchio::error::ProgramError;

#[inline(always)]
fn overflow() -> ProgramError {
    ProgramError::ArithmeticOverflow
}

/// Checked integer operations with Python semantics: `py_floordiv` rounds
/// towards negative infinity and `py_mod` takes the sign of the divisor.
/// Overflow, underflow and division by zero return `ArithmeticOverflow`.
pub trait Int: Sized + Copy {
    fn py_add(self, o: Self) -> Result<Self, ProgramError>;
    fn py_sub(self, o: Self) -> Result<Self, ProgramError>;
    fn py_mul(self, o: Self) -> Result<Self, ProgramError>;
    fn py_floordiv(self, o: Self) -> Result<Self, ProgramError>;
    fn py_mod(self, o: Self) -> Result<Self, ProgramError>;
}

macro_rules! common_ops {
    ($t:ty) => {
        #[inline(always)]
        fn py_add(self, o: $t) -> Result<$t, ProgramError> {
            self.checked_add(o).ok_or_else(overflow)
        }
        #[inline(always)]
        fn py_sub(self, o: $t) -> Result<$t, ProgramError> {
            self.checked_sub(o).ok_or_else(overflow)
        }
        #[inline(always)]
        fn py_mul(self, o: $t) -> Result<$t, ProgramError> {
            self.checked_mul(o).ok_or_else(overflow)
        }
    };
}

macro_rules! unsigned_int {
    ($($t:ty),*) => {$(
        impl Int for $t {
            common_ops!($t);
            #[inline(always)]
            fn py_floordiv(self, o: $t) -> Result<$t, ProgramError> {
                self.checked_div(o).ok_or_else(overflow)
            }
            #[inline(always)]
            fn py_mod(self, o: $t) -> Result<$t, ProgramError> {
                self.checked_rem(o).ok_or_else(overflow)
            }
        }
    )*};
}
unsigned_int!(u8, u16, u32, u64, u128);

macro_rules! signed_int {
    ($($t:ty),*) => {$(
        impl Int for $t {
            common_ops!($t);
            #[inline(always)]
            fn py_floordiv(self, o: $t) -> Result<$t, ProgramError> {
                // None for o == 0 and for MIN // -1 (the result does not fit).
                let q = self.checked_div(o).ok_or_else(overflow)?;
                // Truncation rounded towards zero; Python rounds down. The
                // adjustment only applies when q <= 0, so it cannot overflow.
                if self.wrapping_rem(o) != 0 && ((self < 0) != (o < 0)) {
                    Ok(q - 1)
                } else {
                    Ok(q)
                }
            }
            #[inline(always)]
            fn py_mod(self, o: $t) -> Result<$t, ProgramError> {
                if o == 0 {
                    return Err(overflow());
                }
                // wrapping_rem gives 0 for MIN % -1, as Python does.
                let r = self.wrapping_rem(o);
                if r != 0 && ((r < 0) != (o < 0)) {
                    Ok(r + o)
                } else {
                    Ok(r)
                }
            }
        }
    )*};
}
signed_int!(i8, i16, i32, i64, i128);

/// Checked negation, for signed types.
pub trait SignedInt: Int {
    fn py_neg(self) -> Result<Self, ProgramError>;
}

macro_rules! signed_neg {
    ($($t:ty),*) => {$(
        impl SignedInt for $t {
            #[inline(always)]
            fn py_neg(self) -> Result<$t, ProgramError> {
                self.checked_neg().ok_or_else(overflow)
            }
        }
    )*};
}
signed_neg!(i8, i16, i32, i64, i128);

/// Checked conversion between integer types, e.g. `u64(x)` in Suncoil.
#[inline(always)]
pub fn convert<F, T: TryFrom<F>>(v: F) -> Result<T, ProgramError> {
    T::try_from(v).map_err(|_| err(code::INVALID_NUMERIC_CONVERSION))
}

/// `abs(x)` in Suncoil; `abs` of the smallest value overflows.
#[inline(always)]
pub fn abs<T: SignedInt + PartialOrd + Default>(v: T) -> Result<T, ProgramError> {
    if v < T::default() {
        v.py_neg()
    } else {
        Ok(v)
    }
}

/// Python's `**`, `<<`, `>>` and wrapping arithmetic. The right operand of a
/// power or shift is a `u32`.
pub trait Bits: Int {
    fn py_pow(self, exponent: u32) -> Result<Self, ProgramError>;
    /// Fails if a bit is lost, as `x * 2 ** n` would.
    fn py_shl(self, count: u32) -> Result<Self, ProgramError>;
    /// Rounds towards negative infinity, as `x // 2 ** n`.
    fn py_shr(self, count: u32) -> Self;
    fn wrapping_add(self, o: Self) -> Self;
    fn wrapping_sub(self, o: Self) -> Self;
    fn wrapping_mul(self, o: Self) -> Self;
}

macro_rules! bits {
    ($($t:ty),*) => {$(
        impl Bits for $t {
            #[inline(always)]
            fn py_pow(self, exponent: u32) -> Result<$t, ProgramError> {
                self.checked_pow(exponent).ok_or_else(overflow)
            }
            #[inline(always)]
            fn py_shl(self, count: u32) -> Result<$t, ProgramError> {
                if self == 0 {
                    return Ok(0);
                }
                let shifted = self.checked_shl(count).ok_or_else(overflow)?;
                if shifted >> count == self { Ok(shifted) } else { Err(overflow()) }
            }
            #[inline(always)]
            fn py_shr(self, count: u32) -> $t {
                // After all bits are gone, the sign is left.
                self >> count.min(<$t>::BITS - 1) >> (count >= <$t>::BITS) as u32
            }
            #[inline(always)]
            fn wrapping_add(self, o: $t) -> $t {
                <$t>::wrapping_add(self, o)
            }
            #[inline(always)]
            fn wrapping_sub(self, o: $t) -> $t {
                <$t>::wrapping_sub(self, o)
            }
            #[inline(always)]
            fn wrapping_mul(self, o: $t) -> $t {
                <$t>::wrapping_mul(self, o)
            }
        }
    )*};
}
bits!(u8, u16, u32, u64, u128, i8, i16, i32, i64, i128);
