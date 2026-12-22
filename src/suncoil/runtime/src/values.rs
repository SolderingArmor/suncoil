//! Borsh encoding of values in accounts, instruction data and events.

use crate::errors::{code, err};
use pinocchio::{address::Address, error::ProgramError};

/// Reads values one after another.
pub struct Reader<'a> {
    data: &'a [u8],
    is_own: bool,
}

impl<'a> Reader<'a> {
    #[inline(always)]
    pub fn new(data: &'a [u8]) -> Self {
        Reader { data, is_own: false }
    }

    /// Reads what this program wrote, which needs fewer checks.
    #[inline(always)]
    pub fn own(data: &'a [u8]) -> Self {
        Reader { data, is_own: true }
    }

    #[inline(always)]
    pub fn is_own(&self) -> bool {
        self.is_own
    }

    /// The next `length` bytes, or None if there are not enough.
    #[inline(always)]
    pub fn bytes(&mut self, length: usize) -> Option<&'a [u8]> {
        let (head, rest) = self.data.split_at_checked(length)?;
        self.data = rest;
        Some(head)
    }

    #[inline(always)]
    pub fn is_empty(&self) -> bool {
        self.data.is_empty()
    }
}

/// Writes values one after another. Every buffer is sized for the largest
/// value, so writes always fit.
pub struct Writer<'a> {
    data: &'a mut [u8],
    position: usize,
}

impl<'a> Writer<'a> {
    #[inline(always)]
    pub fn new(data: &'a mut [u8]) -> Self {
        Writer { data, position: 0 }
    }

    #[inline(always)]
    pub fn bytes(&mut self, bytes: &[u8]) {
        let end = self.position + bytes.len();
        if let Some(target) = self.data.get_mut(self.position..end) {
            target.copy_from_slice(bytes);
            self.position = end;
        }
    }

    /// Clears what is left of a longer, older value.
    #[inline(always)]
    pub fn zero_rest(self) {
        self.data[self.position..].fill(0);
    }
}

/// A value with a Borsh encoding of at most `SIZE` bytes.
pub trait Value: Sized + Copy {
    const SIZE: usize;
    /// The value of a field nobody has set yet.
    const ZERO: Self;
    /// Decodes into `self`, which is `ZERO`. None if the bytes are not a
    /// valid value. Large values are not copied through the stack.
    fn fill(&mut self, reader: &mut Reader) -> Option<()>;
    /// None if the bytes are not a valid value.
    #[inline(always)]
    fn read(reader: &mut Reader) -> Option<Self> {
        let mut value = Self::ZERO;
        value.fill(reader)?;
        Some(value)
    }
    fn write(&self, writer: &mut Writer);
    /// Writes the value as a seed or hash input: like `write`, but text and
    /// bytes have no length in front.
    #[inline(always)]
    fn write_content(&self, writer: &mut Writer) {
        self.write(writer)
    }
    /// Decodes many values.
    #[inline(always)]
    fn fill_all(items: &mut [Self], reader: &mut Reader) -> Option<()> {
        items.iter_mut().try_for_each(|item| item.fill(reader))
    }
    /// Encodes many values.
    #[inline(always)]
    fn write_all(items: &[Self], writer: &mut Writer) {
        items.iter().for_each(|item| item.write(writer));
    }
}

impl Value for u8 {
    const SIZE: usize = 1;
    const ZERO: Self = 0;
    #[inline(always)]
    fn fill(&mut self, reader: &mut Reader) -> Option<()> {
        *self = reader.bytes(1)?[0];
        Some(())
    }
    #[inline(always)]
    fn write(&self, writer: &mut Writer) {
        writer.bytes(&[*self]);
    }
    #[inline(always)]
    fn fill_all(items: &mut [Self], reader: &mut Reader) -> Option<()> {
        items.copy_from_slice(reader.bytes(items.len())?);
        Some(())
    }
    #[inline(always)]
    fn write_all(items: &[Self], writer: &mut Writer) {
        writer.bytes(items);
    }
}

macro_rules! int_value {
    ($($t:ty),*) => {$(
        impl Value for $t {
            const SIZE: usize = core::mem::size_of::<$t>();
            const ZERO: Self = 0;
            #[inline(always)]
            fn fill(&mut self, reader: &mut Reader) -> Option<()> {
                *self = <$t>::from_le_bytes(reader.bytes(Self::SIZE)?.try_into().ok()?);
                Some(())
            }
            #[inline(always)]
            fn write(&self, writer: &mut Writer) {
                writer.bytes(&self.to_le_bytes());
            }
        }
    )*};
}
int_value!(u16, u32, u64, u128, i8, i16, i32, i64, i128);

impl Value for bool {
    const SIZE: usize = 1;
    const ZERO: Self = false;
    #[inline(always)]
    fn fill(&mut self, reader: &mut Reader) -> Option<()> {
        *self = match reader.bytes(1)? {
            [0] => false,
            [1] => true,
            _ => return None,
        };
        Some(())
    }
    #[inline(always)]
    fn write(&self, writer: &mut Writer) {
        writer.bytes(&[*self as u8]);
    }
}

impl Value for Address {
    const SIZE: usize = 32;
    const ZERO: Self = Address::new_from_array([0; 32]);
    #[inline(always)]
    fn fill(&mut self, reader: &mut Reader) -> Option<()> {
        *self = Address::new_from_array(reader.bytes(32)?.try_into().ok()?);
        Some(())
    }
    #[inline(always)]
    fn write(&self, writer: &mut Writer) {
        writer.bytes(self.as_ref());
    }
}

impl<T: Value> Value for Option<T> {
    const SIZE: usize = 1 + T::SIZE;
    const ZERO: Self = None;
    #[inline(always)]
    fn fill(&mut self, reader: &mut Reader) -> Option<()> {
        *self = if bool::read(reader)? { Some(T::read(reader)?) } else { None };
        Some(())
    }
    #[inline(always)]
    fn write(&self, writer: &mut Writer) {
        self.is_some().write(writer);
        if let Some(value) = self {
            value.write(writer);
        }
    }
}

impl<T: Value, const N: usize> Value for [T; N] {
    const SIZE: usize = N * T::SIZE;
    const ZERO: Self = [T::ZERO; N];
    #[inline(always)]
    fn fill(&mut self, reader: &mut Reader) -> Option<()> {
        T::fill_all(self, reader)
    }
    #[inline(always)]
    fn write(&self, writer: &mut Writer) {
        T::write_all(self, writer);
    }
}

/// Values encoded into a buffer on the stack: event data, instruction data
/// of a call, seeds, hash input.
pub struct Buffer<const N: usize> {
    bytes: [u8; N],
    length: usize,
}

impl<const N: usize> Buffer<N> {
    #[allow(clippy::new_without_default)]
    #[inline(always)]
    pub fn new() -> Self {
        Buffer { bytes: [0; N], length: 0 }
    }

    #[inline(always)]
    fn append(mut self, write: impl FnOnce(&mut Writer)) -> Self {
        let mut writer = Writer { data: &mut self.bytes, position: self.length };
        write(&mut writer);
        self.length = writer.position;
        self
    }

    /// Appends the Borsh encoding of `value`.
    #[inline(always)]
    pub fn value<T: Value>(self, value: T) -> Self {
        self.append(|writer| value.write(writer))
    }

    /// Appends the content of `value`: text and bytes without their length.
    #[inline(always)]
    pub fn content<T: Value>(self, value: T) -> Self {
        self.append(|writer| value.write_content(writer))
    }

    #[inline(always)]
    pub fn as_slice(&self) -> &[u8] {
        &self.bytes[..self.length]
    }
}

/// Decodes instruction arguments in order; all bytes must be used.
pub struct Args<'a>(Reader<'a>);

impl<'a> Args<'a> {
    #[inline(always)]
    pub fn new(data: &'a [u8]) -> Self {
        Args(Reader::new(data))
    }

    #[inline(always)]
    pub fn read<T: Value>(&mut self) -> Result<T, ProgramError> {
        T::read(&mut self.0).ok_or(err(code::INSTRUCTION_DID_NOT_DESERIALIZE))
    }

    #[inline(always)]
    pub fn finish(self) -> Result<(), ProgramError> {
        if self.0.is_empty() {
            Ok(())
        } else {
            Err(err(code::INSTRUCTION_DID_NOT_DESERIALIZE))
        }
    }
}
