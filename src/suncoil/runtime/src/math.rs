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

/// `value`, as the divisor of the division that follows.
///
/// The code generator for BPF moves a division whose operands stay the same
/// out of a loop, even in front of the check for zero or an `if` around it:
/// for BPF, dividing by zero is harmless, but Solana aborts the program. It
/// cannot move this read, nor what depends on it.
#[inline(always)]
pub fn divisor<T: Int>(value: T) -> T {
    // SAFETY: `value` is a valid, aligned local variable.
    unsafe { core::ptr::read_volatile(&value) }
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

/// Unsigned integers with `mul_div`.
pub trait MulDiv: Sized + Copy {
    /// `self * factor // divisor` and the remainder. The product may be
    /// larger than the type.
    fn mul_div_rem(self, factor: Self, divisor: Self) -> Result<(Self, Self), ProgramError>;
    /// The next larger number, unless `remainder` is 0.
    fn round_up(self, remainder: Self) -> Result<Self, ProgramError>;
}

macro_rules! round_up {
    () => {
        #[inline(always)]
        fn round_up(self, remainder: Self) -> Result<Self, ProgramError> {
            if remainder == 0 { Ok(self) } else { self.checked_add(1).ok_or_else(overflow) }
        }
    };
}

macro_rules! mul_div {
    ($($t:ty, $wide:ty);*) => {$(
        impl MulDiv for $t {
            round_up!();
            #[inline(always)]
            fn mul_div_rem(self, factor: $t, divisor: $t) -> Result<($t, $t), ProgramError> {
                let product = self as $wide * factor as $wide;
                let quotient = product.checked_div(divisor as $wide).ok_or_else(overflow)?;
                let remainder = product - quotient * divisor as $wide;
                Ok((<$t>::try_from(quotient).map_err(|_| overflow())?, remainder as $t))
            }
        }
    )*};
}
mul_div!(u8, u32; u16, u32; u32, u64; u64, u128);

impl MulDiv for u128 {
    round_up!();
    #[inline(never)]
    fn mul_div_rem(self, factor: u128, divisor: u128) -> Result<(u128, u128), ProgramError> {
        let (high, low) = full_product(self, factor);
        if divisor.is_power_of_two() {
            // Fixed-point numbers: a division would cost ten times as much.
            let bits = divisor.trailing_zeros();
            if high >= divisor {
                return Err(overflow());
            }
            let quotient = if bits == 0 { low } else { high << (128 - bits) | low >> bits };
            return Ok((quotient, low & (divisor - 1)));
        }
        if high == 0 {
            let quotient = low.checked_div(divisor).ok_or_else(overflow)?;
            return Ok((quotient, low - quotient * divisor));
        }
        if high >= divisor {
            return Err(overflow()); // also if `divisor` is 0
        }
        Ok(divide_full(high, low, divisor))
    }
}

const LOW_HALF: u128 = u64::MAX as u128;

/// `a * b` as two halves, high and low.
fn full_product(a: u128, b: u128) -> (u128, u128) {
    let (a1, a0) = (a >> 64, a & LOW_HALF);
    let (b1, b0) = (b >> 64, b & LOW_HALF);
    let low = a0 * b0;
    let middle = a1 * b0 + (low >> 64); // at most (2^64 - 1)^2 + 2^64 - 1
    let other = a0 * b1 + (middle & LOW_HALF);
    (a1 * b1 + (middle >> 64) + (other >> 64), other << 64 | low & LOW_HALF)
}

/// `(high * 2^128 + low)` divided by `divisor`, which is larger than `high`:
/// long division with two digits of 64 bits (Knuth, algorithm D).
fn divide_full(high: u128, low: u128, divisor: u128) -> (u128, u128) {
    let shift = divisor.leading_zeros();
    let divisor = divisor << shift;
    // `high < divisor`, so no bits are lost.
    let high = if shift == 0 { high } else { high << shift | low >> (128 - shift) };
    let low = low << shift;
    let (first, rest) = divide_digit(high, low >> 64, divisor);
    let (second, rest) = divide_digit(rest, low & LOW_HALF, divisor);
    (first << 64 | second, rest >> shift)
}

/// One digit of the quotient `(rest * 2^64 + digit) / divisor`, and the new
/// rest. The highest bit of `divisor` is set, and `rest < divisor`.
fn divide_digit(rest: u128, digit: u128, divisor: u128) -> (u128, u128) {
    let (divisor_high, divisor_low) = (divisor >> 64, divisor & LOW_HALF);
    let mut quotient = rest / divisor_high;
    let mut remainder = rest - quotient * divisor_high;
    // The first guess is at most 2 too large.
    while quotient > LOW_HALF || quotient * divisor_low > (remainder << 64 | digit) {
        quotient -= 1;
        remainder += divisor_high;
        if remainder > LOW_HALF {
            break;
        }
    }
    // Both products are larger than 2^128, but their difference is the rest.
    let next = (rest << 64 | digit).wrapping_sub(quotient.wrapping_mul(divisor));
    (quotient, next)
}

/// `a * b // divisor`
#[inline(always)]
pub fn mul_div<T: MulDiv>(a: T, b: T, divisor: T) -> Result<T, ProgramError> {
    Ok(a.mul_div_rem(b, divisor)?.0)
}

/// `a * b / divisor`, rounded up.
#[inline(always)]
pub fn mul_div_up<T: MulDiv>(a: T, b: T, divisor: T) -> Result<T, ProgramError> {
    let (quotient, remainder) = a.mul_div_rem(b, divisor)?;
    quotient.round_up(remainder)
}
