//! Text and lists with a fixed capacity, and access to their items.

use crate::errors::{code, err};
use crate::values::{Reader, Value, Writer};
use pinocchio::{error::ProgramError, ProgramResult};

/// `items[start:stop]`, where bounds behind the end mean the end.
#[inline(always)]
pub fn slice<T: Value, const N: usize>(items: &[T], start: u64, stop: u64) -> List<T, N> {
    let stop = stop.min(items.len() as u64) as usize;
    let start = start.min(stop as u64) as usize;
    List::of(&items[start..stop])
}

/// A bound of a slice as an `i64`. Larger ones are behind the end anyway.
#[inline(always)]
pub fn bound<T: Value + PartialOrd + TryInto<i64>>(value: T) -> i64 {
    let is_negative = value < T::ZERO;
    value.try_into().unwrap_or(if is_negative { i64::MIN } else { i64::MAX })
}

/// The first index and the number of items of `items[start:stop:step]`.
pub(crate) fn cut(length: usize, start: Option<i64>, stop: Option<i64>, step: i64) -> (i64, usize) {
    let length = length as i64;
    let (first, last) = if step > 0 { (0, length) } else { (-1, length - 1) };
    let place = |bound: i64| if bound < 0 { bound.saturating_add(length) } else { bound }.clamp(first, last);
    let start = start.map_or(if step > 0 { first } else { last }, place);
    let stop = stop.map_or(if step > 0 { last } else { first }, place);
    let distance = if step > 0 { stop - start } else { start - stop };
    let step = step.unsigned_abs();
    (start, if distance > 0 { (distance as u64 - 1) / step + 1 } else { 0 } as usize)
}

/// `items[start:stop:step]`, with negative bounds that count from the end.
pub fn slice_by<T: Value, const N: usize>(items: &[T], start: Option<i64>, stop: Option<i64>, step: i64) -> List<T, N> {
    let (start, count) = cut(items.len(), start, stop, step);
    let mut part = List::ZERO;
    let count = count.min(N); // the compiler made it large enough
    for i in 0..count {
        part.items[i] = items[(start + i as i64 * step) as usize];
    }
    part.length = count as u32;
    part
}

/// The same with bounds and a length that the compiler knows.
#[inline(always)]
pub fn slice_exactly_by<T: Value, const N: usize>(items: &[T], start: i64, step: i64) -> [T; N] {
    let mut part = [T::ZERO; N];
    for (i, slot) in part.iter_mut().enumerate() {
        *slot = items[(start + i as i64 * step) as usize];
    }
    part
}

/// The same where the compiler knows the bounds and the size of `items`.
#[inline(always)]
pub fn slice_exactly<T: Value, const N: usize>(items: &[T], start: u64) -> [T; N] {
    let mut part = [T::ZERO; N];
    part.copy_from_slice(&items[start as usize..start as usize + N]);
    part
}

/// `u64.from_bytes(data, "little")`, or `"big"`.
#[inline(always)]
pub fn from_bytes<T: TryFrom<u128>>(data: &[u8], is_big: bool) -> Result<T, ProgramError> {
    let mut value: u128 = 0;
    for i in 0..data.len() {
        let byte = if is_big { data[i] } else { data[data.len() - 1 - i] };
        if value >> 120 != 0 {
            return Err(err(code::INVALID_NUMERIC_CONVERSION));
        }
        value = value << 8 | byte as u128;
    }
    T::try_from(value).map_err(|_| err(code::INVALID_NUMERIC_CONVERSION))
}

/// `number.to_bytes(N, "little")`, or `"big"`.
#[inline(always)]
pub fn to_bytes<const N: usize>(number: u128, is_big: bool) -> Result<[u8; N], ProgramError> {
    let mut bytes = [0; N];
    let mut rest = number;
    for i in 0..N {
        bytes[if is_big { N - 1 - i } else { i }] = rest as u8;
        rest >>= 8;
    }
    if rest != 0 {
        return Err(err(code::INVALID_NUMERIC_CONVERSION));
    }
    Ok(bytes)
}

/// `Color(number)`
#[inline(always)]
pub fn variant<T: Value>(number: u8) -> Result<T, ProgramError> {
    T::read(&mut Reader::new(&[number])).ok_or(err(code::INVALID_NUMERIC_CONVERSION))
}

/// `range(start, stop, -step)`
#[inline(always)]
pub fn count_down<T: PartialOrd + Copy>(start: T, stop: T, step: usize) -> impl Iterator<Item = T>
where
    core::ops::RangeInclusive<T>: DoubleEndedIterator<Item = T>,
{
    (stop..=start).rev().step_by(step).take_while(move |number| *number > stop)
}

/// The item before `position`, in `reversed(items)`.
#[inline(always)]
pub fn before<T>(items: &[T], position: usize) -> Option<&T> {
    items.get(position.wrapping_sub(1))
}

/// The result of `min(...)` or `max(...)` of a list, which fails without items.
#[inline(always)]
pub fn not_empty<T>(value: Option<T>) -> Result<T, ProgramError> {
    value.ok_or(err(code::LIST_IS_EMPTY))
}

/// `items.sort()`: a heap sort, which is short and needs no memory. Items that
/// are equal are the same, so their order does not matter.
pub fn sort<T: PartialOrd + Copy>(items: &mut [T], is_descending: bool) {
    let mut end = items.len();
    let mut start = end / 2;
    while end > 1 {
        if start > 0 {
            start -= 1; // build the heap
        } else {
            end -= 1; // the first item is the last one in order
            items.swap(0, end);
        }
        sift(&mut items[..end], start, is_descending);
    }
}

/// Moves the item at `parent` down to its place in the heap.
#[inline(always)]
fn sift<T: PartialOrd + Copy>(heap: &mut [T], mut parent: usize, is_descending: bool) {
    let comes_after = |a: &T, b: &T| if is_descending { a < b } else { a > b };
    loop {
        let mut child = 2 * parent + 1;
        if child >= heap.len() {
            return;
        }
        if child + 1 < heap.len() && comes_after(&heap[child + 1], &heap[child]) {
            child += 1;
        }
        if !comes_after(&heap[child], &heap[parent]) {
            return;
        }
        heap.swap(child, parent);
        parent = child;
    }
}

/// `items.sort(key=...)`: `keys` has the key of each item. Items with equal
/// keys keep their order.
pub fn sort_by_keys<T: Copy, K: PartialOrd + Copy>(items: &mut [T], keys: &mut [K], is_descending: bool) {
    for i in 1..items.len().min(keys.len()) {
        let key = keys[i];
        let place = keys[..i].partition_point(|other| if is_descending { *other >= key } else { *other <= key });
        keys[place..=i].rotate_right(1);
        items[place..=i].rotate_right(1);
    }
}

/// `text.startswith(prefix)`
#[inline(always)]
pub fn startswith(content: &[u8], prefix: &[u8]) -> bool {
    content.starts_with(prefix)
}

/// `text.endswith(suffix)`
#[inline(always)]
pub fn endswith(content: &[u8], suffix: &[u8]) -> bool {
    content.ends_with(suffix)
}

/// `part in text`. The empty text is in every text.
#[inline(always)]
pub fn contains(content: &[u8], part: &[u8]) -> bool {
    part.is_empty() || content.windows(part.len()).any(|window| window == part)
}

/// `text.encode()`
#[inline(always)]
pub fn encode<const N: usize>(text: &[u8]) -> List<u8, N> {
    List::of(text)
}

/// `data.decode()`
#[inline(always)]
pub fn decode<const N: usize>(data: &[u8]) -> Result<Text<N>, ProgramError> {
    core::str::from_utf8(data).map(Text::of).map_err(|_| err(code::INVALID_TEXT))
}

/// `data.hex()`, with room for `N` digits.
#[inline(always)]
pub fn hex<const N: usize>(data: &[u8]) -> Text<N> {
    let mut text = Text::ZERO;
    for (i, digit) in data.iter().flat_map(|byte| [byte >> 4, byte & 15]).enumerate() {
        text.0.items[i] = b"0123456789abcdef"[digit as usize];
        text.0.length += 1;
    }
    text
}

/// `Annotated[list[T], Max(N)]`. Slots after `length` stay `T::ZERO`.
#[derive(Clone, Copy)]
pub struct List<T, const N: usize> {
    items: [T; N],
    length: u32,
}

impl<T: Value, const N: usize> List<T, N> {
    /// Items of a constant, which fit.
    pub(crate) const fn constant<const M: usize>(items: [T; M]) -> Self {
        let mut all = [T::ZERO; N];
        let mut i = 0;
        while i < M {
            all[i] = items[i];
            i += 1;
        }
        List { items: all, length: M as u32 }
    }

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

    /// `items.pop(index)`: later items move one place forward.
    #[inline(always)]
    pub fn pop_at(&mut self, index: impl Index) -> Result<T, ProgramError> {
        let index = index.within(self.length as usize);
        let value = *self.as_slice().get(index).ok_or(err(code::INDEX_OUT_OF_RANGE))?;
        self.as_mut_slice().copy_within(index + 1.., index);
        self.length -= 1;
        self.items[self.length as usize] = T::ZERO;
        Ok(value)
    }

    /// `items.insert(index, value)`: as in Python, a large index is the end.
    #[inline(always)]
    pub fn insert(&mut self, index: impl Index, value: T) -> ProgramResult {
        let end = self.length as usize;
        self.append(value)?;
        let index = index.within(end).min(end);
        self.as_mut_slice().copy_within(index..end, index + 1);
        self.items[index] = value;
        Ok(())
    }

    /// `items[start:stop] = values`: the list grows or shrinks.
    pub fn replace(&mut self, start: Option<i64>, stop: Option<i64>, values: &[T]) -> ProgramResult {
        let old_length = self.length as usize;
        let (start, count) = cut(old_length, start, stop, 1);
        let (start, stop) = (start as usize, start as usize + count);
        let end = start + values.len();
        let length = old_length - count + values.len();
        if length > N {
            return Err(err(code::LIST_IS_FULL));
        }
        self.items.copy_within(stop..old_length, end);
        self.items[start..end].copy_from_slice(values);
        if length < old_length {
            self.items[length..old_length].fill(T::ZERO);
        }
        self.length = length as u32;
        Ok(())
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

/// UTF-8 has the order of the characters.
impl<const N: usize> PartialOrd for Text<N> {
    #[inline(always)]
    fn partial_cmp(&self, other: &Self) -> Option<core::cmp::Ordering> {
        self.0.partial_cmp(&other.0)
    }
}

/// Like in Python: the first item that differs decides, then the length.
impl<T: PartialOrd, const N: usize> PartialOrd for List<T, N> {
    #[inline(always)]
    fn partial_cmp(&self, other: &Self) -> Option<core::cmp::Ordering> {
        self.items[..self.length as usize].partial_cmp(&other.items[..other.length as usize])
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

impl<const N: usize> List<u8, N> {
    /// Like `of`, for the program's constants.
    pub const fn of_bytes(bytes: &[u8]) -> Self {
        let mut items = [0; N];
        let mut i = 0;
        while i < bytes.len() {
            items[i] = bytes[i];
            i += 1;
        }
        List { items, length: bytes.len() as u32 }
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

    /// The same for the program's constants.
    pub const fn constant(text: &str) -> Self {
        Text(List::of_bytes(text.as_bytes()))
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

/// An index of an item: an integer, or `FromEnd`.
pub trait Index {
    /// The index in a list of `length` items. `usize::MAX`, which is never in
    /// range, if there is none.
    fn within(self, length: usize) -> usize;
}

/// `items[-1]` is `FromEnd(1)`.
pub struct FromEnd(pub u64);

impl Index for FromEnd {
    #[inline(always)]
    fn within(self, length: usize) -> usize {
        (length as u64).checked_sub(self.0).map_or(usize::MAX, |index| index as usize)
    }
}

macro_rules! index {
    ($($t:ty),*) => {$(
        impl Index for $t {
            #[inline(always)]
            fn within(self, _length: usize) -> usize {
                usize::try_from(self).unwrap_or(usize::MAX)
            }
        }
    )*};
}
index!(u8, u16, u32, u64, u128, usize);

/// `items.index(item)`
#[inline(always)]
pub fn position<T: PartialEq>(items: &[T], item: &T) -> Result<u64, ProgramError> {
    items.iter().position(|other| other == item).map(|index| index as u64).ok_or(err(code::NOT_IN_LIST))
}

/// `items.count(item)`
#[inline(always)]
pub fn count<T: PartialEq>(items: &[T], item: &T) -> u64 {
    items.iter().filter(|other| *other == item).count() as u64
}

/// `items[index]`
#[inline(always)]
pub fn item<T>(items: &[T], index: impl Index) -> Result<&T, ProgramError> {
    items.get(index.within(items.len())).ok_or(err(code::INDEX_OUT_OF_RANGE))
}

/// `items[index] = ...`
#[inline(always)]
pub fn item_mut<T>(items: &mut [T], index: impl Index) -> Result<&mut T, ProgramError> {
    let index = index.within(items.len());
    items.get_mut(index).ok_or(err(code::INDEX_OUT_OF_RANGE))
}

/// An optional value where a value is needed.
#[inline(always)]
pub fn some<T>(value: Option<T>) -> Result<T, ProgramError> {
    value.ok_or(err(code::VALUE_IS_NONE))
}
