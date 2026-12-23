//! Text as Python sees it: made of characters, not of bytes.
//!
//! Every function gets text that is UTF-8, because `Text` holds nothing else.
//! Results that do not fit their `Max(...)` fail with `TEXT_IS_FULL`.

use crate::collections::{cut, List, Text};
use crate::errors::{code, ensure, err};
use crate::values::Value;
use pinocchio::error::ProgramError;

type Result<T> = core::result::Result<T, ProgramError>;

impl<const N: usize> Text<N> {
    #[inline(always)]
    pub fn as_str(&self) -> &str {
        // SAFETY: `Text` is only made from `str`, or from bytes that were checked.
        unsafe { core::str::from_utf8_unchecked(self.as_slice()) }
    }

    #[inline(always)]
    fn add(&mut self, part: &str) -> Result<()> {
        self.extend(part.as_bytes())
    }

    #[inline(always)]
    fn add_character(&mut self, character: char) -> Result<()> {
        self.add(character.encode_utf8(&mut [0; 4]))
    }
}

impl<const N: usize> Text<N> {
    fn fill_with(&mut self, character: char, times: usize) -> Result<()> {
        (0..times).try_for_each(|_| self.add_character(character))
    }
}

impl Text<4> {
    /// The text of one character: the items of `for character in text`.
    #[inline(always)]
    pub fn character(character: char) -> Self {
        Text::of(character.encode_utf8(&mut [0; 4]))
    }
}

/// `text` with room for `N` bytes.
#[inline(always)]
pub fn fitted<const N: usize>(text: &str) -> Result<Text<N>> {
    let mut result = Text::ZERO;
    result.add(text)?;
    Ok(result)
}

/// `len(text)`: the number of characters.
#[inline(always)]
pub fn characters(text: &str) -> u64 {
    text.bytes().filter(|byte| byte & 0xC0 != 0x80).count() as u64
}

/// `text[index]`
pub fn character_at(text: &str, index: i64) -> Result<Text<4>> {
    let found = if index < 0 {
        usize::try_from(-(index + 1)).ok().and_then(|index| text.chars().rev().nth(index))
    } else {
        usize::try_from(index).ok().and_then(|index| text.chars().nth(index))
    };
    found.map(Text::character).ok_or(err(code::INDEX_OUT_OF_RANGE))
}

/// `text[start:stop:step]`
pub fn slice_text<const N: usize>(text: &str, start: Option<i64>, stop: Option<i64>, step: i64) -> Result<Text<N>> {
    let length = characters(text) as usize;
    let (start, count) = cut(length, start, stop, step);
    let mut part = Text::ZERO;
    if count == 0 {
        return Ok(part);
    }
    let distance = step.unsigned_abs() as usize;
    if step > 0 {
        for character in text.chars().skip(start as usize).step_by(distance).take(count) {
            part.add_character(character)?;
        }
    } else {
        for character in text.chars().rev().skip(length - 1 - start as usize).step_by(distance).take(count) {
            part.add_character(character)?;
        }
    }
    Ok(part)
}

/// `text.upper()`
pub fn upper<const N: usize>(text: &str) -> Result<Text<N>> {
    let mut result = Text::ZERO;
    for character in text.chars() {
        for letter in character.to_uppercase() {
            result.add_character(letter)?;
        }
    }
    Ok(result)
}

/// `text.lower()`. The small form of `Σ` depends on its place in the word;
/// rather than give another result than Python, this fails.
pub fn lower<const N: usize>(text: &str) -> Result<Text<N>> {
    let mut result = Text::ZERO;
    for character in text.chars() {
        ensure(character != 'Σ', code::UNSUPPORTED_LETTER)?;
        for letter in character.to_lowercase() {
            result.add_character(letter)?;
        }
    }
    Ok(result)
}

/// What Python's `strip()` and `split()` see as space.
fn is_space(character: char) -> bool {
    character.is_whitespace() || ('\x1c'..='\x1f').contains(&character)
}

/// `text.strip()`, `lstrip()` and `rstrip()`
pub fn strip<const N: usize, const LEFT: bool, const RIGHT: bool>(text: &str) -> Result<Text<N>> {
    let text = if LEFT { text.trim_start_matches(is_space) } else { text };
    fitted(if RIGHT { text.trim_end_matches(is_space) } else { text })
}

/// `text.strip(characters)`, `lstrip` and `rstrip`
pub fn strip_all<const N: usize, const LEFT: bool, const RIGHT: bool>(text: &str, all: &str) -> Result<Text<N>> {
    let text = if LEFT { text.trim_start_matches(|character| all.contains(character)) } else { text };
    fitted(if RIGHT { text.trim_end_matches(|character| all.contains(character)) } else { text })
}

/// `text.removeprefix(prefix)`
#[inline(always)]
pub fn removeprefix<const N: usize>(text: &str, prefix: &str) -> Result<Text<N>> {
    fitted(text.strip_prefix(prefix).unwrap_or(text))
}

/// `text.removesuffix(suffix)`
#[inline(always)]
pub fn removesuffix<const N: usize>(text: &str, suffix: &str) -> Result<Text<N>> {
    fitted(text.strip_suffix(suffix).unwrap_or(text))
}

/// `text.split(separator, LIMIT)`: at most `N` parts of at most `M` bytes.
pub fn split<const N: usize, const M: usize, const LIMIT: usize>(text: &str, separator: &str) -> Result<List<Text<M>, N>> {
    ensure(!separator.is_empty(), code::EMPTY_SEPARATOR)?;
    let mut parts = List::ZERO;
    let mut rest = text;
    for _ in 0..LIMIT {
        let Some((part, after)) = rest.split_once(separator) else { break };
        parts.append(fitted(part)?)?;
        rest = after;
    }
    parts.append(fitted(rest)?)?;
    Ok(parts)
}

/// `text.split()`: the words.
pub fn split_words<const N: usize, const M: usize>(text: &str) -> Result<List<Text<M>, N>> {
    let mut parts = List::ZERO;
    for part in text.split(is_space).filter(|part| !part.is_empty()) {
        parts.append(fitted(part)?)?;
    }
    Ok(parts)
}

/// `separator.join(parts)`
pub fn join<const N: usize, const M: usize>(separator: &str, parts: &[Text<M>]) -> Result<Text<N>> {
    let mut result = Text::ZERO;
    for (i, part) in parts.iter().enumerate() {
        if i > 0 {
            result.add(separator)?;
        }
        result.add(part.as_str())?;
    }
    Ok(result)
}

/// `text.replace(old, new)`
pub fn replace_text<const N: usize>(text: &str, old: &str, new: &str) -> Result<Text<N>> {
    let mut result = Text::ZERO;
    let mut end = 0;
    for (start, found) in text.match_indices(old) {
        result.add(&text[end..start])?;
        result.add(new)?;
        end = start + found.len();
    }
    result.add(&text[end..])?;
    Ok(result)
}

/// `text.count(part)`
#[inline(always)]
pub fn count_text(text: &str, part: &str) -> u64 {
    text.matches(part).count() as u64
}

/// `text.find(part)`: the index of a character, or -1.
#[inline(always)]
pub fn find(text: &str, part: &str) -> i64 {
    text.find(part).map_or(-1, |start| characters(&text[..start]) as i64)
}

/// `text.index(part)`
#[inline(always)]
pub fn index_of(text: &str, part: &str) -> Result<u64> {
    text.find(part).map(|start| characters(&text[..start])).ok_or(err(code::NOT_IN_LIST))
}

/// `u64(text)`, for which Python accepts spaces around the number and single
/// underscores between its digits. Digits of other scripts fail.
pub fn parse<T: TryFrom<u128> + TryFrom<i128>>(text: &str) -> Result<T> {
    let text = text.trim_matches(is_space);
    let is_negative = text.starts_with('-');
    let digits = if is_negative || text.starts_with('+') { &text[1..] } else { text };
    let mut number = 0u128;
    let mut may_separate = false;
    for byte in digits.bytes() {
        if byte == b'_' && may_separate {
            may_separate = false;
            continue;
        }
        ensure(byte.is_ascii_digit(), code::NOT_A_NUMBER)?;
        let larger = number.checked_mul(10).and_then(|number| number.checked_add(u128::from(byte - b'0')));
        number = larger.ok_or(err(code::INVALID_NUMERIC_CONVERSION))?;
        may_separate = true;
    }
    ensure(may_separate, code::NOT_A_NUMBER)?; // it ends with a digit
    let converted = if is_negative {
        0i128.checked_sub_unsigned(number).and_then(|number| T::try_from(number).ok())
    } else {
        T::try_from(number).ok()
    };
    converted.ok_or(err(code::INVALID_NUMERIC_CONVERSION))
}

/// True if there are characters, and all pass the test. Python knows more
/// letters and digits than ASCII has; rather than answer differently, others
/// fail.
#[inline(always)]
fn all(text: &str, test: impl Fn(&u8) -> bool) -> Result<bool> {
    ensure(text.is_ascii(), code::NOT_ASCII)?;
    Ok(!text.is_empty() && text.as_bytes().iter().all(test))
}

/// `text.isdigit()`
pub fn is_digit(text: &str) -> Result<bool> {
    all(text, u8::is_ascii_digit)
}

/// `text.isalpha()`
pub fn is_alpha(text: &str) -> Result<bool> {
    all(text, u8::is_ascii_alphabetic)
}

/// `text.isalnum()`
pub fn is_alnum(text: &str) -> Result<bool> {
    all(text, u8::is_ascii_alphanumeric)
}

/// `text.isspace()`
pub fn is_blank(text: &str) -> Result<bool> {
    all(text, |byte| is_space(char::from(*byte)))
}

/// `text.islower()`: there is a letter, and none is large.
pub fn is_lower(text: &str) -> Result<bool> {
    all(text, |byte| !byte.is_ascii_uppercase()).map(|is_small| is_small && text.bytes().any(|byte| byte.is_ascii_lowercase()))
}

/// `text.isupper()`: there is a letter, and none is small.
pub fn is_upper(text: &str) -> Result<bool> {
    all(text, |byte| !byte.is_ascii_lowercase()).map(|is_large| is_large && text.bytes().any(|byte| byte.is_ascii_uppercase()))
}

/// `ord(text)`
#[inline(always)]
pub fn ord(text: &str) -> Result<u64> {
    let mut all = text.chars();
    match (all.next(), all.next()) {
        (Some(character), None) => Ok(character as u64),
        _ => Err(err(code::NOT_A_CHARACTER)),
    }
}

/// `chr(number)`
#[inline(always)]
pub fn chr(number: i64) -> Result<Text<4>> {
    let character = u32::try_from(number).ok().and_then(char::from_u32);
    character.map(Text::character).ok_or(err(code::NOT_A_CHARACTER))
}

/// The part of an f-string after `:`, e.g. `f"{amount:>+12,}"`.
pub struct Layout {
    pub fill: char,
    /// `<`, `>`, `^`, or `=`: between the sign and the digits.
    pub align: u8,
    /// `-`, `+` or a space.
    pub sign: u8,
    pub base: u8,
    pub is_upper: bool,
    /// `0x`, or nothing.
    pub prefix: &'static str,
    pub width: usize,
    /// `,`, `_` or 0.
    pub separator: u8,
}

/// A number as its sign and its size.
pub trait Number {
    fn parts(self) -> (bool, u128);
}

macro_rules! number {
    ($($t:ty),*) => {$(
        impl Number for $t {
            #[allow(unused_comparisons)]
            #[inline(always)]
            fn parts(self) -> (bool, u128) {
                // Two's complement negation, correct for the minimum value too.
                if self < 0 { (true, (self as i128 as u128).wrapping_neg()) } else { (false, self as u128) }
            }
        }
    )*};
}
number!(u8, u16, u32, u64, u128, i8, i16, i32, i64, i128);

/// The digits of a number, written from the last one to the first one.
struct Digits {
    bytes: [u8; Digits::ROOM],
    first: usize,
}

impl Digits {
    const ROOM: usize = 256;

    fn push(&mut self, byte: u8) -> Result<()> {
        self.first = self.first.checked_sub(1).ok_or(err(code::TEXT_IS_FULL))?;
        self.bytes[self.first] = byte;
        Ok(())
    }

    fn count(&self) -> usize {
        Digits::ROOM - self.first
    }
}

/// `f"{number:...}"`
pub fn format_number<const N: usize>(number: impl Number, layout: &Layout) -> Result<Text<N>> {
    let (is_negative, mut size) = number.parts();
    let sign = match layout.sign {
        _ if is_negative => "-",
        b'+' => "+",
        b' ' => " ",
        _ => "",
    };
    let is_zero_padded = layout.fill == '0' && layout.align == b'=';
    let head = sign.len() + layout.prefix.len();
    let wanted = if is_zero_padded { layout.width.saturating_sub(head) } else { 0 };
    let group = if layout.base == 10 { 3 } else { 4 };
    let alphabet: &[u8; 16] = if layout.is_upper { b"0123456789ABCDEF" } else { b"0123456789abcdef" };
    let mut digits = Digits { bytes: [0; Digits::ROOM], first: Digits::ROOM };
    let mut count = 0;
    loop {
        if layout.separator != 0 && count > 0 && count % group == 0 {
            digits.push(layout.separator)?;
        }
        digits.push(alphabet[(size % layout.base as u128) as usize])?;
        size /= layout.base as u128;
        count += 1;
        if size == 0 && digits.count() >= wanted {
            break;
        }
    }
    let padding = layout.width.saturating_sub(head + digits.count());
    let (left, middle, right) = match layout.align {
        b'<' => (0, 0, padding),
        b'^' => (padding / 2, 0, padding - padding / 2),
        b'=' => (0, padding, 0),
        _ => (padding, 0, 0),
    };
    let mut result = Text::ZERO;
    result.fill_with(layout.fill, left)?;
    result.add(sign)?;
    result.add(layout.prefix)?;
    result.fill_with(layout.fill, middle)?;
    result.extend(&digits.bytes[digits.first..])?;
    result.fill_with(layout.fill, right)?;
    Ok(result)
}

/// `f"{text:...}"`, with at most `most` characters of the text.
pub fn format_text<const N: usize>(text: &str, fill: char, align: u8, width: usize, most: usize) -> Result<Text<N>> {
    let end = text.char_indices().nth(most).map_or(text.len(), |(end, _)| end);
    let text = &text[..end];
    let padding = width.saturating_sub(characters(text) as usize);
    let left = match align {
        b'>' => padding,
        b'^' => padding / 2,
        _ => 0,
    };
    let mut result = Text::ZERO;
    result.fill_with(fill, left)?;
    result.add(text)?;
    result.fill_with(fill, padding - left)?;
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers_from_text() {
        assert_eq!(parse::<u64>(" 1_000\n"), Ok(1000));
        assert_eq!(parse::<i64>("-9223372036854775808"), Ok(i64::MIN));
        assert_eq!(parse::<u128>("340282366920938463463374607431768211455"), Ok(u128::MAX));
        assert_eq!(parse::<i128>("-170141183460469231731687303715884105728"), Ok(i128::MIN));
        assert_eq!(parse::<u8>("-0"), Ok(0));
        for wrong in ["", " ", "-", "+", "_1", "1_", "1__0", "--1", "+-1", "- 1", "1 2", "0x1", "1.0", "١"] {
            assert_eq!(parse::<u64>(wrong), Err(err(code::NOT_A_NUMBER)), "{wrong}");
        }
        for (large, fits) in [("256", false), ("-1", false), ("255", true)] {
            assert_eq!(parse::<u8>(large).is_ok(), fits, "{large}");
        }
        assert!(parse::<u128>("340282366920938463463374607431768211456").is_err());
        assert!(parse::<i128>("-170141183460469231731687303715884105729").is_err());
    }

    #[test]
    fn kinds_of_letters() {
        for (text, answers) in [
            ("", [false; 6]),
            ("12", [true, false, true, false, false, false]),
            ("aB", [false, true, true, false, false, false]),
            ("a1", [false, false, true, false, true, false]),
            ("A!", [false, false, false, false, false, true]),
            (" \t\n\x1c", [false, false, false, true, false, false]),
        ] {
            let found = [is_digit(text), is_alpha(text), is_alnum(text), is_blank(text), is_lower(text), is_upper(text)];
            assert_eq!(found, answers.map(Ok), "{text:?}");
        }
        assert_eq!(is_digit("²"), Err(err(code::NOT_ASCII)));
    }
}
