//! Program logs: `print`, failure messages and events.

use crate::collections::Text;
use crate::values::Value;
use pinocchio::{address::Address, error::ProgramError};

const CAPACITY: usize = 256;

/// One log line, built without allocation. Text beyond the capacity is cut.
pub struct Line {
    buffer: [u8; CAPACITY],
    length: usize,
}

impl Line {
    #[allow(clippy::new_without_default)]
    #[inline(never)]
    pub fn new() -> Self {
        Line { buffer: [0; CAPACITY], length: 0 }
    }

    fn push(&mut self, byte: u8) {
        if let Some(slot) = self.buffer.get_mut(self.length) {
            *slot = byte;
            self.length += 1;
        }
    }

    #[inline(never)]
    pub fn text(&mut self, text: &str) -> &mut Self {
        for byte in text.bytes() {
            self.push(byte);
        }
        self
    }

    pub fn show<T: Show>(&mut self, value: T) -> &mut Self {
        value.show(self);
        self
    }

    pub fn as_bytes(&self) -> &[u8] {
        &self.buffer[..self.length]
    }

    /// The value of an f-string. The compiler checks that it fits a line.
    #[inline(always)]
    pub fn to_text<const N: usize>(&self) -> Result<Text<N>, ProgramError> {
        let mut text = Text::ZERO;
        text.extend(self.as_bytes())?;
        Ok(text)
    }

    #[inline(never)]
    pub fn print(&self) {
        #[cfg(any(target_os = "solana", target_arch = "bpf"))]
        // SAFETY: the pointer and length describe the initialized buffer.
        unsafe {
            pinocchio::syscalls::sol_log_(self.buffer.as_ptr(), self.length as u64)
        }
    }

    #[inline(never)]
    fn digits(&mut self, mut value: u128) {
        let mut digits = [0u8; 39];
        let mut first = digits.len();
        loop {
            first -= 1;
            digits[first] = b'0' + (value % 10) as u8;
            value /= 10;
            if value == 0 {
                break;
            }
        }
        for digit in &digits[first..] {
            self.push(*digit);
        }
    }
}

/// A value that `print` can write, formatted as Python does.
pub trait Show {
    fn show(&self, line: &mut Line);
}

macro_rules! show_int {
    ($($t:ty),*) => {$(
        impl Show for $t {
            #[allow(unused_comparisons)]
            fn show(&self, line: &mut Line) {
                if *self < 0 {
                    line.push(b'-');
                    // Two's complement negation, correct for the minimum value too.
                    line.digits((*self as i128 as u128).wrapping_neg());
                } else {
                    line.digits(*self as u128);
                }
            }
        }
    )*};
}
show_int!(u8, u16, u32, u64, u128, i8, i16, i32, i64, i128);

impl Show for bool {
    fn show(&self, line: &mut Line) {
        line.text(if *self { "True" } else { "False" });
    }
}

impl<const N: usize> Show for Text<N> {
    fn show(&self, line: &mut Line) {
        for byte in self.as_slice() {
            line.push(*byte);
        }
    }
}

impl<const N: usize> Show for [u8; N] {
    /// Hexadecimal, as `bytes.hex()`.
    fn show(&self, line: &mut Line) {
        for byte in self {
            line.push(b"0123456789abcdef"[(byte >> 4) as usize]);
            line.push(b"0123456789abcdef"[(byte & 15) as usize]);
        }
    }
}

impl<T: Show> Show for Option<T> {
    fn show(&self, line: &mut Line) {
        match self {
            Some(value) => value.show(line),
            None => {
                line.text("None");
            }
        }
    }
}

impl Show for Address {
    /// Base58, as addresses are shown everywhere else.
    fn show(&self, line: &mut Line) {
        const ALPHABET: &[u8; 58] = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";
        let bytes: &[u8] = self.as_ref();
        let mut digits = [0u8; 44];
        let mut length = 0;
        for byte in bytes {
            let mut carry = *byte as u32;
            for digit in &mut digits[..length] {
                carry += (*digit as u32) << 8;
                *digit = (carry % 58) as u8;
                carry /= 58;
            }
            while carry > 0 {
                digits[length] = (carry % 58) as u8;
                length += 1;
                carry /= 58;
            }
        }
        for _ in bytes.iter().take_while(|byte| **byte == 0) {
            line.push(b'1');
        }
        for digit in digits[..length].iter().rev() {
            line.push(ALPHABET[*digit as usize]);
        }
    }
}

/// `emit(Event(...))`: logs an Anchor event (`Program data: <base64>`).
#[inline(always)]
pub fn emit(event: &[u8]) {
    #[cfg(any(target_os = "solana", target_arch = "bpf"))]
    // SAFETY: the system call reads an array of one slice.
    unsafe {
        pinocchio::syscalls::sol_log_data([event].as_ptr() as *const u8, 1)
    }
    #[cfg(not(any(target_os = "solana", target_arch = "bpf")))]
    let _ = event;
}
