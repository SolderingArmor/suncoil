//! Text and lists with a fixed capacity, and access to their items.

use crate::errors::{code, err};
use crate::values::{Reader, Value, Writer};
use pinocchio::error::ProgramError;

/// `Annotated[list[T], Max(N)]`. Slots after `length` stay `T::ZERO`.
#[derive(Clone, Copy)]
pub struct List<T, const N: usize> {
    items: [T; N],
    length: u32,
}

impl<T: Value, const N: usize> List<T, N> {
    /// The compiler checks that `items` fit.
    #[inline(always)]
    pub fn of(items: &[T]) -> Self {
        let mut list = Self::ZERO;
        list.items[..items.len()].copy_from_slice(items);
        list.length = items.len() as u32;
        list
    }

    #[inline(always)]
    pub fn as_slice(&self) -> &[T] {
        &self.items[..self.length as usize]
    }

    #[inline(always)]
    pub fn as_mut_slice(&mut self) -> &mut [T] {
        &mut self.items[..self.length as usize]
    }

    #[inline(always)]
    pub fn append(&mut self, value: T) -> Result<(), ProgramError> {
        let slot = self.items.get_mut(self.length as usize).ok_or(err(code::LIST_IS_FULL))?;
        *slot = value;
        self.length += 1;
        Ok(())
    }

    /// Adds all items, or none if they do not fit.
    #[inline(always)]
    pub fn extend(&mut self, items: &[T]) -> Result<(), ProgramError> {
        let start = self.length as usize;
        let end = start.saturating_add(items.len());
        self.items.get_mut(start..end).ok_or(err(code::LIST_IS_FULL))?.copy_from_slice(items);
        self.length = end as u32;
        Ok(())
    }

    #[inline(always)]
    pub fn pop(&mut self) -> Result<T, ProgramError> {
        let value = *self.as_slice().last().ok_or(err(code::LIST_IS_EMPTY))?;
        self.length -= 1;
        self.items[self.length as usize] = T::ZERO;
        Ok(value)
    }

    #[inline(always)]
    pub fn clear(&mut self) {
        *self = Self::ZERO;
    }
}

impl<T: PartialEq, const N: usize> PartialEq for List<T, N> {
    #[inline(always)]
    fn eq(&self, other: &Self) -> bool {
        self.items[..self.length as usize] == other.items[..other.length as usize]
    }
}

impl<T: Value, const N: usize> Value for List<T, N> {
    const SIZE: usize = 4 + N * T::SIZE;
    const ZERO: Self = List { items: [T::ZERO; N], length: 0 };
    #[inline(always)]
    fn fill(&mut self, reader: &mut Reader) -> Option<()> {
        self.length = u32::read(reader)?;
        T::fill_all(self.items.get_mut(..self.length as usize)?, reader)
    }
    #[inline(always)]
    fn write(&self, writer: &mut Writer) {
        self.length.write(writer);
        self.write_content(writer);
    }
    #[inline(always)]
    fn write_content(&self, writer: &mut Writer) {
        T::write_all(self.as_slice(), writer);
    }
}

/// `Annotated[str, Max(N)]`: UTF-8 text of at most `N` bytes.
#[derive(Clone, Copy, PartialEq)]
pub struct Text<const N: usize>(List<u8, N>);

impl<const N: usize> Text<N> {
    /// The compiler checks that `text` fits.
    #[inline(always)]
    pub fn of(text: &str) -> Self {
        Text(List::of(text.as_bytes()))
    }

    #[inline(always)]
    pub fn as_slice(&self) -> &[u8] {
        self.0.as_slice()
    }

    /// `text` is UTF-8, so the result is too.
    #[inline(always)]
    pub fn extend(&mut self, text: &[u8]) -> Result<(), ProgramError> {
        self.0.extend(text).map_err(|_| err(code::TEXT_IS_FULL))
    }
}

impl<const N: usize> Value for Text<N> {
    const SIZE: usize = 4 + N;
    const ZERO: Self = Text(List::ZERO);
    #[inline(always)]
    fn fill(&mut self, reader: &mut Reader) -> Option<()> {
        self.0.fill(reader)?;
        core::str::from_utf8(self.as_slice()).ok()?;
        Some(())
    }
    #[inline(always)]
    fn write(&self, writer: &mut Writer) {
        self.0.write(writer);
    }
    #[inline(always)]
    fn write_content(&self, writer: &mut Writer) {
        self.0.write_content(writer);
    }
}

#[inline(always)]
fn position<I: TryInto<usize>>(index: I) -> usize {
    // A number that is not a valid position is also not in range.
    index.try_into().unwrap_or(usize::MAX)
}

/// `items[index]`
#[inline(always)]
pub fn item<T, I: TryInto<usize>>(items: &[T], index: I) -> Result<&T, ProgramError> {
    items.get(position(index)).ok_or(err(code::INDEX_OUT_OF_RANGE))
}

/// `items[index] = ...`
#[inline(always)]
pub fn item_mut<T, I: TryInto<usize>>(items: &mut [T], index: I) -> Result<&mut T, ProgramError> {
    items.get_mut(position(index)).ok_or(err(code::INDEX_OUT_OF_RANGE))
}

/// An optional value where a value is needed.
#[inline(always)]
pub fn some<T>(value: Option<T>) -> Result<T, ProgramError> {
    value.ok_or(err(code::VALUE_IS_NONE))
}
