//! `dict` and `set` with a fixed capacity. Like a `dict` in Python they keep
//! the order in which keys were added. Keys are looked up one after another,
//! which is the fastest way for the few entries that fit in an account.

use crate::collections::List;
use crate::errors::{code, err};
use crate::values::{Reader, Value, Writer};
use pinocchio::{error::ProgramError, ProgramResult};

/// A key and its value.
#[derive(Clone, Copy, PartialEq)]
pub struct Entry<K, V> {
    pub key: K,
    pub value: V,
}

impl<K: Value, V: Value> Value for Entry<K, V> {
    const SIZE: usize = K::SIZE + V::SIZE;
    const ZERO: Self = Entry { key: K::ZERO, value: V::ZERO };
    #[inline(always)]
    fn fill(&mut self, reader: &mut Reader) -> Option<()> {
        self.key.fill(reader)?;
        self.value.fill(reader)
    }
    #[inline(always)]
    fn write(&self, writer: &mut Writer) {
        self.key.write(writer);
        self.value.write(writer);
    }
}

/// `Annotated[dict[K, V], Max(N)]`
#[derive(Clone, Copy)]
pub struct Dict<K, V, const N: usize>(List<Entry<K, V>, N>);

/// `Annotated[set[T], Max(N)]`
#[derive(Clone, Copy)]
pub struct Set<T, const N: usize>(List<T, N>);

/// "Full" for a dict or set, instead of for a list.
#[inline(always)]
fn full(_: ProgramError) -> ProgramError {
    err(code::DICT_IS_FULL)
}

/// True if no key is there twice.
fn is_unique<T, K: PartialEq>(items: &[T], key: impl Fn(&T) -> &K) -> bool {
    (1..items.len()).all(|i| items[..i].iter().all(|other| key(other) != key(&items[i])))
}

impl<K: Value + PartialEq, V: Value, const N: usize> Dict<K, V, N> {
    /// A constant of the program. The compiler checks that the entries fit.
    pub const fn constant<const M: usize>(entries: [Entry<K, V>; M]) -> Self {
        Dict(List::constant(entries))
    }

    #[inline(always)]
    pub fn as_slice(&self) -> &[Entry<K, V>] {
        self.0.as_slice()
    }

    #[inline(always)]
    fn find(&self, key: &K) -> Option<usize> {
        self.as_slice().iter().position(|entry| entry.key == *key)
    }

    /// `key in items`
    #[inline(always)]
    pub fn has(&self, key: &K) -> bool {
        self.find(key).is_some()
    }

    /// `items[key]`
    #[inline(always)]
    pub fn at(&self, key: &K) -> Result<&V, ProgramError> {
        self.as_slice().iter().find(|entry| entry.key == *key).map(|entry| &entry.value).ok_or(err(code::KEY_IS_MISSING))
    }

    /// `items[key]` to change it in place
    #[inline(always)]
    pub fn at_mut(&mut self, key: &K) -> Result<&mut V, ProgramError> {
        let entry = self.0.as_mut_slice().iter_mut().find(|entry| entry.key == *key);
        entry.map(|entry| &mut entry.value).ok_or(err(code::KEY_IS_MISSING))
    }

    /// `items.get(key)`
    #[inline(always)]
    pub fn get(&self, key: K) -> Option<V> {
        self.at(&key).ok().copied()
    }

    /// `items.get(key, default)`
    #[inline(always)]
    pub fn get_or(&self, key: K, default: V) -> V {
        self.at(&key).ok().copied().unwrap_or(default)
    }

    /// `items[key] = value`: a key that is there keeps its place.
    #[inline(always)]
    pub fn put(&mut self, key: K, value: V) -> ProgramResult {
        match self.find(&key) {
            Some(place) => {
                self.0.as_mut_slice()[place].value = value;
                Ok(())
            }
            None => self.0.append(Entry { key, value }).map_err(full),
        }
    }

    /// `items.pop(key)`
    #[inline(always)]
    pub fn remove(&mut self, key: &K) -> Result<V, ProgramError> {
        let place = self.find(key).ok_or(err(code::KEY_IS_MISSING))?;
        self.0.pop_at(place as u64).map(|entry| entry.value)
    }

    /// The key that `items.popitem()` removes
    #[inline(always)]
    pub fn last_key(&self) -> Result<K, ProgramError> {
        self.as_slice().last().map(|entry| entry.key).ok_or(err(code::DICT_IS_EMPTY))
    }

    /// `items.update(others)`
    #[inline(always)]
    pub fn update<const M: usize>(&mut self, others: &Dict<K, V, M>) -> ProgramResult {
        others.as_slice().iter().try_for_each(|entry| self.put(entry.key, entry.value))
    }

    #[inline(always)]
    pub fn clear(&mut self) {
        self.0.clear();
    }

    /// Before a loop goes on at `position`: fails if its body has added or
    /// removed keys, like in Python.
    #[inline(always)]
    pub fn check_loop(&self, position: usize, length: usize, last: Option<K>) -> ProgramResult {
        steady(self.as_slice(), |entry| &entry.key, position, length, last)
    }
}

impl<T: Value + PartialEq, const N: usize> Set<T, N> {
    /// A constant of the program. The compiler checks that the items fit.
    pub const fn constant<const M: usize>(items: [T; M]) -> Self {
        Set(List::constant(items))
    }

    #[inline(always)]
    pub fn as_slice(&self) -> &[T] {
        self.0.as_slice()
    }

    /// `item in items`
    #[inline(always)]
    pub fn has(&self, item: &T) -> bool {
        self.as_slice().contains(item)
    }

    /// `items.add(item)`
    #[inline(always)]
    pub fn add(&mut self, item: T) -> ProgramResult {
        if self.has(&item) {
            return Ok(());
        }
        self.0.append(item).map_err(full)
    }

    /// `items.remove(item)`
    #[inline(always)]
    pub fn remove(&mut self, item: &T) -> Result<T, ProgramError> {
        let place = self.as_slice().iter().position(|other| other == item).ok_or(err(code::KEY_IS_MISSING))?;
        self.0.pop_at(place as u64)
    }

    /// `items.discard(item)`
    #[inline(always)]
    pub fn discard(&mut self, item: T) -> ProgramResult {
        if self.has(&item) {
            self.remove(&item)?;
        }
        Ok(())
    }

    /// `items.pop()`: Python does not say which item it removes.
    #[inline(always)]
    pub fn pop(&mut self) -> Result<T, ProgramError> {
        self.0.pop().map_err(|_| err(code::DICT_IS_EMPTY))
    }

    /// `items |= others`
    #[inline(always)]
    pub fn update<const M: usize>(&mut self, others: &Set<T, M>) -> ProgramResult {
        others.as_slice().iter().try_for_each(|item| self.add(*item))
    }

    /// `items &= others`
    #[inline(always)]
    pub fn keep<const M: usize>(&mut self, others: &Set<T, M>) -> ProgramResult {
        self.retain(|item| others.has(item))
    }

    /// `items -= others`
    #[inline(always)]
    pub fn drop_all<const M: usize>(&mut self, others: &Set<T, M>) -> ProgramResult {
        self.retain(|item| !others.has(item))
    }

    /// `items ^= others`
    #[inline(always)]
    pub fn toggle<const M: usize>(&mut self, others: &Set<T, M>) -> ProgramResult {
        // Items in both go first, so that there is room for the new ones.
        let old = *self;
        self.drop_all(others)?;
        others.as_slice().iter().filter(|item| !old.has(item)).try_for_each(|item| self.add(*item))
    }

    #[inline(always)]
    fn retain(&mut self, is_kept: impl Fn(&T) -> bool) -> ProgramResult {
        let mut place = 0;
        while let Some(item) = self.as_slice().get(place) {
            if is_kept(item) {
                place += 1;
            } else {
                self.0.pop_at(place as u64)?;
            }
        }
        Ok(())
    }

    /// `items <= others`
    #[inline(always)]
    pub fn is_subset<const M: usize>(&self, others: &Set<T, M>) -> bool {
        self.as_slice().iter().all(|item| others.has(item))
    }

    /// `items < others`
    #[inline(always)]
    pub fn is_proper_subset<const M: usize>(&self, others: &Set<T, M>) -> bool {
        self.is_subset(others) && self.as_slice().len() < others.as_slice().len()
    }

    /// `items.isdisjoint(others)`
    #[inline(always)]
    pub fn is_disjoint<const M: usize>(&self, others: &Set<T, M>) -> bool {
        !self.as_slice().iter().any(|item| others.has(item))
    }

    #[inline(always)]
    pub fn clear(&mut self) {
        self.0.clear();
    }

    /// The same as for a dict.
    #[inline(always)]
    pub fn check_loop(&self, position: usize, length: usize, last: Option<T>) -> ProgramResult {
        steady(self.as_slice(), |item| item, position, length, last)
    }
}

#[inline(always)]
fn steady<T, K: PartialEq>(
    items: &[T],
    key: impl Fn(&T) -> &K,
    position: usize,
    length: usize,
    last: Option<K>,
) -> ProgramResult {
    let is_last_there = match last {
        Some(last) => items.get(position.wrapping_sub(1)).is_some_and(|item| *key(item) == last),
        None => true,
    };
    if items.len() == length && is_last_there {
        Ok(())
    } else {
        Err(err(code::DICT_CHANGED_IN_LOOP))
    }
}

/// The order does not matter.
impl<K: Value + PartialEq, V: Value + PartialEq, const N: usize, const M: usize> PartialEq<Dict<K, V, M>> for Dict<K, V, N> {
    #[inline(always)]
    fn eq(&self, other: &Dict<K, V, M>) -> bool {
        let is_in_other = |entry: &Entry<K, V>| other.at(&entry.key).is_ok_and(|value| *value == entry.value);
        self.as_slice().len() == other.as_slice().len() && self.as_slice().iter().all(is_in_other)
    }
}

/// The order does not matter.
impl<T: Value + PartialEq, const N: usize, const M: usize> PartialEq<Set<T, M>> for Set<T, N> {
    #[inline(always)]
    fn eq(&self, other: &Set<T, M>) -> bool {
        self.as_slice().len() == other.as_slice().len() && self.is_subset(other)
    }
}

/// Data from outside the program must not have a key twice.
impl<K: Value + PartialEq, V: Value, const N: usize> Value for Dict<K, V, N> {
    const SIZE: usize = List::<Entry<K, V>, N>::SIZE;
    const ZERO: Self = Dict(List::ZERO);
    #[inline(always)]
    fn fill(&mut self, reader: &mut Reader) -> Option<()> {
        self.0.fill(reader)?;
        (reader.is_own() || is_unique(self.as_slice(), |entry| &entry.key)).then_some(())
    }
    #[inline(always)]
    fn write(&self, writer: &mut Writer) {
        self.0.write(writer);
    }
}

impl<T: Value + PartialEq, const N: usize> Value for Set<T, N> {
    const SIZE: usize = List::<T, N>::SIZE;
    const ZERO: Self = Set(List::ZERO);
    #[inline(always)]
    fn fill(&mut self, reader: &mut Reader) -> Option<()> {
        self.0.fill(reader)?;
        (reader.is_own() || is_unique(self.as_slice(), |item| item)).then_some(())
    }
    #[inline(always)]
    fn write(&self, writer: &mut Writer) {
        self.0.write(writer);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::values::Buffer;

    type Votes = Dict<u8, u16, 3>;

    #[test]
    fn dict_keeps_the_order_of_its_keys() {
        let mut votes = Votes::ZERO;
        assert!(votes.put(7, 1).is_ok() && votes.put(3, 2).is_ok() && votes.put(5, 3).is_ok());
        assert!(votes.put(7, 9).is_ok(), "the key is there already");
        assert_eq!(votes.put(1, 1), Err(err(code::DICT_IS_FULL)));
        assert_eq!(votes.remove(&3), Ok(2));
        assert_eq!(votes.remove(&3), Err(err(code::KEY_IS_MISSING)));
        assert!(votes.put(3, 4).is_ok());
        assert!(votes.as_slice().iter().map(|entry| entry.key).eq([7, 5, 3]));
        assert_eq!((votes.get(7), votes.get(1), votes.get_or(1, 8)), (Some(9), None, 8));
        assert_eq!(votes.last_key(), Ok(3));
    }

    #[test]
    fn order_does_not_matter_for_equality() {
        let first = Votes::constant([Entry { key: 1, value: 10 }, Entry { key: 2, value: 20 }]);
        let second = Dict::<u8, u16, 9>::constant([Entry { key: 2, value: 20 }, Entry { key: 1, value: 10 }]);
        assert!(first == second);
        assert!(first != Votes::constant([Entry { key: 1, value: 10 }, Entry { key: 2, value: 21 }]));
        assert!(Set::<u8, 4>::constant([1, 2]) == Set::<u8, 2>::constant([2, 1]));
        assert!(Set::<u8, 4>::constant([1, 2]) != Set::<u8, 4>::constant([1, 2, 3]));
    }

    #[test]
    fn data_from_outside_has_no_key_twice() {
        let twice = [2, 0, 0, 0, 1, 5, 0, 1, 6, 0];
        assert!(Votes::read(&mut Reader::new(&twice)).is_none());
        assert!(Votes::read(&mut Reader::own(&twice)).is_some(), "the program wrote it");
        assert!(Set::<u8, 3>::read(&mut Reader::new(&[2, 0, 0, 0, 1, 1])).is_none());
        assert!(Set::<u8, 3>::read(&mut Reader::new(&[2, 0, 0, 0, 1, 2])).is_some());
        assert!(Set::<u8, 1>::read(&mut Reader::new(&[2, 0, 0, 0, 1, 2])).is_none(), "too many");
    }

    #[test]
    fn dict_is_encoded_like_a_list_of_entries() {
        let votes = Votes::constant([Entry { key: 1, value: 515 }]);
        assert_eq!(Buffer::<{ Votes::SIZE }>::new().value(votes).as_slice(), [1, 0, 0, 0, 1, 3, 2]);
    }

    #[test]
    fn set_operations() {
        let all = |items: &[u8]| {
            let mut set = Set::<u8, 4>::ZERO;
            assert!(items.iter().all(|item| set.add(*item).is_ok()));
            set
        };
        let mut set = all(&[1, 2, 3, 2]);
        assert!(set.toggle(&all(&[3, 4, 5])).is_ok());
        assert!(set == all(&[1, 2, 4, 5]));
        assert_eq!(set.update(&all(&[6])), Err(err(code::DICT_IS_FULL)));
        assert!(set.keep(&all(&[5, 1, 9])).is_ok() && set == all(&[1, 5]));
        assert!(set.drop_all(&all(&[1])).is_ok() && set == all(&[5]));
        assert!(set.is_subset(&all(&[4, 5])) && !all(&[4, 5]).is_subset(&set) && set.is_disjoint(&all(&[4])));
        assert!(set.discard(9).is_ok() && set.pop() == Ok(5) && set.pop() == Err(err(code::DICT_IS_EMPTY)));
    }
}
